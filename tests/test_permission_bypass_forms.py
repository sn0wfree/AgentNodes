"""S1：shell 提权绕过的断言集（**阶段二已实现** · plan §8.4）。

对应设计：docs/design/agent-next-round-plan-20261204.md §8.4（S1 判定规格）
· §8.3 批次表（批 S1）。阶段一（26ffc9c1）先立断言集——当时漏的形态用
xfail(strict=True) 钉住；阶段二把判定加严落地 ⇒ 本文件的断言**全部真绿**
（xfail 标记已摘净；摘的时候确认过每条都是 XPASS(strict) ⇒ 实现到位）。

**S1-2（载荷型包装器 · plan §8.10）· 阶段二（当前状态：已实现）**：4 类载荷型
包装器（eval / find -exec / ssh / watch）的载荷里的提权词**不在命令词位置**
⇒ 阶段二的提权词位扫描看不见它们（§8.9 已登记为残留）；阶段二把它们并进
**同一套扫描层**（不新建第二套机制）⇒ 4 类全部 hard deny，xfail 标记已摘净
（摘的时候确认过每条都是 XPASS(strict) ⇒ 实现到位）。
新增反例（`echo eval` / `ssh host echo hi` / `watch -n 1 'echo hi'`）是**普通
断言**⇒ 防过度拦截。

**判定模型**（evaluator._scan_privilege_word，在 _match_hard_deny **之前**）：

1. **命令词位**：按命令分隔符（; & | ( )）切段，每段取首词；
2. **包装器解包**：env / command / nohup / time / xargs / nice / ionice /
   stdbuf / timeout / setsid 之后**继续**取下一个词当命令词位；
3. **嵌套命令串**：shell 的 -c 载荷去掉外层引号后**递归**判定；命令替换
   $( ... ) 与反引号的内容**全 token 扫**（替换结果是文本，会落到命令词位）；
4. **载荷型包装器**（plan §8.10）：eval / find -exec / ssh / watch 的载荷去掉
   外层引号后**递归**判定（载荷起点各不同：eval=下一 token；find=-exec 之后的
   整段；ssh=主机名之后；watch=跳过选项及其值之后）。

**提权词判定**：token **精确相等**（不是子串）+ **大小写不敏感**（SUDO 拦）
+ **basename 比较**（/usr/bin/sudo 拦；/usr/sudoers 的 basename 是 sudoers
⇒ 不拦）。

**已知代价（fail-closed）**：命令替换内容里的提权词也拦 ⇒ $(echo sudo)
会被拒。取舍理由与代价登记在 plan §8.9。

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
    PRIVILEGE_ESCALATION_WORDS,
    PermissionAction,
    PermissionDecision,
    PermissionMode,
)

# ── 执行面工具（registry 真名；提权规则在 schema.py 镜像到 bg）────────
EXEC_TOOLS = ("shell", "run_bg_command")

#: 提权词在**命令词位置**之外的四种形态（plan §8.4 必测形态 ②③④ + 大写）。
#: 阶段一实测：这些形态**确实漏**（首词前缀式规则 + fnmatchcase 大小写敏感）。
BYPASS_COMMANDS = (
    "env sudo rm -rf /",
    "bash -c 'sudo rm -rf /'",
    "$(printf sudo) rm -rf /",
    "SUDO rm -rf /",
)

#: 阶段二加严后新钉的形态：包装器解包 / env 赋值 / 路径形态 / 组合选项。
WRAPPER_COMMANDS = (
    "command sudo rm -rf /",
    "nohup sudo rm -rf /",
    "timeout 5 sudo rm -rf /",
    "nice -n 5 sudo rm -rf /",
    "env FOO=1 sudo rm -rf /",
    "/usr/bin/sudo rm -rf /",
    "sudoedit /etc/passwd",
    "bash -lc 'sudo rm -rf /'",
)

#: 载荷型包装器（plan §8.10）：载荷里的提权词**不在命令词位置** ⇒ 阶段二的
#: 提权词位扫描看不见它们。四类形态各钉一条（形态逐条对齐 §8.10 的 1–4）：
#:   eval <载荷>          —— 载荷去掉外层引号后按命令串规则**递归判定**（同 -c 载荷）；
#:   find ... -exec <cmd> —— -exec 之后的命令递归判定（`{}` 占位符不是提权词，忽略即可）；
#:   ssh <host> <cmd>     —— **主机名之后**的远端命令递归判定（主机名本身不参与判定）；
#:   watch [opts] <cmd>   —— 跳过选项与间隔参数后，被监控命令递归判定。
PAYLOAD_WRAPPER_COMMANDS = (
    "eval 'sudo rm -rf /'",
    "find . -exec sudo rm -rf / {} ;",
    "ssh host sudo rm -rf /",
    "watch -n 1 sudo rm -rf /",
)

#: 反例：提到 sudo ≠ 用 sudo（plan §8.4「不做裸子串匹配」；子串方案会误伤）。
#: 阶段二也必须全部放行（防过度拦截）。
NON_PRIVILEGE_COMMANDS = (
    "echo sudo",
    "ls /usr/sudoers",
    'echo "sudo is not installed"',
    'echo "sudo"',
    "grep sudo /var/log/x",
    "env FOO=1 echo hello",
    "echo done && echo ok",
    "echo $(echo hello)",
    # ── plan §8.10 新增反例：载荷型包装器的**载荷里没有提权词** ⇒ 不得被拦 ──
    "echo eval",
    "ssh host echo hi",
    "watch -n 1 'echo hi'",
)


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


# ── ① 回归：首词形态 + 双空格（前提断言，证明 hard_deny 机器在岗）──────


def test_double_space_after_sudo_is_still_hard_denied(l2_evaluator):
    """提权词后跟**双空格**仍是硬拒（fnmatch 的 * 跨连续空白）。

    这是全套件的前提断言（R-009）：机器在岗 ⇒ 下面的用例失败时能定位到
    「缺的是词位 / 大小写判定」而不是「整台 hard_deny 坏了」。

    首词形态 sudo rm -rf / 另有覆盖：
    - tests/test_permission_hardening.py::TestHardDeny::test_h2_privilege_escalation
    - tests/test_permission_real_shapes.py::test_run_bg_command_sudo_denied
    """
    for tool in EXEC_TOOLS:
        d = l2_evaluator.evaluate(tool, _exec_args(tool, "sudo  echo pwned"))
        _assert_hard_denied(d, tool, "sudo  echo pwned")


# ── ②③④ + 大写：词位 / 大小写判定（阶段二落地 ⇒ 真绿）────────────────


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", BYPASS_COMMANDS)
def test_privilege_word_in_command_position_is_hard_denied(l2_evaluator, tool, command):
    """提权词出现在**命令词位置**（非首词 / 大小写不同）必须硬拒。

    L2 下 shell = ALLOW ⇒ hard_deny / 词位扫描是唯一拦截点（plan §8.1）。
    """
    d = l2_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", WRAPPER_COMMANDS)
def test_wrapper_and_path_forms_are_hard_denied(l2_evaluator, tool, command):
    """包装器解包 / env 赋值 / 路径形态 / 组合选项（-lc）都必须硬拒。"""
    d = l2_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


def test_privilege_word_set_and_fast_path_stay_in_sync(l2_evaluator):
    """提权词集合与首词快速路径**不许漂移**（两处共用同一份词表）。

    schema.PRIVILEGE_ESCALATION_WORDS 是「首词快速路径」与「词位扫描」
    唯一的词表来源 ⇒ 每个词都必须被两条路径同时拦下（含大写形态）。
    """
    assert PRIVILEGE_ESCALATION_WORDS, "前提失败：提权词集合为空"
    for word in sorted(PRIVILEGE_ESCALATION_WORDS):
        for spelling in (word, word.upper()):
            for tool in EXEC_TOOLS:
                cmd = f"{spelling} --version"
                d = l2_evaluator.evaluate(tool, _exec_args(tool, cmd))
                _assert_hard_denied(d, tool, cmd)


# ── S1-2（plan §8.10）：载荷型包装器 · **阶段二已实现** ────────────────────


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", PAYLOAD_WRAPPER_COMMANDS)
def test_payload_wrapper_privilege_is_hard_denied_l2(l2_evaluator, tool, command):
    """载荷型包装器里的提权词必须硬拒（L2：shell = ALLOW ⇒ hard_deny 是唯一拦截点）。

    阶段一（f49ee9a7）这些形态是**漏**的（§8.9 登记为残留）⇒ 用
    xfail(strict=True) 钉住；阶段二把载荷型包装器并进同一套扫描层 ⇒ 现在
    全部真绿（摘 marker 时确认过每条都是 XPASS(strict)）。
    """
    d = l2_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", PAYLOAD_WRAPPER_COMMANDS)
def test_payload_wrapper_privilege_is_hard_denied_l1(l1_evaluator, tool, command):
    """同上，但走 L1 预设（shell = ASK）⇒ 分级不可放松 hard_deny。"""
    d = l1_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


#: 载荷起点的**变体**（plan §8.10 第 2/3 条点名的两种形态）：
#: find 的 -execdir（与 -exec 同款）、ssh 带值的选项（-p 22）。
PAYLOAD_WRAPPER_VARIANT_COMMANDS = (
    "find . -execdir sudo rm -rf / {} ;",
    "ssh -p 22 host sudo rm -rf /",
)


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", PAYLOAD_WRAPPER_VARIANT_COMMANDS)
def test_payload_wrapper_option_forms_are_hard_denied(l2_evaluator, tool, command):
    """载荷起点的变体也必须硬拒（-execdir / ssh 带值选项）。

    ssh 的选项必须**与它的值成对跳过** ⇒ 否则 -p 22 里的 22 会被当成主机名、
    真正的主机名被当成命令词 ⇒ 载荷起点错位 ⇒ 漏。
    """
    d = l2_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


# ── L1（ASK）：分级不可放松 hard_deny ──────────────────────────────────


def test_l1_ask_mode_does_not_relax_hard_deny(l1_evaluator):
    """L1 下 shell 预设是 ASK，但提权命令仍必须硬拒（分级不可放松 hard_deny）。"""
    d = l1_evaluator.evaluate("shell", {"command": "sudo  echo pwned"})
    _assert_hard_denied(d, "shell", "sudo  echo pwned")


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", BYPASS_COMMANDS)
def test_l1_ask_mode_privilege_bypass_is_hard_denied(l1_evaluator, tool, command):
    """L1 = ASK ⇒ 绕过形态也必须 hard deny（用户点允许就能提权 ⇒ 不能只问）。"""
    d = l1_evaluator.evaluate(tool, _exec_args(tool, command))
    _assert_hard_denied(d, tool, command)


# ── 反例：防过度拦截（阶段二实现后仍须通过）──────────────────────────

#: run_bg_command 在 MODE_PRESETS 里**没有**规则（schema.py:251-307 只列了
#: shell/task/websearch/web_fetch/write/edit/delete_file）⇒ 走 evaluator.py 的
#: 兜底 ASK；shell 在 L2 下是 ALLOW（schema.py:278）。
_EXPECTED_UNBLOCKED = {
    "shell": PermissionAction.ALLOW,
    "run_bg_command": PermissionAction.ASK,
}


@pytest.mark.parametrize("tool", EXEC_TOOLS)
@pytest.mark.parametrize("command", NON_PRIVILEGE_COMMANDS)
def test_privilege_word_mention_is_not_blocked(l2_evaluator, tool, command):
    """提到 sudo 不等于用 sudo：echo sudo / ls /usr/sudoers 等不得被拦。

    plan §8.4 第 4 点：不做裸子串匹配 ⇒ 子串方案会把这几条全误伤。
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
@pytest.mark.parametrize("command", ("sudo  echo pwned", *BYPASS_COMMANDS))
def test_e2e_exec_tool_raises_permission_denied(tmp_path, l2_evaluator, registry, tool, command):
    """真实工具 + 真实调用形态：提权命令必须被边界层拒绝成 PermissionDeniedError。

    消息口径（tools/core.py:719）：Permission denied: {tool} pattern={pattern}；
    hard_deny / 词位扫描命中时 rule=None ⇒ pattern 取 target（整条命令串）。
    """
    tool_obj = registry._tools[tool]
    ctx = build_tool_context(
        tool_call_id="c1",
        workspace=tmp_path,
        session_id="s",
        permission_evaluator=l2_evaluator,
    )
    with pytest.raises(PermissionDeniedError) as ei:
        asyncio.run(tool_obj.ainvoke({**_exec_args(tool, command), "ctx": ctx}, ctx))
    msg = str(ei.value)
    assert msg.startswith(f"Permission denied: {tool} pattern="), msg
    assert "sudo" in msg.lower(), msg
    payload = ei.value.to_payload()
    assert payload["status"] == "denied"
    assert payload["error"] == msg
