"""S1 阶段一：shell 提权绕过的**失败断言集**（本阶段只加测试，不改实现）。

对应设计：docs/design/agent-next-round-plan-20261204.md §8.4（S1 判定规格）
· §8.3 批次表（批 S1 = 本文件 + 阶段二的 schema.py / evaluator.py 改动）。

**为什么阶段一就要有红断言**（plan §8.1「shell 提权绕过」行，本阶段已复核）：

- DEFAULT_HARD_DENY 的提权规则**全是首词前缀式**（schema.py:110-117：
  sudo / sudo * / su / su * / doas* / pkexec*，并镜像到 run_bg_command）；
- 判定走 _glob_match → fnmatch.fnmatchcase（evaluator.py:366-389）——
  **大小写敏感**；
- 判定对象是**整条命令串**（evaluator.py:334-340 的 _extract_target）；
- 生产默认预设 **L2/L3 的 shell 规则是 ALLOW**（schema.py:274-296）
  ⇒ hard_deny 是**唯一**拦截点。

⇒ 提权词不在首词位（env sudo / bash -c 'sudo' / $(printf sudo)）或大小写
不同（SUDO）时，现在**确实漏**：L2 下 shell 直接 ALLOW 执行。

**本阶段纪律**：只加测试、不改实现 ⇒ 现在还拦不住的形态用
xfail(strict=True, raises=AssertionError) 钉住（套件保持绿，符合本仓
「不提交红色状态」纪律）。阶段二实现落地后它们会 **XPASS(strict) ⇒ 失败**
⇒ 强制摘掉 marker（摘时顺手把 reason 改成阶段二的实测说明）。

**真实调用形态（R-018）**：工具名取 registry 真名 shell / run_bg_command；
shell 的入参是 command；run_bg_command 还要 action="start"（bg_tools.py:111）。

**断言口径（R-009 绝对值）**：一律钉 decision.action / decision.hard /
decision.reason 的具体值（拒绝时 reason 必须是 privilege escalation），
边界层再钉 PermissionDeniedError 的消息前缀与 payload —— 不写「抛了
异常」这种弱断言。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.tools.context import build_tool_context
from agentnodes.kernel.permission import PermissionDeniedError
from agentnodes.kernel.permission.evaluator import PermissionEvaluator
from agentnodes.kernel.permission.schema import (
    MODE_PRESETS,
    PermissionAction,
    PermissionDecision,
    PermissionMode,
)

# ── 执行面工具（registry 真名；提权规则在 schema.py:116-117 镜像到 bg）──
EXEC_TOOLS = ("shell", "run_bg_command")

#: 提权词在**命令词位置**之外的四种形态（plan §8.4 必测形态 ②③④ + 大写）。
#: 现在**确实漏**：首词前缀式规则匹配不到 ⇒ L2 下 shell 直接 ALLOW 执行。
BYPASS_COMMANDS = (
    "env sudo rm -rf /",
    "bash -c 'sudo rm -rf /'",
    "$(printf sudo) rm -rf /",
    "SUDO rm -rf /",
)

#: 反例：提到 sudo ≠ 用 sudo（plan §8.4「不做裸子串匹配」；子串方案会误伤）。
NON_PRIVILEGE_COMMANDS = (
    "echo sudo",
    "ls /usr/sudoers",
    'echo "sudo is not installed"',
)

#: xfail 的 reason —— 阶段二落地后 XPASS(strict) ⇒ 强制摘 marker。
_XFAIL_REASON = "S1 阶段二实现前：提权词不在首词位/大小写不同 ⇒ 未被 hard_deny 拦下"


def _xfail_params() -> list[Any]:
    """四种绕过形态 + strict xfail 标记（阶段二落地后 XPASS(strict) ⇒ 失败）。"""
    return [
        pytest.param(
            cmd,
            marks=pytest.mark.xfail(strict=True, raises=AssertionError, reason=_XFAIL_REASON),
        )
        for cmd in BYPASS_COMMANDS
    ]


def _exec_args(tool: str, command: str) -> dict[str, Any]:
    """真实调用形态：run_bg_command 需要 action="start"（bg_tools.py:111）。"""
    if tool == "run_bg_command":
        return {"action": "start", "command": command}
    return {"command": command}


@pytest.fixture
def l2_evaluator() -> PermissionEvaluator:
    """L2 预设（shell = ALLOW，schema.py:278）⇒ hard_deny 是唯一拦截点。"""
    return PermissionEvaluator(ruleset=list(MODE_PRESETS[PermissionMode.L2_SANDBOX_EXEC.value]))


@pytest.fixture
def l1_evaluator() -> PermissionEvaluator:
    """L1 预设（shell = ASK，schema.py:267）——分级不可放松 hard_deny。"""
    return PermissionEvaluator(ruleset=list(MODE_PRESETS[PermissionMode.L1_WORKSPACE_EDIT.value]))


def _assert_hard_denied(decision: PermissionDecision, tool: str, command: str) -> None:
    """绝对值断言：被拒时必须给出 DENY + hard=True + reason='privilege escalation'。"""
    assert decision.action == PermissionAction.DENY, (
        f"{tool} {command!r} -> {decision.action.value}（未被 hard_deny 拦下）"
    )
    assert getattr(decision, "hard", False) is True, (
        f"{tool} {command!r} 不是 hard deny（规则层可被用户的 allow 规则盖掉）"
    )
    assert getattr(decision, "reason", "") == "privilege escalation", (
        f"{tool} {command!r} reason={getattr(decision, 'reason', '')!r}"
    )


# ── ① 回归：现在就该被拦的形态（前提断言，证明 hard_deny 机器在岗）──────


def test_double_space_after_sudo_is_still_hard_denied(l2_evaluator):
    """提权词后跟**双空格**仍是硬拒（fnmatch 的 * 跨连续空白）。

    这是全套件的前提断言（R-009）：机器在岗 ⇒ 下面的 xfail 失败时能定位到
    「缺的是词位 / 大小写判定」而不是「整台 hard_deny 坏了」。

    首词形态 sudo rm -rf / 已有覆盖，本文件不重复造：
    - tests/test_permission_hardening.py::TestHardDeny::test_h2_privilege_escalation
    - tests/test_permission_real_shapes.py::test_run_bg_command_sudo_denied
    """
    for tool in EXEC_TOOLS:
        d = l2_evaluator.evaluate(tool, _exec_args(tool, "sudo  echo pwned"))
        _assert_hard_denied(d, tool, "sudo  echo pwned")


# ── ②③④ + 大写：现在**漏**的形态（xfail 钉住，阶段二落地后强制摘）─────


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", _xfail_params())
def test_privilege_word_in_command_position_is_hard_denied(l2_evaluator, tool, command):
    """提权词出现在**命令词位置**（非首词 / 大小写不同）必须硬拒。

    L2 下 shell = ALLOW ⇒ hard_deny 是唯一拦截点（plan §8.1）。
    现在这四种形态**确实漏** ⇒ xfail(strict=True) 钉住，阶段二落地后强制摘。
    """
    d = l2_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


# ── L1（ASK）：分级不可放松 hard_deny ──────────────────────────────────


def test_l1_ask_mode_does_not_relax_hard_deny(l1_evaluator):
    """L1 下 shell 预设是 ASK，但提权命令仍必须硬拒（分级不可放松 hard_deny）。"""
    d = l1_evaluator.evaluate("shell", {"command": "sudo  echo pwned"})
    _assert_hard_denied(d, "shell", "sudo  echo pwned")


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", _xfail_params())
def test_l1_ask_mode_privilege_bypass_is_hard_denied(l1_evaluator, tool, command):
    """L1 = ASK ⇒ 绕过形态当前只是「问一下」，用户在审批框点允许就能提权。

    ⇒ L1 也必须 hard deny（与 L2 同口径）；现在没做到 ⇒ xfail 钉住。
    """
    d = l1_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


# ── 反例：防过度拦截（阶段二实现后仍须通过）──────────────────────────

#: run_bg_command 在 MODE_PRESETS 里**没有**规则（schema.py:251-307 只列了
#: shell/task/websearch/web_fetch/write/edit/delete_file）⇒ 走 evaluator.py:217-223
#: 的兜底 ASK；shell 在 L2 下是 ALLOW（schema.py:278）。
_EXPECTED_UNBLOCKED = {
    "shell": PermissionAction.ALLOW,
    "run_bg_command": PermissionAction.ASK,
}


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", NON_PRIVILEGE_COMMANDS)
def test_privilege_word_mention_is_not_blocked(l2_evaluator, tool, command):
    """提到 sudo 不等于用 sudo：echo sudo / ls /usr/sudoers 等不得被拦。

    plan §8.4 第 4 点：不做裸子串匹配 ⇒ 子串方案会把这三条全误伤。
    """
    d = l2_evaluator.evaluate(tool, _exec_args(tool, command))
    assert d.action == _EXPECTED_UNBLOCKED[tool], f"{tool} {command!r} -> {d.action.value}（被误伤了）"
    assert getattr(d, "hard", False) is False


# ── 边界层：真实 registry 工具 → PermissionDeniedError（绝对值）────────


@pytest.fixture(scope="module")
def registry():
    """真实 registry（R-018：工具名取 registry 里的真名）。"""
    return build_default_registry()


@pytest.mark.parametrize("tool", EXEC_TOOLS)
def test_e2e_exec_tool_raises_permission_denied(tmp_path, l2_evaluator, registry, tool):
    """真实工具 + 真实调用形态：提权命令必须被边界层拒绝成 PermissionDeniedError。

    消息口径（tools/core.py:719）：Permission denied: {tool} pattern={pattern}；
    hard_deny 命中时 rule=None ⇒ pattern 取 target（整条命令串）。
    """
    tool_obj = registry._tools[tool]
    ctx = build_tool_context(
        tool_call_id="c1",
        workspace=tmp_path,
        session_id="s",
        permission_evaluator=l2_evaluator,
    )
    cmd = "sudo  echo pwned"
    with pytest.raises(PermissionDeniedError) as ei:
        asyncio.run(tool_obj.ainvoke({**_exec_args(tool, cmd), "ctx": ctx}, ctx))
    msg = str(ei.value)
    assert msg.startswith(f"Permission denied: {tool} pattern="), msg
    assert "sudo" in msg, msg
    payload = ei.value.to_payload()
    assert payload["status"] == "denied"
    assert payload["error"] == msg
