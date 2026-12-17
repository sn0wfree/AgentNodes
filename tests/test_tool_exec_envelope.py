"""工具执行信封门禁（P1-5 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P1。

**为什么补这里**：``kernel/agent/runtime/tool_exec.py`` 实测覆盖 50.8%
（47 语句 / 18 未覆盖），未覆盖的是**工具调用的信封构造**：

- ``build_tool_kwargs``（59–68 **整段**）——把 ``workspace`` /
  ``session_id`` / ``ctx`` / ``extra`` 注入工具参数。**语义要点**：
  工具自己声明的同名参数**优先**（不被注入覆盖），否则工具拿到的是
  宿主路径而不是它要的路径。
- ``render_history_output`` 的**兜底分支**（96–105）——主渲染器
  （``tools.result.render_for_llm``）异常时降级成「头尾切 + 截断标记」，
  保证模型至少看到结果的两端（真机 m5 场景：大结果被截断到 30k 内）。
- ``tool_result_message``（109）——tool 消息信封形状。

这三个函数是**纯函数**，无外部依赖，测试成本极低而回归保护高：改错
``build_tool_kwargs`` 的覆盖语义 = 工具收到错的 workspace（跨项目读写
风险）；改错兜底截断 = 模型看不到结果尾部。

诚实边界：不覆盖工具**真实执行**（在 ``loop/tools.py`` 与隔离 worker
一侧，见审计 §5-P1-4）。
"""

from __future__ import annotations

from typing import Any

import pytest

from agentnodes.kernel.agent.runtime import tool_exec
from agentnodes.kernel.agent.runtime.tool_exec import (
    DEFAULT_HISTORY_MAX,
    build_tool_kwargs,
    render_history_output,
    tool_result_message,
)


class TestBuildToolKwargs:
    """工具参数注入。"""

    def test_injects_workspace_session_ctx_and_extra(self):
        ctx = object()
        kwargs = build_tool_kwargs(
            {"path": "a.txt"},
            workspace="/ws",
            session_id="s-1",
            ctx=ctx,
            extra={"flag": True},
        )
        assert kwargs == {
            "path": "a.txt",
            "workspace": "/ws",
            "session_id": "s-1",
            "ctx": ctx,
            "flag": True,
        }

    def test_existing_keys_are_not_overwritten(self):
        """工具自己声明的同名参数优先（不被宿主注入覆盖）。"""
        kwargs = build_tool_kwargs(
            {"workspace": "/tool-own", "session_id": "tool-own"},
            workspace="/host-ws",
            session_id="host-s",
        )
        assert kwargs["workspace"] == "/tool-own"
        assert kwargs["session_id"] == "tool-own"

    def test_non_dict_arguments_become_empty(self):
        """非法 arguments（None / 字符串 / 列表）→ 空 dict，不抛。"""
        assert build_tool_kwargs(None) == {}
        assert build_tool_kwargs("not a dict") == {}
        assert build_tool_kwargs(["a"]) == {}

    def test_none_injections_are_skipped(self):
        kwargs = build_tool_kwargs({"a": 1})
        assert kwargs == {"a": 1}
        assert "workspace" not in kwargs
        assert "session_id" not in kwargs
        assert "ctx" not in kwargs

    def test_empty_extra_is_ignored(self):
        assert build_tool_kwargs({"a": 1}, extra={}) == {"a": 1}


class TestRenderHistoryOutput:
    """模型可见的结果渲染 + 兜底截断。"""

    def test_short_text_passes_through(self):
        assert render_history_output("hello") == "hello"

    def test_default_max_chars_is_30k(self):
        assert DEFAULT_HISTORY_MAX == 30_000

    def test_fallback_head_tail_cut_when_renderer_fails(self, monkeypatch):
        """主渲染器异常 → 降级成头尾切（模型仍能看到结果两端）。"""
        import agentnodes.kernel.agent.tools.result as result_mod

        def _boom(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            raise RuntimeError("renderer down")

        monkeypatch.setattr(result_mod, "render_for_llm", _boom)

        text = "A" * 50 + "B" * 50
        out = render_history_output(text, max_chars=20)
        assert out.startswith("A" * 10)
        assert out.endswith("B" * 10)
        assert "[truncated 80 chars]" in out

    def test_fallback_without_truncation_returns_full_text(self, monkeypatch):
        import agentnodes.kernel.agent.tools.result as result_mod

        def _boom(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            raise RuntimeError("renderer down")

        monkeypatch.setattr(result_mod, "render_for_llm", _boom)
        assert render_history_output("short", max_chars=0) == "short"

    def test_fallback_converts_non_string_output(self, monkeypatch):
        import agentnodes.kernel.agent.tools.result as result_mod

        def _boom(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
            raise RuntimeError("renderer down")

        monkeypatch.setattr(result_mod, "render_for_llm", _boom)
        assert render_history_output(123, max_chars=10) == "123"

    def test_none_max_chars_falls_back_to_default(self, monkeypatch):
        """max_chars=None → 用默认 30k（不是「不截断」）。"""
        seen: dict[str, Any] = {}

        import agentnodes.kernel.agent.tools.result as result_mod

        def _spy(result, max_chars=30_000):  # noqa: ANN001, ANN202
            seen["max_chars"] = max_chars
            return "rendered"

        monkeypatch.setattr(result_mod, "render_for_llm", _spy)
        assert render_history_output("x", max_chars=None) == "rendered"
        assert seen["max_chars"] == DEFAULT_HISTORY_MAX


class TestToolResultMessage:
    def test_message_shape(self):
        msg = tool_result_message("c1", "结果")
        assert msg == {
            "role": "tool",
            "tool_call_id": "c1",
            "content": "结果",
        }


class TestErrorPayloads:
    """工具错误/缺失信封（与真机 m5 观察到的行为一致）。"""

    def test_missing_tool_payload(self):
        class _TC:
            id = "c9"
            name = "ghost"

        event, msg = tool_exec.missing_tool_payload(_TC())
        assert event["status"] == "error"
        assert event["ok"] is False
        assert event["result"] == "tool not in registry"
        assert msg["role"] == "tool"
        assert msg["tool_call_id"] == "c9"
        assert '"status": "error"' in msg["content"]
        assert "not found" in msg["content"], "模型侧消息必须说明工具缺失"

    def test_guard_denied_payload(self):
        class _TC:
            id = "c8"
            name = "danger"

        event, msg = tool_exec.guard_denied_payload(_TC(), "permission denied")
        assert event["status"] == "denied"
        assert event["ok"] is False
        assert event["result"] == "permission denied"
        assert '"status": "denied"' in msg["content"]
        assert "permission denied" in msg["content"]

    def test_classify_tool_output_marks_error(self):
        out = tool_exec.classify_tool_output('{"status": "error", "x": 1}')
        assert out["is_error"] is True
        assert out["preview"].startswith('{"status": "error"')

    def test_classify_tool_output_normal(self):
        out = tool_exec.classify_tool_output("普通结果")
        assert out["is_error"] is False
        assert out["full"] == "普通结果"


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
