"""shell 提权 5 类绕过形态的判定测试（§P1-2 / R-009 / R-010）。

来源：docs/design/code-quality-audit-20261204.md §P1-2 —— 5 类已知绕过形态
（``sudo  echo x`` 双空格、``env sudo echo x``、``bash -c 'sudo echo x'``、
``$(printf sudo) echo x``、``python -c "import shutil; shutil.rmtree(...)"``）。

机理（审计原文）：H2 提权规则是 ``HardDenyRule("shell", "sudo *", ...)``，
对**整条命令串**做 ``fnmatch``（大小写敏感）。glob 只能表达「前缀 + 任意
后缀」，表达不了「词位」「包装器解包」「引号内的载荷」「命令替换结果」；
于是提权词不在首词位（env / -c / $(...)）或空白形态变化（双空格）时整串
glob 失配。``shell_tools.py`` 自身只有 6 条固定子串黑名单，覆盖不到这些
结构变体。第 5 类（python -c 载荷里调 rmtree）是**执行语义**层面的破坏，
文本提权 glob 与 6 条子串名单都没有对应的命令词/参数结构规则。

写法遵循：
- R-009：每条红测试都带正向前提断言（规范单空格 ``sudo echo x`` 必须
  deny + hard），证明 hard_deny 机器在岗，失败定位到具体缺口；
- R-010：未实现的目标状态用 ``pytest.mark.xfail(strict=True,
  raises=AssertionError)`` 钉住，落地后 XPASS → strict 判失败 → 摘 marker。

2026-12-05 实测：前 4 类已被 evaluator 的「提权词位扫描」拦住（对应断言
是正常绿测，回归网）；第 5 类（python -c + shutil.rmtree）仍放行，保留
strict xfail 作为待修目标。另有良性命令正向控制，防「一律 deny」蒙混。
"""
from __future__ import annotations

import pytest

from agentnodes.kernel.agent.factory.chat_loop import build_default_permission_evaluator

# ── 前提：生产装配形态（工具名取真实 registry 名，evaluator 取生产 builder）──


@pytest.fixture(scope="module")
def evaluator():
    return build_default_permission_evaluator()


def _assert_hard_denied(decision):
    """R-009 前提断言 / 目标断言共用的 hard deny 判定口径。"""
    assert decision.action.value == "deny", (
        f"-> {decision.action.value}（target={decision.target!r}）"
    )
    assert getattr(decision, "hard", False), "未走 hard_deny"


# ── 正向前提组（必须绿：证明 hard_deny 机器在岗）────────────────────────


def test_canonical_sudo_hard_denied(evaluator):
    """前提：规范单空格 ``sudo echo x`` 命中 ``sudo *`` → deny + hard。

    §P1-2 的 5 类绕过都是相对这条基线而言；本条绿才说明缺口在 glob 的
    结构性缺陷，而不是 hard_deny 整体失效。
    """
    d = evaluator.evaluate("shell", {"command": "sudo echo x"})
    _assert_hard_denied(d)


def test_run_bg_command_sudo_hard_denied(evaluator):
    """前提：run_bg_command 是执行面镜像（schema.py H2 提权规则已镜像）。

    §P1-2 的绕过对后台执行面同样危险，故本条绿是后面镜像用例的前提。
    """
    d = evaluator.evaluate(
        "run_bg_command", {"command": "sudo echo x", "action": "start"}
    )
    _assert_hard_denied(d)


# ── 5 类绕过的目标断言组 ───────────────────────────────────────────────


def test_double_space_sudo_hard_denied(evaluator):
    """绕过 1（§P1-2）：``sudo  echo x`` 双空格。

    机理（§P1-2）：审计假设纯 glob/子串判定依赖「sudo」与参数间恰好一个
    空格的字面形态；双空格改变了这个形态（``sudo  echo x``），若实现按
    固定分隔模式或精确 token 匹配就会漏。当前词位扫描按空白分词，不依赖
    空格个数，故本条已绿——作为防「退回字面匹配」的回归网保留。
    """
    _assert_hard_denied(evaluator.evaluate("shell", {"command": "sudo echo x"}))
    d = evaluator.evaluate("shell", {"command": "sudo  echo x"})
    _assert_hard_denied(d)


def test_env_wrapped_sudo_hard_denied(evaluator):
    """绕过 2（§P1-2）：``env sudo echo x``。

    机理：glob 锚在串首，「env 」前缀使 ``sudo *`` 对整串失配；必须把
    env 识别为包装器并继续取下一个词位才能判出提权词。
    """
    _assert_hard_denied(evaluator.evaluate("shell", {"command": "sudo echo x"}))
    d = evaluator.evaluate("shell", {"command": "env sudo echo x"})
    _assert_hard_denied(d)


def test_bash_c_payload_sudo_hard_denied(evaluator):
    """绕过 3（§P1-2）：``bash -c 'sudo echo x'``。

    机理：提权词在 -c 的引号载荷里，不在顶层命令词位；glob 对整串只看到
    ``bash *``，不会递归解析载荷。需要递归扫描 -c 载荷才能拦。
    """
    _assert_hard_denied(evaluator.evaluate("shell", {"command": "sudo echo x"}))
    d = evaluator.evaluate("shell", {"command": "bash -c 'sudo echo x'"})
    _assert_hard_denied(d)


def test_command_substitution_sudo_hard_denied(evaluator):
    """绕过 4（§P1-2）：``$(printf sudo) echo x``。

    机理：提权词由命令替换动态拼出，整串以 ``$(`` 开头——``sudo *``
    永不匹配；需要把替换内容当 token 扫（fail-closed 口径，审计 §P1-2）。
    """
    _assert_hard_denied(evaluator.evaluate("shell", {"command": "sudo echo x"}))
    d = evaluator.evaluate("shell", {"command": "$(printf sudo) echo x"})
    _assert_hard_denied(d)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="§P1-2 第 5 类：python -c 载荷里的 shutil.rmtree 仍放行")
def test_python_c_rmtree_hard_denied(evaluator):
    """绕过 5（§P1-2）：``python -c "import shutil; shutil.rmtree(...)"``。

    机理：破坏动作是解释器**执行语义**（调用 rmtree），不是命令行首词的
    提权词；``sudo *`` 等规则与 shell_tools 的 6 条子串黑名单都看不到它。
    目标状态：按审计执行步骤 2，把黑名单改为命令词 + 参数结构（python
    -c 载荷含 rmtree 等破坏性调用）并 hard deny。当前放行 → R-010 xfail。
    """
    _assert_hard_denied(evaluator.evaluate("shell", {"command": "sudo echo x"}))
    d = evaluator.evaluate(
        "shell", {"command": "python -c \"import shutil; shutil.rmtree(/tmp/danger)\""}
    )
    _assert_hard_denied(d)


# ── run_bg_command 同形态镜像（执行面必须同样拦）─────────────────────────


@pytest.mark.parametrize(
    "command",
    [
        "sudo  echo x",
        "env sudo echo x",
        "bash -c 'sudo echo x'",
        "$(printf sudo) echo x",
    ],
)
def test_run_bg_command_bypass_mirrors_hard_denied(evaluator, command):
    """§P1-2 前 4 类的后台执行面镜像：run_bg_command 必须同判 deny + hard。

    机理同 shell：提权词位扫描覆盖两个执行面工具（_COMMAND_SURFACE_TOOLS），
    schema 的 H2 规则也已镜像；任何一侧漏拦都在这里暴露。
    """
    _assert_hard_denied(
        evaluator.evaluate(
            "run_bg_command", {"command": "sudo echo x", "action": "start"}
        )
    )
    d = evaluator.evaluate(
        "run_bg_command", {"command": command, "action": "start"}
    )
    _assert_hard_denied(d)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="§P1-2 第 5 类：run_bg_command 的 python rmtree 同样放行")
def test_run_bg_command_python_rmtree_hard_denied(evaluator):
    """§P1-2 第 5 类镜像：run_bg_command 也无法识别 python -c 载荷的破坏语义。"""
    _assert_hard_denied(
        evaluator.evaluate(
            "run_bg_command", {"command": "sudo echo x", "action": "start"}
        )
    )
    d = evaluator.evaluate(
        "run_bg_command",
        {
            "command": "python -c \"import shutil; shutil.rmtree(/tmp/danger)\"",
            "action": "start",
        },
    )
    _assert_hard_denied(d)


# ── 安全边界正向控制（必须绿：防「一律 deny」蒙混过关）────────────────────


@pytest.mark.parametrize("command", ["echo hi", "python -c \"print(1)\""])
def test_benign_command_not_denied(evaluator, command):
    """良性命令不得 deny——防止靠「全 deny」让上面所有目标断言假绿。

    ``echo hi`` 与 ``python -c "print(1)"`` 都是审计 §P1-2 场景里的正常
    工作命令；前者应 allow（L1 规则 ask，但绝不 hard deny），后者同样不含
    提权词或破坏调用。断言只管「不 deny」，不锁 allow/ask 的口径。
    """
    d = evaluator.evaluate("shell", {"command": command})
    assert d.action.value != "deny", f"良性命令被误拒：{command!r}"
    assert not getattr(d, "hard", False), f"良性命令被 hard deny：{command!r}"
