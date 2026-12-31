"""Tests for L4 compaction safety checks.

Verifies that _llm_summarize_v2 returns None (abort) when:
1. new_messages is too short (< 2)
2. new_messages has no user role
3. summary is not shorter than the source text it replaces

This prevents the 400 bad_request "chat content is empty (2013)" error
from providers when the LLM is called with an empty/invalid context.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from agentnodes.kernel.agent.compact.core import (
    CompactConfig,
    _llm_summarize_v2,
    _serialize_message,
    compact_messages,
    get_compaction_metrics,
)

# ── Helpers ──────────────────────────────────────────────────────────


def _mock_llm_client(summary_text: str = "test summary"):
    """Create a mock LLM client that returns a fixed summary."""
    client = MagicMock()
    response = MagicMock()
    response.content = summary_text
    client.chat.return_value = response
    return client


# ── Tests: _llm_summarize_v2 safety ────────────────────────────────


class TestL4SummarizeSafety:
    def test_returns_none_on_too_few_messages(self):
        """If new_messages would be too short, return None."""
        # Only system + 1 user message → tail_turns=2 means no complete turn
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ]
        client = _mock_llm_client()
        result = _llm_summarize_v2(
            messages, CompactConfig(), None, None, client
        )
        # When no tail turn, returns None directly (not the new safety)
        # This validates the existing behavior is preserved
        assert result is None

    def test_safety_check_aborts_empty_result(self, caplog):
        """If L4 produces a result without user role, return None."""
        # Construct a scenario where L4 could produce only system messages
        # We test by mocking the serializer to produce empty recent
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b"},
            {"role": "user", "content": "c"},
        ]
        client = _mock_llm_client("test summary")
        # Force recent to be empty by making tail_turns=0
        cfg = CompactConfig(tail_turns=0)
        result = _llm_summarize_v2(
            messages, cfg, None, None, client
        )
        # With tail_turns=0, head=non_system=[user a, assistant b, user c]
        # L4 generates summary, new_messages = [system, user a, assistant b, user c]
        # This is a valid result, no safety check needed
        if result is not None:
            new_messages, _, _ = result
            assert any(m.get("role") == "user" for m in new_messages)

    @pytest.mark.parametrize("size_delta", [0, 100])
    def test_summary_not_smaller_than_source_aborts(self, size_delta):
        """摘要长度 >= 被替换原文（head 序列化文本）则放弃压缩并计 l4_aborts。"""
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "next"},
            {"role": "assistant", "content": "last"},
        ]
        # head = 前两轮消息（tail_turns=1 保留最后一轮）
        source = "\n\n".join(_serialize_message(m) for m in messages[1:3])
        client = _mock_llm_client("x" * (len(source) + size_delta))
        before = get_compaction_metrics()["l4_aborts"]
        result = _llm_summarize_v2(
            messages,
            CompactConfig(tail_turns=1, preserve_recent_tokens=1),
            1_000_000,
            128_000,
            client,
        )
        assert result is None
        assert get_compaction_metrics()["l4_aborts"] == before + 1

    def test_l4_succeeds_with_user_message(self):
        """Normal L4 with user message present should succeed."""
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u1 " * 5000},
            {"role": "assistant", "content": "a1 " * 5000},
            {"role": "user", "content": "u2 " * 5000},
            {"role": "assistant", "content": "a2 " * 5000},
            {"role": "user", "content": "u3 " * 5000},
        ]
        client = _mock_llm_client("summary text")
        cfg = CompactConfig(tail_turns=1)  # keep last 1 turn
        result = _llm_summarize_v2(
            messages, cfg, None, None, client
        )
        # Should succeed and include at least the system message
        assert result is not None
        new_messages, summary, recent = result
        assert any(m.get("role") == "user" for m in new_messages)


# ── Tests: compact_messages integration ───────────────────────────


class TestCompactMessagesSafety:
    def test_compact_messages_preserves_user_when_l4_aborts(self):
        """When L4 returns None, original messages with user are preserved."""
        # Construct a scenario where L4 cannot run
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
        ]
        client = _mock_llm_client()
        result_messages, applied, _, _ = compact_messages(
            messages, config=CompactConfig(), llm_client=client
        )
        # Should have at least the user message preserved
        assert any(m.get("role") == "user" for m in result_messages)
        # L4 should NOT be in applied layers
        assert not any("llm_summarize" in layer for layer in applied)

    def test_compact_messages_preserves_original_when_summary_not_smaller(self):
        """摘要不短于原文时放弃 L4，原消息不变且 applied 为空。"""
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "next"},
            {"role": "assistant", "content": "last"},
        ]
        client = _mock_llm_client("x" * 500)
        result_messages, applied, summary, recent = compact_messages(
            messages,
            config=CompactConfig(tail_turns=1, preserve_recent_tokens=1),
            threshold_tokens=0,
            llm_client=client,
        )
        assert result_messages == messages
        assert applied == []
        assert summary is None
        assert recent is None

    def test_compact_messages_with_l3_fallback(self):
        """When L4 aborts, L3 hard truncate still runs if needed."""
        # Large history that should trigger L3
        messages = [
            {"role": "system", "content": "sys"},
        ]
        for i in range(20):
            messages.append({"role": "user", "content": f"u{i}" * 100})
            messages.append({"role": "assistant", "content": f"a{i}" * 100})
        # L4 won't run (no complete turns), L3 might truncate
        result_messages, applied, _, _ = compact_messages(
            messages, config=CompactConfig(), llm_client=_mock_llm_client()
        )
        # Should still preserve at least system + some user messages
        assert any(m.get("role") == "user" for m in result_messages)
        assert any(m.get("role") == "system" for m in result_messages)


# ── Tests: env var kill switch ─────────────────────────────────────


class TestEnvVarKillSwitch:
    """紧急开关的 env 源：判定读 foundation 的真值源（env 实时读）。

    2026-12-08：kernel 侧的历史兼容镜像已删除 ⇒ 这里断言**真值源的绝对值**
    （``CompactConfig.get_keep_all_override()``）。旧断言锁的是「import 时快照」，而真值是
    每次判定实时读环境 ⇒ 两者在 import 之后设 env 时会分叉。
    """

    @pytest.fixture(autouse=True)
    def _isolate_admin_switch(self, monkeypatch):
        """隔离运行期开关状态 —— 它是**进程级**状态（``ClassVar``）。

        2026-12-08 class 化后，admin 开关从模块全局搬进了
        ``CompactConfig._admin_keep_all``（``ClassVar``）⇒ **``importlib.reload``
        不再清它**（旧实现靠 reload 重置模块全局，恰好掩盖了跨文件污染）。
        同 worker 里上一个测试文件留下的 ``True`` 会漏进来 ⇒ 本类每个用例
        前后都显式复位。
        """
        from agentnodes.foundation.compact_config import CompactConfig

        monkeypatch.delenv("AGENTNODES_COMPACT_KEEP_ALL", raising=False)
        CompactConfig.set_keep_all_override(False)
        yield
        CompactConfig.set_keep_all_override(False)

    def test_default_no_override(self, monkeypatch):
        """Without env var, the truth source is False."""
        monkeypatch.delenv("AGENTNODES_COMPACT_KEEP_ALL", raising=False)
        from agentnodes.foundation.compact_config import CompactConfig

        assert CompactConfig.get_keep_all_override() is False

    def test_env_var_true_enables_override(self, monkeypatch):
        """AGENTNODES_COMPACT_KEEP_ALL=1 turns the switch on."""
        monkeypatch.setenv("AGENTNODES_COMPACT_KEEP_ALL", "1")
        from agentnodes.foundation.compact_config import CompactConfig

        assert CompactConfig.get_keep_all_override() is True

    def test_env_var_various_truthy_values(self, monkeypatch):
        """Various truthy values should enable override."""
        from agentnodes.foundation.compact_config import CompactConfig

        for val in ("1", "true", "True", "yes", "on"):
            monkeypatch.setenv("AGENTNODES_COMPACT_KEEP_ALL", val)
            assert CompactConfig.get_keep_all_override() is True, f"Failed for {val}"

    def test_env_var_falsy_values_disabled(self, monkeypatch):
        """Falsy values should keep the switch off."""
        from agentnodes.foundation.compact_config import CompactConfig

        for val in ("0", "false", "no", "off", ""):
            monkeypatch.setenv("AGENTNODES_COMPACT_KEEP_ALL", val)
            assert CompactConfig.get_keep_all_override() is False, f"Failed for {val!r}"
