"""异常层级契约回归锁（2026-12-10 Python 惯用法维度）。

**钉死什么**：

1. **`ConfigError` 全仓只有一个类** —— 此前
   `foundation/errors.py::ConfigError` 与 `foundation/config/config_hub.py::ConfigError`
   **同名不同类**，两处 `except ConfigError` 捕获的集合互不相交（家族那份
   **抓不到** config_hub 抛的）。这是「同名不同义」的定时炸弹。
2. **config_hub 抛的配置错误接入统一层级** —— 家族根
   `StrategyResearchError` 能同时抓到配置错误与 LLM 配置错误。
3. **构造形态兼容** —— 既有调用方写 `ConfigError("...")` 照常工作。

**为什么用 AST 而不是运行时断言**：核心断言是「同名类只有一份」，
那是**源码层**事实（运行时只能看到两个不同的类对象，看不出它们同名）。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "agentnodes"


def _class_defs() -> list[tuple[str, str, list[str], int]]:
    """全仓的类定义：(相对路径, 类名, 基类名列表, 行号)。"""
    out: list[tuple[str, str, list[str], int]] = []
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(SRC).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases: list[str] = []
            for b in node.bases:
                if isinstance(b, ast.Name):
                    bases.append(b.id)
                elif isinstance(b, ast.Attribute):
                    bases.append(b.attr)
            out.append((rel, node.name, bases, node.lineno))
    return out


def _defined_classes_named(name: str) -> list[tuple[str, int]]:
    """全仓定义了指定名字的类（**源码层**同名检查）。"""
    return [(rel, line) for rel, cls, bases, line in _class_defs() if cls == name]


# ── 1. ConfigError 全仓唯一 ──────────────────────────────────────────


def test_config_error_is_defined_only_once():
    """`ConfigError` 只能有一份定义（此前有两份同名不同类）。"""
    hits = _defined_classes_named("ConfigError")
    assert len(hits) == 1, (
        f"`ConfigError` 必须全仓唯一定义，实测 {len(hits)} 处: {hits}"
    )


def test_config_error_lives_in_the_shared_errors_module():
    """那唯一的一份必须在 `foundation/errors.py`（统一层级的家）。"""
    hits = _defined_classes_named("ConfigError")
    assert len(hits) == 1, f"`ConfigError` 定义数异常: {hits}"
    rel, line = hits[0]
    assert rel == "foundation/errors.py", (
        f"`ConfigError` 应定义在 foundation/errors.py，实际 {rel}:{line}"
    )


def test_config_hub_reuses_the_family_error_instead_of_redefining_it():
    """config_hub **不得**自己再定义一个 ConfigError（只允许 import 复用）。"""
    hits = [
        (rel, line)
        for rel, cls, bases, line in _class_defs()
        if cls == "ConfigError" and rel != "foundation/errors.py"
    ]
    assert not hits, f"config_hub 侧仍有本地 ConfigError 定义: {hits}"


# ── 2. config_hub 抛的配置错误接入统一层级 ───────────────────────────


def test_config_hub_error_is_caught_by_the_family_root():
    """家族根能抓到 config_hub 抛的配置错误（此前抓不到）。"""
    from agentnodes.foundation.config.config_hub import ConfigError as HubConfigError
    from agentnodes.foundation.errors import ConfigError as FamilyConfigError
    from agentnodes.foundation.errors import StrategyResearchError

    assert HubConfigError is FamilyConfigError, (
        "config_hub.ConfigError 必须就是家族那份（不得同名另立）"
    )
    assert issubclass(FamilyConfigError, StrategyResearchError)

    with pytest.raises(FamilyConfigError):
        raise HubConfigError("配置文件不存在: x.yaml")

    with pytest.raises(StrategyResearchError):
        raise HubConfigError("配置文件不存在: x.yaml")


# ── 3. 构造形态兼容（只抛消息的既有调用方不受影响） ───────────────────


def test_config_hub_error_keeps_plain_message_construction():
    """既有调用方写 `ConfigError("...")`，必须照常工作。"""
    from agentnodes.foundation.config.config_hub import ConfigError as HubConfigError

    exc = HubConfigError("配置文件不存在: x.yaml")
    assert str(exc) == "配置文件不存在: x.yaml"
    # 家族那份带 details 缺省为空字典 —— 不影响既有调用方。
    assert exc.details == {}

# ── 4. 全仓异常类归位（2026-12-10 收口：9 个游离类） ────────────────

#: 真错误类 —— 必须并入 ``StrategyResearchError`` 家族（宽泛 except 抓得到）。
IN_FAMILY = {
    "ToolError",
    "PermissionDeniedError",
    "SendTurnError",
    "ModelHubError",
    "ProtocolVersionError",
    "InvariantViolation",
}

#: 控制流信号 —— 必须走 ``BaseException``（宽泛 except 抓不到，否则中断/
#: 取消/超时会被降级成一条普通错误结果）。
CONTROL_FLOW_SIGNALS = {"GraphInterrupt", "RunCancelled", "PauseTimeout"}


def test_no_error_class_derives_directly_from_exception_any_more():
    """除家族根以外，不允许再有类直接继承 ``Exception``。"""
    offenders = [
        (rel, cls, line)
        for rel, cls, bases, line in _class_defs()
        if "Exception" in bases
        and cls != "StrategyResearchError"
        and cls not in CONTROL_FLOW_SIGNALS
    ]
    assert not offenders, f"仍有异常类直接继承 Exception: {offenders}"


def test_control_flow_signals_are_not_catchable_as_exception():
    """三个控制流信号必须能被显式 except 捕获，但逃得过 ``except Exception``。"""
    from agentnodes.kernel.agent.signals.pause import PauseTimeout
    from agentnodes.kernel.runtimes.cancel_scope import RunCancelled
    from agentnodes.kernel.runtimes.graph_engine import GraphInterrupt

    for sig in (GraphInterrupt, RunCancelled, PauseTimeout):
        assert issubclass(sig, BaseException), sig.__name__
        assert not issubclass(sig, Exception), (
            f"{sig.__name__} 不得继承 Exception —— 否则 except Exception 会吞掉控制流信号"
        )
        try:
            raise sig("x")
        except Exception:  # noqa: BLE001 —— 正在验证它抓不到
            raise AssertionError(f"{sig.__name__} 被 except Exception 抓到了")
        except sig:
            pass


def test_six_previously_orphaned_errors_are_in_the_family():
    """6 个真错误类现在都由家族根统一捕获（此前 except StrategyResearchError 抓不到）。"""
    from agentnodes.apps.chat.send_turn import SendTurnError
    from agentnodes.foundation.errors import StrategyResearchError
    from agentnodes.foundation.llm.model_hub import ModelHubError
    from agentnodes.foundation.protocol import ProtocolVersionError
    from agentnodes.kernel.agent.tools.core import ToolError
    from agentnodes.kernel.gateway.invariants import InvariantViolation
    from agentnodes.kernel.permission.evaluator import PermissionDeniedError

    for cls in (ToolError, PermissionDeniedError, SendTurnError,
                ModelHubError, ProtocolVersionError, InvariantViolation):
        assert issubclass(cls, StrategyResearchError), (
            f"{cls.__name__} 必须是家族成员（宽泛 except StrategyResearchError 要抓得到）"
        )


def test_tool_error_still_keeps_its_structured_payload():
    """并入家族后 ``ToolError`` 的结构化字段与 err_actionable 载荷不变。"""
    from agentnodes.foundation.errors import StrategyResearchError
    from agentnodes.kernel.agent.tools.core import ToolError

    exc = ToolError("bad arg", expected="int", fix="传整数", tool="t", step="s")
    assert isinstance(exc, StrategyResearchError)
    assert exc.message == "bad arg"
    payload = exc.to_payload()
    assert payload["status"] == "error"
    assert payload["expected"] == "int"
    assert payload["tool"] == "t"


def test_permission_denied_error_still_keeps_its_payload():
    """并入家族后 ``PermissionDeniedError.to_payload`` 的 wire 形态不变。"""
    from agentnodes.kernel.permission.evaluator import PermissionDeniedError

    exc = PermissionDeniedError("denied", target="/etc/passwd")
    payload = exc.to_payload()
    assert payload["status"] == "denied"
    assert payload["error"] == "denied"
    assert payload["target"] == "/etc/passwd"
