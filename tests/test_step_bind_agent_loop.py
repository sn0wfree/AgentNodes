"""Step 族绑定协议收敛的**防回流**网（2026-12-09）。

背景：``bind_agent_loop`` + ``self._loop`` 这段样板曾在 8 个 step 类里逐字各抄一遍
（见 docs/design/step-bind-agent-loop-base-class-20261209.md）。本批把它收进
``_core_types.AgentLoopBound``。

**钉的是什么**：
1. **样板本体唯一**——全仓只剩基类一份「``self._loop = agent_loop``」实现，8 个类都不再
   各自定义（防止有人又抄一遍）；
2. **行为不变**——未绑定时 ``_loop`` 为 None；绑定后可读写；可重复绑定（覆盖式）。

**口径说明**：``steps/stop.py::BudgetStopStep`` 也叫 ``bind_agent_loop``，但它存的是
``_agent_loop``（另一个名字、另一种语义），**本批明确不改**（见设计文档 §6）。所以本网
锁的是**样板本体**（函数体为「``self._loop = agent_loop``」的那一份）唯一，而不是
「同名方法」唯一。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agentnodes.kernel.agent._core_types import AgentLoopBound, StepHandler
from agentnodes.kernel.agent.strategy import (
    DefaultCompactionStep,
    DefaultFinalizationStep,
    DefaultLLMCallStep,
    DefaultPreRunStep,
    DefaultProgressStep,
    DefaultResilienceStep,
    DefaultToolExecutionStep,
)
from agentnodes.kernel.agent.strategy.custom_steps import NoOpCompactionStep

#: 收敛目标：8 个曾各抄一遍样板的类
BOILERPLATE_CLASSES = (
    DefaultCompactionStep,
    DefaultFinalizationStep,
    DefaultLLMCallStep,
    DefaultPreRunStep,
    DefaultProgressStep,
    DefaultResilienceStep,
    DefaultToolExecutionStep,
    NoOpCompactionStep,
)

#: 被允许保留「样板本体」的位置（唯一真源）
ALLOWED_HOLDER = "src/agentnodes/kernel/agent/_core_types.py"


def _is_boilerplate_body(node: ast.FunctionDef) -> bool:
    """函数体是否恰好是「``self._loop = agent_loop``」这一段样板。"""
    body = list(node.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    if len(body) != 1:
        return False
    stmt = body[0]
    if not isinstance(stmt, ast.Assign):
        return False
    target = stmt.targets[0]
    return (
        isinstance(target, ast.Attribute)
        and target.attr == "_loop"
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
        and isinstance(stmt.value, ast.Name)
        and stmt.value.id == "agent_loop"
    )


def _boilerplate_definers() -> list[str]:
    """全仓找出定义了「样板本体」的文件（相对仓库根）。"""
    out: list[str] = []
    for path in (ROOT / "src" / "agentnodes").rglob("*.py"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "bind_agent_loop"
                and _is_boilerplate_body(node)
            ):
                out.append(path.relative_to(ROOT).as_posix())
                break
    return sorted(out)


class TestBoilerplateUniqueness:
    """网 1：同一段样板全仓只剩一份。"""

    def test_boilerplate_has_single_implementation(self):
        """「``self._loop = agent_loop``」这份样板只在基类定义一次。"""
        rels = _boilerplate_definers()
        assert rels == [ALLOWED_HOLDER], (
            f"绑定样板必须唯一（{ALLOWED_HOLDER}），实际：{rels}"
        )

    def test_no_step_class_defines_its_own_binding(self):
        """8 个 step 类都不再自带样板——都从基类继承。"""
        for cls in BOILERPLATE_CLASSES:
            assert "bind_agent_loop" not in cls.__dict__, (
                f"{cls.__name__} 又自己抄了一份 bind_agent_loop"
            )

    def test_all_eight_inherit_the_binding_base(self):
        """8 个类都继承 AgentLoopBound（执行型经 StepHandler 间接继承）。"""
        for cls in BOILERPLATE_CLASSES:
            assert issubclass(cls, AgentLoopBound), cls.__name__

    def test_step_handler_carries_the_binding(self):
        """执行型统一底座 StepHandler 本身也带绑定协议。"""
        assert issubclass(StepHandler, AgentLoopBound)


class TestBindingBehaviour:
    """网 2：收进基类后，绑定语义逐字不变。"""

    @pytest.mark.parametrize("cls", BOILERPLATE_CLASSES, ids=lambda c: c.__name__)
    def test_loop_is_none_before_binding(self, cls):
        """未绑定时 ``_loop`` 为 None（迁移前由各类的 __init__ 设置）。"""
        assert cls()._loop is None

    @pytest.mark.parametrize("cls", BOILERPLATE_CLASSES, ids=lambda c: c.__name__)
    def test_bind_then_read(self, cls):
        """绑定后可读到注入的 loop。"""
        sentinel = object()
        step = cls()
        step.bind_agent_loop(sentinel)
        assert step._loop is sentinel

    @pytest.mark.parametrize("cls", BOILERPLATE_CLASSES, ids=lambda c: c.__name__)
    def test_rebind_overwrites(self, cls):
        """重复绑定是覆盖式（迁移前各类的实现同语义）。"""
        step = cls()
        first, second = object(), object()
        step.bind_agent_loop(first)
        step.bind_agent_loop(second)
        assert step._loop is second

    def test_instances_do_not_share_state(self):
        """两个实例的 ``_loop`` 互不影响（类属性默认值 + 实例属性赋值）。"""
        a, b = DefaultCompactionStep(), DefaultCompactionStep()
        sentinel = object()
        a.bind_agent_loop(sentinel)
        assert b._loop is None


class TestUnaffectedSlots:
    """不在本批范围的槽位，行为不得被顺带改掉。"""

    def test_stop_step_keeps_its_own_binding_attribute(self):
        """``BudgetStopStep`` 存的是 ``_agent_loop``（另一个名字），且不读 ``_loop``。"""
        from agentnodes.kernel.agent.strategy.steps.stop import BudgetStopStep

        step = BudgetStopStep()
        sentinel = object()
        step.bind_agent_loop(sentinel)
        assert step._agent_loop is sentinel
        assert not hasattr(step, "_loop")

    def test_continuation_step_stays_unbound(self):
        """``DefaultContinuationStep`` 无绑定方法——保持鸭子类型可跳过。"""
        from agentnodes.kernel.agent.strategy.steps.continuation import DefaultContinuationStep

        assert not hasattr(DefaultContinuationStep(), "bind_agent_loop")
