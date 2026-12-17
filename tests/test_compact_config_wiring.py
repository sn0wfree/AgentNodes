"""CompactConfig 字段接线验收（2026-12-08）。

两张卡的验收点：

1. ``serialize_tool_max_chars`` —— L4 序列化时工具结果的截断长度真的取自配置
   （接线前恒为模块常量 2000 ⇒ 写 llm.json 等于白写）。
2. ``goal_evidence_truncate_chars`` —— goal 事件给 LLM 的证据文本截断长度真的
   取自 llm.json 的 ``compact`` 段（接线前恒为 100）。
3. 静态守卫：kernel 侧的 ``keep_all`` 影子量不得复活 —— R-015 第 4 项
   「审计能力能独立发现还有人在依赖它」。

设计：``docs/design/compact-config-truth-source-20261208.md``
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.kernel.agent.compact.core import _llm_summarize_v2

#: kernel 侧历史兼容镜像的名字 —— 已删除（2026-12-08），不得复活。
MIRROR_SYMBOL = "_KEEP_ALL_COMPACTIONS_OVERRIDE"


class _CapturingClient:
    """记录送进 LLM 的 prompt，并返回固定摘要。"""

    def __init__(self, summary: str = "SUMMARY") -> None:
        self.summary = summary
        self.prompt: str | None = None

    def chat(self, messages, max_tokens=None):
        self.prompt = messages[-1]["content"]
        return SimpleNamespace(content=self.summary)


# ── 1. serialize_tool_max_chars 接线 ────────────────────────────────


class TestSerializeToolMaxCharsWiring:
    def test_effective_value_comes_from_config(self):
        """生效值取自配置；未配置 ⇒ dataclass 默认（与旧常量同值）。"""
        cfg = CompactConfig(serialize_tool_max_chars=50)
        assert CompactConfig.effective_serialize_tool_max_chars(cfg) == 50
        assert CompactConfig.effective_serialize_tool_max_chars(CompactConfig()) == 2000
        assert CompactConfig.effective_serialize_tool_max_chars(None) == 2000

    def test_tool_result_is_truncated_by_configured_length(self):
        """L4 摘要输入里的工具结果按配置长度截断（不是恒定 2000）。"""
        cfg = CompactConfig(
            tail_turns=1,
            preserve_recent_tokens=100,
            serialize_tool_max_chars=50,
        )
        messages = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "u1 " * 200},
            {"role": "assistant", "content": "a1 " * 200},
            {"role": "tool", "content": "T" * 5000, "tool_call_id": "c1"},
            {"role": "user", "content": "u2 " * 200},
            {"role": "assistant", "content": "a2 " * 200},
        ]
        client = _CapturingClient()
        result = _llm_summarize_v2(messages, cfg, None, None, client)
        assert result is not None, "L4 摘要未执行（head 为空？）"
        _, _, recent_text = result
        serialized = f"{client.prompt}\n{recent_text}"
        # 工具结果按 50 字符截断 —— 接线前恒为 2000，这条断言会红
        assert "[Tool result]: " + "T" * 50 + "\n[truncated]" in serialized
        assert "T" * 51 not in serialized



# ── 2. goal_evidence_truncate_chars 接线 ──────────────────────────


class TestGoalEvidenceTruncateWiring:
    def test_router_uses_configured_truncate_length(self, monkeypatch):
        """router 真的把 llm.json 的配置值传到 goal 事件构造器。"""
        from agentnodes.foundation.llm.config import LLMConfig
        from agentnodes.interfaces.api.routers import chat as chat_mod
        from agentnodes.interfaces.api.routers import goal as goal_mod

        monkeypatch.setattr(
            chat_mod,
            "_build_llm_config",
            lambda: LLMConfig(
                compact_config=CompactConfig(goal_evidence_truncate_chars=25)
            ),
        )

        emitted: dict = {}

        class _Bus:
            def emit(self, session_id, event, payload=None):
                emitted["payload"] = payload

        monkeypatch.setattr(
            chat_mod,
            "_get_session_service",
            lambda: SimpleNamespace(event_bus=_Bus()),
        )

        store = SimpleNamespace(
            get_current_snapshot=lambda sid: {
                "goal": {"goal_id": "g1", "status": "active", "objective": "o"},
                "criteria": [],
                "evidence": [{"text": "E" * 500}],
                "evidence_count": 1,
            }
        )

        goal_mod._emit_goal_updated(None, store, "s1", "evidence")

        payload = emitted.get("payload")
        assert payload is not None, "goal_updated 事件没有发出（router 侧异常被吞）"
        # 截断长度 25 ⇒ 25 字符 + 省略号
        assert len(payload["evidence_text_llm"]) == 26
        assert payload["evidence_text_llm"].endswith("…")
        # 完整证据文本仍在（UI / 审计用）
        assert payload["evidence_text"] == "E" * 500

    def test_default_is_unchanged_when_not_configured(self):
        """llm.json 没有 compact 段 ⇒ 仍是 100（与接线前逐字一致）。"""
        assert CompactConfig.effective_goal_evidence_truncate_chars(None) == 100
        assert (
            CompactConfig.effective_goal_evidence_truncate_chars(CompactConfig()) == 100
        )


# ── 3. 静态守卫：影子量不得复活 ───────────────────────────────────


class TestKeepAllMirrorRemoved:
    def test_src_tree_has_no_mirror_symbol(self):
        """src/ 里不得再有镜像量的定义或引用。"""
        import agentnodes

        src_root = Path(agentnodes.__file__).resolve().parent
        offenders = [
            str(p.relative_to(src_root))
            for p in src_root.rglob("*.py")
            if MIRROR_SYMBOL in p.read_text(encoding="utf-8", errors="ignore")
        ]
        assert offenders == []

    def test_tests_have_no_mirror_attribute_access(self):
        """tests/ 里不得再按属性读镜像量（docstring 提及不算依赖）。"""
        tests_root = Path(__file__).resolve().parent
        pattern = re.compile(r"\." + MIRROR_SYMBOL + r"\b")
        offenders = [
            p.name
            for p in tests_root.rglob("*.py")
            if pattern.search(p.read_text(encoding="utf-8", errors="ignore"))
        ]
        assert offenders == []
