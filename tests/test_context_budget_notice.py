"""阶段 6 批④ · G8 上下文预算可见化测试.

覆盖：
    1. 开关关 ⇒ with_budget_notice 原样返回同一对象（requests 逐字节不变）；
    2. 开关开 + used>0 ⇒ 末尾一条瞬态预算消息，remaining = threshold - used，
       threshold 与 compact.core._resolve_threshold_tokens 同源；
    3. used ≥ warn_ratio × threshold ⇒ 首行 WARNING:；
    4. used == 0（provider 无 usage）⇒ 不渲染（不给误导值）；
    5. 持久化不受污染（落库 messages 无预算标记）；
    6. 同一回合两次迭代 ⇒ 两条请求各带各自数字（未被系统提示缓存冻结）；
    7. 第 22 个 budget 工具：8 节说明书、TOOLSETS、工具数 23（含 read_tool_result）、按需返回同源数字。
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm import LLMConfig, LLMResponse, ToolCall
from agentnodes.foundation.llm.parser import StreamChunk
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.builtin_tools.context_tools import BudgetTool
from agentnodes.kernel.agent.compact.core import _resolve_threshold_tokens
from agentnodes.kernel.agent.context import budget_notice as bn
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.agent.tools.toolsets import TOOLSETS
from agentnodes.kernel.permission.evaluator import _is_auto_allowed

ENV_ON = "AGENTNODES_CONTEXT_BUDGET_NOTICE"
ENV_RATIO = "AGENTNODES_CONTEXT_BUDGET_WARN_RATIO"


@pytest.fixture(autouse=True)
def _clean_budget_env(monkeypatch):
    monkeypatch.delenv(ENV_ON, raising=False)
    monkeypatch.delenv(ENV_RATIO, raising=False)
    bn.clear_all_budget_snapshots()
    yield
    bn.clear_all_budget_snapshots()


@pytest.fixture
def messages():
    return [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "hi"},
    ]


def _enable(monkeypatch, value: str = "1") -> None:
    monkeypatch.setenv(ENV_ON, value)


# ── 1/4. 关闭与 used==0：逐字节不变（同一对象）──────────────────────


class TestNoChangePaths:
    def test_disabled_returns_same_object(self, messages):
        out = bn.with_budget_notice(
            messages, used=142000, window=200000, threshold=170000
        )
        assert out is messages
        assert json.dumps(out, ensure_ascii=False) == json.dumps(messages, ensure_ascii=False)

    def test_disabled_loop_helper_returns_same_object(self, messages, tmp_path):
        loop = AgentLoop(
            config=LLMConfig(api_key="sk-test"),
            registry=build_default_registry(),
            workspace=tmp_path,
            stream_mode=False,
        )
        loop._last_prompt_tokens = 12345
        assert loop._messages_for_llm(messages) is messages

    @pytest.mark.parametrize("used", [0, None])
    def test_used_zero_never_renders(self, messages, monkeypatch, used):
        _enable(monkeypatch)
        out = bn.with_budget_notice(
            messages, used=used, window=200000, threshold=170000
        )
        assert out is messages
        assert bn.BUDGET_MARKER not in json.dumps(out, ensure_ascii=False)

    def test_enabled_but_no_threshold_not_rendered(self, messages, monkeypatch):
        _enable(monkeypatch)
        out = bn.with_budget_notice(messages, used=100, window=200000, threshold=None)
        assert out is messages


# ── 2. 开启 + used>0：末尾预算消息，口径同源 ─────────────────────────


class TestRenderAndSameSource:
    def test_appends_one_trailing_message_without_mutating_input(
        self, messages, monkeypatch
    ):
        _enable(monkeypatch)
        before = json.dumps(messages, ensure_ascii=False)
        out = bn.with_budget_notice(
            messages, used=142000, window=200000, threshold=170000
        )
        assert out is not messages
        assert len(out) == len(messages) + 1
        assert json.dumps(messages, ensure_ascii=False) == before
        notice = out[-1]
        assert notice["role"] == "user"
        text = notice["content"]
        assert bn.BUDGET_MARKER in text
        assert "window: 200000" in text
        assert "used: 142000" in text
        assert "remaining: 28000" in text
        assert "auto-compact at: 170000 (85.0%)" in text
        # 系统提示与历史消息保持原样（前缀不变）
        assert out[:-1] == messages

    @pytest.mark.parametrize(
        "cc,window,max_out",
        [
            (CompactConfig(), 200000, 30000),
            (CompactConfig(threshold_tokens=120000), 200000, 30000),
            (CompactConfig(compaction_buffer_tokens=20000), 100000, 8000),
            (CompactConfig(), None, None),
        ],
    )
    def test_threshold_and_remaining_same_source_as_compactor(
        self, monkeypatch, messages, cc, window, max_out
    ):
        _enable(monkeypatch)
        threshold = bn.resolve_threshold_tokens(cc, window, max_out)
        assert threshold == _resolve_threshold_tokens(cc, window, max_out)
        used = max(1, threshold // 2)
        if bn.is_warning(used, threshold):
            used = max(1, threshold // 4)
        out = bn.with_budget_notice(
            messages, used=used, window=window, threshold=threshold
        )
        assert out is not messages
        text = out[-1]["content"]
        remaining = threshold - used
        assert f"remaining: {remaining}" in text
        assert f"auto-compact at: {threshold}" in text

    def test_explicit_threshold_override_matches_compactor_parameter(self):
        cc = CompactConfig()
        assert bn.resolve_threshold_tokens(cc, 200000, 30000, threshold_tokens=99000) == 99000
        assert bn.resolve_threshold_tokens(cc, 200000, 30000) == 186200

    def test_idempotent_when_already_has_notice(self, messages, monkeypatch):
        _enable(monkeypatch)
        first = bn.with_budget_notice(
            messages, used=100000, window=200000, threshold=170000
        )
        second = bn.with_budget_notice(
            first, used=130000, window=200000, threshold=170000
        )
        assert second is first
        assert sum(bn.BUDGET_MARKER in m["content"] for m in second
                   if isinstance(m.get("content"), str)) == 1


# ── 3. 阈值告警 ──────────────────────────────────────────────────────


class TestWarningThreshold:
    def test_default_ratio_is_085_and_warning_first_line(self, monkeypatch, messages):
        _enable(monkeypatch)
        threshold = 170000
        assert bn.get_warn_ratio() == 0.85
        at_line = bn.with_budget_notice(
            messages, used=int(0.85 * threshold), window=200000, threshold=threshold
        )
        assert at_line is not messages
        assert at_line[-1]["content"].startswith("WARNING:")
        below = bn.with_budget_notice(
            messages, used=int(0.85 * threshold) - 1, window=200000, threshold=threshold
        )
        assert not below[-1]["content"].startswith("WARNING:")
        assert "WARNING:" not in below[-1]["content"]

    def test_ratio_from_env(self, monkeypatch, messages):
        _enable(monkeypatch)
        monkeypatch.setenv(ENV_RATIO, "0.5")
        assert bn.get_warn_ratio() == 0.5
        out = bn.with_budget_notice(
            messages, used=85001, window=200000, threshold=170000
        )
        assert out[-1]["content"].startswith("WARNING:")

    def test_is_warning_boundary(self):
        assert bn.is_warning(144500, 170000, 0.85) is True
        assert bn.is_warning(144499, 170000, 0.85) is False
        assert bn.is_warning(100, 0, 0.85) is False


# ── 配置登记 ─────────────────────────────────────────────────────────


class TestSettings:
    def test_env_table_has_budget_settings_with_defaults(self):
        table = EnvConfig.ENV_TABLE
        assert table[ENV_ON].kind == "bool"
        assert table[ENV_ON].default is False
        assert table[ENV_RATIO].kind == "float"
        assert table[ENV_RATIO].default == 0.85
        assert bn.is_budget_notice_enabled() is False
        assert bn.get_warn_ratio() == 0.85


# ── 5/6. 循环集成：逐请求刷新 + 落库不污染 ───────────────────────────


def _resp(content=None, tool_calls=None, usage=None):
    return LLMResponse(
        content=content,
        tool_calls=tool_calls or [],
        finish_reason="tool_calls" if tool_calls else "stop",
        usage=usage or {},
    )


class RecordingAsyncClient:
    """记录每次请求的 messages（深拷贝），按队列返回响应。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[list[dict]] = []

    async def achat(self, messages, **kwargs):
        self.requests.append(copy.deepcopy(messages))
        if not self.responses:
            raise AssertionError("client exhausted")
        return self.responses.pop(0)


def _make_loop(tmp_path, session_id="s-loop"):
    cfg = LLMConfig(
        api_key="sk-test",
        model_context_tokens=200000,
        model_max_output_tokens=30000,
        compact_config=CompactConfig(),
    )
    loop = AgentLoop(
        config=cfg,
        registry=build_default_registry(),
        workspace=tmp_path,
        max_iterations=6,
        stream_mode=False,
        session_id=session_id,
    )
    return loop


class TestLoopIntegration:
    @pytest.mark.asyncio
    async def test_each_iteration_request_gets_its_own_numbers(
        self, tmp_path, monkeypatch
    ):
        _enable(monkeypatch)
        client = RecordingAsyncClient(
            [
                _resp(
                    tool_calls=[ToolCall(id="c1", name="list_history", arguments={})],
                    usage={"prompt_tokens": 100000, "completion_tokens": 5},
                ),
                _resp(
                    tool_calls=[ToolCall(id="c2", name="list_history", arguments={})],
                    usage={"prompt_tokens": 130000, "completion_tokens": 5},
                ),
                _resp(
                    content="done",
                    usage={"prompt_tokens": 150000, "completion_tokens": 5},
                ),
            ]
        )
        loop = _make_loop(tmp_path)
        loop.client.achat = client.achat
        result = await loop.arun("hello")
        assert result.answer == "done"
        assert len(client.requests) == 3
        threshold = _resolve_threshold_tokens(
            loop.cc, 200000, 30000
        )
        assert threshold == 186200
        # 第一次请求：本回合尚无 usage ⇒ 不加预算消息
        assert all(bn.BUDGET_MARKER not in json.dumps(r) for r in client.requests[0])
        # 第二次请求带第一次的 usage=100000；第三次带第二次的 usage=130000
        for idx, used in ((1, 100000), (2, 130000)):
            req = client.requests[idx]
            assert bn.BUDGET_MARKER in req[-1]["content"]
            assert f"used: {used}" in req[-1]["content"]
            assert f"remaining: {threshold - used}" in req[-1]["content"]
            assert f"auto-compact at: {threshold}" in req[-1]["content"]
        # 系统提示前缀跨迭代未被预算块污染
        sys0 = client.requests[0][0]["content"]
        assert client.requests[1][0]["content"] == sys0
        assert client.requests[2][0]["content"] == sys0
        assert bn.BUDGET_MARKER not in sys0

    @pytest.mark.asyncio
    async def test_persisted_messages_never_contain_budget_marker(
        self, tmp_path, monkeypatch
    ):
        _enable(monkeypatch)
        client = RecordingAsyncClient(
            [
                _resp(
                    tool_calls=[ToolCall(id="c1", name="list_history", arguments={})],
                    usage={"prompt_tokens": 100000},
                ),
                _resp(content="done", usage={"prompt_tokens": 120000}),
            ]
        )
        loop = _make_loop(tmp_path, session_id="s-persist")
        loop.client.achat = client.achat
        result = await loop.arun("hello")
        persisted = json.dumps(result.messages, ensure_ascii=False)
        assert bn.BUDGET_MARKER not in persisted
        assert "context-budget" not in persisted
        # 但请求确实带了预算块（证明是副本注入，不是没生效）
        assert bn.BUDGET_MARKER in client.requests[1][-1]["content"]

    @pytest.mark.asyncio
    async def test_disabled_requests_have_no_budget_marker(self, tmp_path, monkeypatch):
        client = RecordingAsyncClient(
            [
                _resp(
                    tool_calls=[ToolCall(id="c1", name="list_history", arguments={})],
                    usage={"prompt_tokens": 100000},
                ),
                _resp(content="done", usage={"prompt_tokens": 120000}),
            ]
        )
        loop = _make_loop(tmp_path)
        loop.client.achat = client.achat
        await loop.arun("hello")
        for req in client.requests:
            assert bn.BUDGET_MARKER not in json.dumps(req)

    @pytest.mark.asyncio
    async def test_provider_without_usage_renders_nothing(self, tmp_path, monkeypatch):
        _enable(monkeypatch)
        client = RecordingAsyncClient(
            [
                _resp(
                    tool_calls=[ToolCall(id="c1", name="list_history", arguments={})],
                    usage={},
                ),
                _resp(content="done", usage={}),
            ]
        )
        loop = _make_loop(tmp_path)
        loop.client.achat = client.achat
        await loop.arun("hello")
        assert loop._last_prompt_tokens == 0
        for req in client.requests:
            assert bn.BUDGET_MARKER not in json.dumps(req)

    @pytest.mark.asyncio
    async def test_loop_warning_and_budget_tool_sees_same_snapshot(
        self, tmp_path, monkeypatch
    ):
        _enable(monkeypatch)
        # threshold 186200；0.85×186200=158270 ⇒ 160000 触发 WARNING
        client = RecordingAsyncClient(
            [
                _resp(
                    tool_calls=[ToolCall(id="c1", name="list_history", arguments={})],
                    usage={"prompt_tokens": 160000},
                ),
                _resp(content="done", usage={"prompt_tokens": 160000}),
            ]
        )
        loop = _make_loop(tmp_path, session_id="s-warn")
        loop.client.achat = client.achat
        await loop.arun("hello")
        second = client.requests[1][-1]["content"]
        assert second.startswith("WARNING:")
        # 第 22 个工具按 session 读同一快照
        payload = json.loads(
            BudgetTool().execute(ToolContext(session_id="s-warn"))
        )
        assert payload["status"] == "ok"
        assert payload["available"] is True
        assert payload["window"] == 200000
        assert payload["used"] == 160000
        assert payload["threshold"] == 186200
        assert payload["remaining"] == 26200
        assert payload["warn"] is True
        assert payload["notice"] == second

    @pytest.mark.asyncio
    async def test_stream_path_also_gets_budget_notice(self, tmp_path, monkeypatch):
        _enable(monkeypatch)

        class RecordingStreamClient:
            def __init__(self, chunk_lists):
                self.chunk_lists = list(chunk_lists)
                self.requests: list[list[dict]] = []

            async def astream(self, messages, **kwargs):
                self.requests.append(copy.deepcopy(messages))
                chunks = self.chunk_lists.pop(0)
                for chunk in chunks:
                    yield chunk

        tool_chunks = [
            StreamChunk(
                delta_tool_calls=[
                    {
                        "index": 0,
                        "id": "c1",
                        "type": "function",
                        "function": {"name": "list_history", "arguments": "{}"},
                    }
                ],
                finish_reason="tool_calls",
                usage={"prompt_tokens": 100000, "completion_tokens": 5},
            )
        ]
        answer_chunks = [
            StreamChunk(delta_content="done"),
            StreamChunk(
                finish_reason="stop",
                usage={"prompt_tokens": 120000, "completion_tokens": 5},
            ),
        ]
        stream_client = RecordingStreamClient([tool_chunks, answer_chunks])
        loop = AgentLoop(
            config=LLMConfig(
                api_key="sk-test",
                model_context_tokens=200000,
                model_max_output_tokens=30000,
                compact_config=CompactConfig(),
            ),
            registry=build_default_registry(),
            workspace=tmp_path,
            max_iterations=5,
            stream_mode=True,
            session_id="s-stream",
        )
        loop.client.astream = stream_client.astream
        result = await loop.arun("hello")
        assert result.answer == "done"
        assert len(stream_client.requests) == 2
        assert bn.BUDGET_MARKER not in json.dumps(stream_client.requests[0])
        second = stream_client.requests[1]
        assert bn.BUDGET_MARKER in second[-1]["content"]
        assert "used: 100000" in second[-1]["content"]
        assert "remaining: 86200" in second[-1]["content"]


# ── 7. 第 22 个 budget 工具与不变式 ──────────────────────────────────


class TestBudgetTool:
    def test_registry_has_23_builtin_tools_with_budget(self):
        registry = build_default_registry()
        names = [t.name for t in registry.all_tools()]
        builtin = [
            t.name
            for t in registry.all_tools()
            if t.__class__.__module__.startswith(
                "agentnodes.kernel.agent.builtin_tools"
            )
        ]
        assert len(builtin) == 23, (
            f"内置工具数应 23（read_document 依赖可选的 pymupdf，缺它就不注册）："
            f"实际 {len(builtin)}：{sorted(builtin)}"
        )
        assert "budget" in builtin
        assert "budget" in names
        tool = registry.get("budget")
        assert isinstance(tool, BudgetTool)
        assert tool.is_readonly is True

    def test_budget_in_every_toolset_once(self):
        for name, tools in TOOLSETS.items():
            assert tools.count("budget") == 1, name

    def test_budget_docstring_has_full_manual_sections(self):
        doc = BudgetTool.__doc__ or ""
        for section in (
            "版本:",
            "变更:",
            "## 用途",
            "## 参数",
            "## 示例",
            "## 边界",
            "## 错误处理范式",
            "## 相关工具",
        ):
            assert section in doc, section

    def test_budget_is_permission_auto_allowed(self):
        assert _is_auto_allowed("budget") is True

    def test_tool_returns_structured_numbers(self):
        bn.record_budget_snapshot(
            "s-tool", window=200000, used=142000, threshold=170000
        )
        payload = json.loads(BudgetTool().execute(ToolContext(session_id="s-tool")))
        assert payload["status"] == "ok"
        assert payload["available"] is True
        assert payload["remaining"] == 28000
        assert payload["warn"] is False
        assert payload["notice"] == bn.render_budget_notice(
            window=200000, used=142000, threshold=170000
        )

    @pytest.mark.parametrize("session_id", ["unknown-session", ""])
    def test_tool_without_snapshot_says_unavailable(self, session_id):
        payload = json.loads(BudgetTool().execute(ToolContext(session_id=session_id)))
        assert payload["status"] == "ok"
        assert payload["available"] is False
        assert "remaining" not in payload

    def test_tool_with_zero_usage_says_unavailable(self):
        bn.record_budget_snapshot("s-zero", window=200000, used=0, threshold=170000)
        payload = json.loads(BudgetTool().execute(ToolContext(session_id="s-zero")))
        assert payload["status"] == "ok"
        assert payload["available"] is False
