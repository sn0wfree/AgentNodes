"""M3 阶段 1 B2：三侧差分测试——参照实现 / bare / 生产默认路径。

方案：docs/design/agent-stage1-bare-loop-plan-20261202.md §3 B2。
**subprocess 模式**（与 ``test_loop_engine_equivalence.py`` 同款——async
引擎与 pytest 事件循环冲突，实测挂起）。每个场景一个子进程，输出
**三行 JSON**（reference / bare / production），逐字段互比。

**判定规则**：
- ``bare`` vs ``reference``：**必须全等**（含 messages 投影）——两者
  语义应当一致；不等即缺陷（或需登记）。
- ``production`` vs ``bare``：默认必须全等；**差异仅当该场景登记于
  ``ALLOWED_DIFFS``**（每条必须带 ``reason`` 与 ``expires``——防"登记了
  就忘"）。未登记的差异 = 失败。

**「production」的语义**：默认 react strategy、全部外围机制在位
（compaction/预算判定/no-progress 审批/熔断/注入）——即与 bare 相反的
"全副武装"侧。它不是旧 legacy 引擎（那是遗产网，U6 待删）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# ── 登记差异 ────────────────────────────────────────────────────────
# 每条必须含 reason / expires；prod_overrides 里 value=None 表示该字段
# 对 production 跳过比较。
ALLOWED_DIFFS: dict[str, dict] = {
    "budget_exhausted": {
        "reason": (
            "预算判定是 bare/参照 显式关闭的外围机制（B1 关闭清单）；"
            "生产的 budget 停机是独有能力——能力差异，非语义差"
        ),
        "expires": (
            "永久登记（阶段 2 预算移入 BudgetHook 后语义不变——bare 依旧"
            "无预算）；每季度复核一次"
        ),
        "prod_overrides": {
            "finished_reason": "budget",
            "success": False,
            # budget=0.0 → engine precheck 立即停机，messages 停留在初始态
            "messages": None,
        },
    },
}

#: 可比较字段（LoopResult 同形 + messages 投影）
_FIELDS = (
    "answer", "finished_reason", "iterations",
    "tool_calls_made", "success", "messages",
)

_INNER = r'''
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, r"{root}")
sys.path.insert(0, r"{root}\src")

from agentnodes.foundation.llm import LLMConfig, LLMResponse, ToolCall
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.strategy import BareStrategy
from agentnodes.kernel.agent.strategy.loop_strategy import LoopConfig
from agentnodes.kernel.agent.loop.spec import (
    ContextSpec, LoopSpec, RuntimeSpec, ScopeSpec,
)
from tests._fixtures.reference_loop import reference_run


class MockLLM:
    def __init__(self, responses):
        self.responses = list(responses)

    def chat(self, messages, **kwargs):
        if not self.responses:
            raise RuntimeError("MockLLM exhausted")
        return self.responses.pop(0)

    async def achat(self, messages, **kwargs):
        """arun（async 路径）走 achat——同步/异步都必须打桩（equivalence 同款）。"""
        return self.chat(messages, **kwargs)


def _boom_registry():
    """非 transient 抛错工具（RuntimeError 不在重试清单 → 一次失败即回灌）。"""
    from agentnodes.kernel.agent.tools.core import BaseTool, ToolRegistry

    class BoomTool(BaseTool):
        name = "boom"
        description = "always raises RuntimeError"
        parameters = {}

        def execute(self, **kwargs):
            raise RuntimeError("boom!")

    registry = ToolRegistry()
    registry.register(BoomTool())
    return registry


def _parse(responses_json):
    parsed = []
    for r in responses_json:
        tc_objs = [
            ToolCall(id=tc["id"], name=tc["name"], arguments=tc.get("arguments", {}))
            for tc in (r.get("tool_calls") or [])
        ]
        parsed.append(LLMResponse(
            content=r.get("content", ""),
            tool_calls=tc_objs,
            finish_reason=r.get("finish_reason", "stop"),
            usage=r.get("usage") or {},
        ))
    return parsed


def _project(loop_result):
    """LoopResult → 与 reference.project_messages 同形的投影。"""
    from tests._fixtures.reference_loop import project_messages

    return project_messages(loop_result.messages)


async def main():
    scenario = sys.argv[1]
    responses = _parse(json.loads(sys.argv[2]))
    max_iter = int(sys.argv[3])
    registry_kind = sys.argv[4]
    prod_extra = json.loads(sys.argv[5])

    # 三侧**共享同一 workspace**：workspace 类工具（list_history 等）的
    # 输出含绝对路径——不同 ws → messages 不可比。registry 同理共享同构
    # （每侧独立 build_default_registry() 同款即可）。
    import tempfile

    ws = Path(tempfile.mkdtemp())
    (ws / "strategies" / "foo").mkdir(parents=True)

    registry = _boom_registry() if registry_kind == "boom" else build_default_registry()

    # ── reference（纯函数，同 registry 对象 → 工具语义单源）─────────
    ref = reference_run(
        "测试任务", list(responses), registry,
        max_iterations=max_iter, workspace=ws,
    )

    # ── bare（strategy=noop 四槽 + minimal 旁路）───────────────────
    from agentnodes.foundation.config import settings as _settings  # noqa: F401
    from agentnodes.kernel.agent.loop.spec import BudgetSpec

    cfg = LLMConfig(api_key="sk-test")
    spec = LoopSpec(
        minimal=True,
        budget=BudgetSpec(max_iterations=max_iter),
        runtime=RuntimeSpec(stream_mode=False),
        context=ContextSpec(strategy=BareStrategy(LoopConfig(max_iterations=max_iter))),
        scope=ScopeSpec(workspace=ws),
    )
    bare_loop = AgentLoop(cfg, _boom_registry() if registry_kind == "boom"
                          else build_default_registry(), spec=spec)
    mock_bare = MockLLM(list(responses))
    bare_loop.client.chat = mock_bare.chat
    bare_loop.client.achat = mock_bare.achat
    r_bare = await bare_loop.arun("测试任务")

    # ── production（默认 react，全副武装）──────────────────────────
    prod_loop = AgentLoop(
        stream_mode=False,
        config=LLMConfig(api_key="sk-test"),
        registry=_boom_registry() if registry_kind == "boom"
        else build_default_registry(),
        workspace=ws,
        max_iterations=max_iter,
        **prod_extra,
    )
    mock_prod = MockLLM(list(responses))
    prod_loop.client.chat = mock_prod.chat
    prod_loop.client.achat = mock_prod.achat
    r_prod = await prod_loop.arun("测试任务")

    for r in (
        ref,
        {
            "answer": r_bare.answer,
            "finished_reason": r_bare.finished_reason,
            "iterations": r_bare.iterations,
            "tool_calls_made": r_bare.tool_calls_made,
            "success": r_bare.success,
            "messages": _project(r_bare),
        },
        {
            "answer": r_prod.answer,
            "finished_reason": r_prod.finished_reason,
            "iterations": r_prod.iterations,
            "tool_calls_made": r_prod.tool_calls_made,
            "success": r_prod.success,
            "messages": _project(r_prod),
        },
    ):
        print(json.dumps(r, ensure_ascii=False, default=str))

asyncio.run(main())
'''.replace("{root}", str(ROOT))


def _run_three_sides(scenario: str, responses: list, *,
                     max_iter: int = 5, registry_kind: str = "default",
                     prod_extra: dict | None = None) -> tuple[dict, dict, dict]:
    payload = json.dumps(responses, ensure_ascii=False)
    r = subprocess.run(
        [sys.executable, "-c", _INNER, scenario, payload, str(max_iter),
         registry_kind, json.dumps(prod_extra or {})],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=str(ROOT), timeout=120,
    )
    if r.returncode != 0:
        pytest.fail(f"{scenario} subprocess failed:\n{r.stdout}\n{r.stderr}")
    lines = [ln for ln in r.stdout.strip().splitlines() if ln.startswith("{")]
    if len(lines) != 3:
        pytest.fail(f"{scenario}: expected 3 JSON lines, got {len(lines)}:\n{r.stdout}")
    ref, bare, prod = (json.loads(ln) for ln in lines)
    return ref, bare, prod


def _assert_differential(scenario: str, responses: list, *,
                         max_iter: int = 5, registry_kind: str = "default",
                         prod_extra: dict | None = None) -> None:
    ref, bare, prod = _run_three_sides(
        scenario, responses, max_iter=max_iter,
        registry_kind=registry_kind, prod_extra=prod_extra,
    )
    # 1) bare vs reference：必须全等（含 messages 投影）
    for key in _FIELDS:
        assert bare[key] == ref[key], (
            f"{scenario}.{key}: bare={bare[key]!r} reference={ref[key]!r}"
        )
    # 2) production vs bare：默认全等；差异必须登记
    if scenario in ALLOWED_DIFFS:
        entry = ALLOWED_DIFFS[scenario]
        assert entry.get("reason") and entry.get("expires"), (
            f"{scenario}: ALLOWED_DIFFS 条目缺 reason/expires"
        )
        overrides = entry.get("prod_overrides", {})
        for key in _FIELDS:
            if key in overrides:
                expected = overrides[key]
                if expected is None:
                    continue  # 显式跳过比较
                assert prod[key] == expected, (
                    f"{scenario}.{key}: prod={prod[key]!r} != 登记 {expected!r}"
                )
            else:
                assert prod[key] == bare[key], (
                    f"{scenario}.{key}: prod={prod[key]!r} bare={bare[key]!r}"
                    f"（未登记的差异）"
                )
    else:
        for key in _FIELDS:
            assert prod[key] == bare[key], (
                f"{scenario}.{key}: prod={prod[key]!r} bare={bare[key]!r}"
                f"（未登记的差异——若属有意差异，请登记进 ALLOWED_DIFFS）"
            )


def _tool(name: str = "list_history", **args) -> dict:
    return {"content": "", "tool_calls": [
        {"id": "c1", "name": name, "arguments": args or {}},
    ], "finish_reason": "tool_calls"}


def _text(content: str) -> dict:
    return {"content": content, "tool_calls": [], "finish_reason": "stop"}


class TestThreeSideDifferential:
    """8 场景矩阵：参照 / bare / 生产 三侧对照（方案 §3 B2）。"""

    def test_pure_text(self):
        _assert_differential("pure_text", [_text("最终答案")])

    def test_tool_then_text(self):
        _assert_differential("tool_then_text", [_tool(), _text("工具跑完了")])

    def test_multi_tool_rounds(self):
        _assert_differential("multi_tool_rounds", [
            _tool(), _tool(), _text("两轮工具完成"),
        ])

    def test_tool_error_read_missing(self):
        """read 不存在文件 → 工具返回 error JSON（非异常）→ 回灌 → 文本。"""
        _assert_differential("tool_error_read_missing", [
            _tool("read", path="nope.txt"), _text("文件不存在"),
        ])

    def test_tool_exception_runtime_error(self):
        """非 transient 异常（RuntimeError）→ 一次失败即错误回灌 → 文本。

        刻意避开 transient（ValueError 等）——生产会重试 2 次，参照不重试，
        那是已知的实现差异（非语义），由场景选择规避。
        """
        _assert_differential("tool_exception_runtime_error", [
            _tool("boom"), _text("恢复"),
        ], registry_kind="boom")

    def test_empty_text(self):
        _assert_differential("empty_text", [_text("")])

    def test_max_iterations_hit(self):
        _assert_differential("max_iterations_hit", [
            _tool(), _text("不应到达"),
        ], max_iter=1)

    def test_budget_exhausted_allowed_diff(self):
        """预算耗尽：生产的独有能力（登记差异）——bare/参照 无预算正常完成。"""
        _assert_differential("budget_exhausted_allowed_diff", [
            _text("预算内"),
        ], prod_extra={"strategy": {
            "name": "react", "config": {"budget_max_seconds": 0.0},
        }})
