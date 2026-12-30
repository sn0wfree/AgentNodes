"""Permission evaluator — 决策流水线（批次 6 改造）。

**流水线**（任一步 deny 即终止）::

    0. 提权词位扫描（执行面工具；独立层，plan §8.4 加严）
    1. hard_deny 双匹配（独立层，不可覆盖，P1 修复）
    2. 规则匹配：last-match-wins（用户 YAML / 模式预设）
       —— **在 R0 之前**：旧实现 R0 快路径让 read 的用户规则成为死代码
    3. R0 只读快路径（无规则命中时）
    4. 兜底 ASK
    5. 非交互降级：**一切** ASK → DENY（interactive=False）
    6. on_decision 审计回调（每次决策）

Ported from opencode ``packages/opencode/src/permission/index.ts:21-99``.
The evaluator's only job is to pick a verdict; persisting the user's
"always" choice is handled by ``rules_io.save_rule`` from the gateway
layer (see ``approvals.py``).
"""

from __future__ import annotations

import fnmatch
import logging
import os
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from agentnodes.foundation.errors import StrategyResearchError
from agentnodes.foundation.patch.grammar import iter_patch_paths
from agentnodes.kernel.permission.schema import (
    DEFAULT_HARD_DENY,
    MODE_PRESETS,
    PRIVILEGE_ESCALATION_REASON,
    PRIVILEGE_ESCALATION_WORDS,
    HardDenyRule,
    Permission,
    PermissionAction,
    PermissionDecision,
    PermissionMode,
    PermissionRule,
)

logger = logging.getLogger(__name__)

#: registry 真实工具名 -> 枚举规范名（缺陷 2，2026-11-11）。
#: 事实源：``build_default_registry()`` 的工具名 vs ``Permission`` 枚举值。
#: 名称不一致的工具须登记别名；新增工具时**两边名字必须对齐**，
#: 分歧就登记到这里（R-018：安全判定必须认真实调用形态）。
_TOOL_ALIASES: dict[str, str] = {
    "webfetch": Permission.WEB_FETCH.value,
    "restore_file": Permission.EDIT.value,
}

#: 直接调用 evaluate(tool, args)（未传工具声明）时按通用参数名提取路径目标。
#: 真实工具调用经 BaseTool.path_params 传入声明；声明完整性由路径参数门禁把守。
_DEFAULT_PATH_PARAM_NAMES: tuple[str, ...] = (
    "path",
    "file_path",
    "filepath",
    "source_file",
    "cwd",
    "log",
    "pathspec",
)


class PermissionDeniedError(StrategyResearchError):
    """Raised when the evaluator returns ``action == DENY`` or the
    user picked ``reject`` (one-shot or permanent).

    The error message is what the agent loop surfaces back to the
    LLM as a tool error (matching the rest of the codebase's
    err_actionable pattern).
    """

    def __init__(
        self,
        message: str,
        *,
        rule: PermissionRule | None = None,
        target: str = "",
    ) -> None:
        super().__init__(message)
        self.message = str(message)
        self.rule = rule
        self.target = target

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "denied",
            "error": self.message,
        }
        if self.rule is not None:
            payload["rule"] = {
                "permission": self.rule.permission,
                "pattern": self.rule.pattern,
                "action": self.rule.action.value,
            }
        if self.target:
            payload["target"] = self.target
        return payload


# ── Default ruleset (used when the user file is empty / absent) ──
# Tier R0 tools (read-only) are auto-allowed at the evaluator level
# (see ``_is_auto_allowed``) — no need to list them in defaults.
#
# **批次 6**：默认规则集 = ``MODE_PRESETS[L1]``（工作区编辑模式）。
# write/edit 从 ask 变 allow 是**有意的行为变更**——checklist E3
# 「能写任意工作区文件」的前提；workspace 边界由 PathWhitelist 把守。
# 旧表（全 ask）已被 L0–L4 分级取代；用户 YAML 仍叠加在预设之后。


DEFAULT_RULES: list[PermissionRule] = list(
    MODE_PRESETS[PermissionMode.L1_WORKSPACE_EDIT.value]
)


def _is_auto_allowed(tool_name: str) -> bool:
    """R0 tools (pure read / list / search) never trigger a prompt.

    M3-A：``grep`` 为新增内容搜索（纯只读）——进 R0 与 plan 只读集。
    """
    return tool_name in {
        Permission.READ_FILE.value,
        Permission.LIST_FILES.value,
        Permission.LIST_HISTORY.value,
        "grep",
        "budget",  # G8（阶段6批④）：纯只读上下文预算自查，不弹审批
        "read_tool_result",  # 只读本会话落盘工具结果，不弹审批
    }


# ── 提权词位扫描（阶段二加严 · plan §8.4）──────────────────────────────
#
# hard_deny 的提权规则是**首词前缀式**（schema._PRIVILEGE_FAST_PATH）且走
# fnmatch（大小写敏感）⇒ 提权词不在首词位（env sudo / bash -c 'sudo' /
# $(printf sudo)）或大小写不同（SUDO）时**漏**（L2 下 shell = ALLOW ⇒
# 直接执行）。这一层在 _match_hard_deny **之前**补齐，命中即 hard deny。
#
# 扫描范围（主策硬规格）：
# ① **命令词位**：按分隔符切段，每段取首词；
# ② **包装器解包**：env / command / nohup / ... 之后继续取下一个词；
# ③ **嵌套命令串**：shell 的 -c 载荷递归判定；命令替换内容**全 token 扫**；
# ④ **载荷型包装器**（plan §8.10）：eval / find -exec / ssh / watch 的载荷里
#    的提权词**不在命令词位置** ⇒ 显式取载荷再递归判定。
#
# **普通引号参数不扫** ⇒ "echo \"sudo is not installed\"" 仍放行。
# 已知代价：命令替换内容里的提权词也拦（"$(echo sudo)" 被拒）——fail-closed。

#: 执行面工具：只有这两个工具的 target 是「命令串」（见 _extract_target）。
_COMMAND_SURFACE_TOOLS = frozenset(
    {
        Permission.RUN_COMMAND.value,
        Permission.RUN_BG_COMMAND.value,
    }
)

#: 包装器：解包后**继续**取下一个词当命令词位。
_COMMAND_WRAPPERS = frozenset(
    {
        "command",
        "env",
        "ionice",
        "nice",
        "nohup",
        "setsid",
        "stdbuf",
        "sudoedit",
        "time",
        "timeout",
        "xargs",
    }
)

#: 交互式 shell：-c 载荷要递归判定。
_COMMAND_SHELLS = frozenset(
    {
        "ash",
        "bash",
        "csh",
        "dash",
        "ksh",
        "sh",
        "tcsh",
        "zsh",
    }
)

#: 载荷型包装器（plan §8.10）：命令词位命中后，载荷里的提权词**不在命令词
#: 位置** ⇒ 必须显式取载荷再递归判定。四类只在「载荷起点」不同：
#:   eval <载荷>            —— 下一 token 即载荷（引号在 _read_token 已去）；
#:   find ... -exec <cmd>   —— -exec/-execdir 之后的整段（到分号之前）；
#:   ssh <host> <cmd>       —— 主机名之后的远端命令（主机名不是命令词）；
#:   watch [opts] <cmd>     —— 跳过选项**及其值**后的被监控命令。
_PAYLOAD_WRAPPERS = frozenset(
    {
        "eval",
        "find",
        "ssh",
        "watch",
    }
)

#: ssh 的「带值选项」：选项与它的值要成对跳过（否则 -p 22 里的 22 会被当成主机名）。
_SSH_VALUE_OPTIONS = frozenset(
    {
        "-b",
        "-c",
        "-D",
        "-e",
        "-E",
        "-F",
        "-I",
        "-i",
        "-J",
        "-L",
        "-l",
        "-m",
        "-O",
        "-o",
        "-p",
        "-Q",
        "-R",
        "-S",
        "-w",
        "-W",
    }
)

#: watch 的「带值选项」：目前只有间隔秒数（-n / --interval）。
_WATCH_VALUE_OPTIONS = frozenset({"-n", "--interval"})

#: token 分隔符（空白）——shell 里空白分隔的是**参数**，不是命令。
_TOKEN_BREAK_CHARS = " \t\r\n\f\v"

#: 命令段分隔符（; & | ( )）——只有这些才切分「命令」段。
#: $( ) 由命令替换分支先吃掉（见 _read_token）。
_SEGMENT_BREAK_CHARS = ";|&()"

#: 递归判定深度上限（-c 载荷套 -c 载荷），防病态输入打爆栈。
_MAX_SCAN_DEPTH = 4


@dataclass(frozen=True)
class _CmdToken:
    """命令串里的一个 token。

    text: 去引号后的字面文本（命令替换保留 "$(...)" 占位形态）。
    substitutions: token 内嵌的命令替换内容（单引号内不收——单引号不展开）。
    """

    text: str
    substitutions: tuple[str, ...] = ()


def _read_balanced(text: str, i: int) -> tuple[str, int]:
    """读 $( ... ) 的内容（括号配平、引号内字面）；返回 (内容, 结束位置)。"""
    n = len(text)
    depth = 1
    buf: list[str] = []
    while i < n:
        ch = text[i]
        if ch in "'\"":
            j = text.find(ch, i + 1)
            if j < 0:
                buf.append(text[i:])
                return "".join(buf), n
            buf.append(text[i : j + 1])
            i = j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return "".join(buf), i + 1
        buf.append(ch)
        i += 1
    return "".join(buf), n


def _read_backtick(text: str, i: int) -> tuple[str, int]:
    """读反引号内容；返回 (内容, 结束位置)。"""
    j = text.find("`", i)
    if j < 0:
        return text[i:], len(text)
    return text[i:j], j + 1


def _read_double_quoted(text: str, i: int) -> tuple[str, list[str], int]:
    """读双引号内容（转义 + 命令替换）；返回 (内容, 替换内容列表, 结束位置)。"""
    n = len(text)
    buf: list[str] = []
    subs: list[str] = []
    while i < n:
        ch = text[i]
        if ch == '"':
            return "".join(buf), subs, i + 1
        if ch == "\\" and i + 1 < n:
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            content, i = _read_balanced(text, i + 2)
            buf.append("$(" + content + ")")
            subs.append(content)
            continue
        if ch == "`":
            content, i = _read_backtick(text, i + 1)
            buf.append("`" + content + "`")
            subs.append(content)
            continue
        buf.append(ch)
        i += 1
    return "".join(buf), subs, n


def _read_token(text: str, i: int) -> tuple[_CmdToken, int]:
    """从 text[i:] 读一个 token（引号 / 命令替换 / 反引号 / 转义）。"""
    n = len(text)
    buf: list[str] = []
    subs: list[str] = []
    while i < n:
        ch = text[i]
        if ch in _TOKEN_BREAK_CHARS:
            break
        if ch == "'":
            j = text.find("'", i + 1)
            if j < 0:
                buf.append(text[i + 1 :])
                i = n
                break
            # 单引号内是字面量（shell 不展开）⇒ 内容不递归判定
            buf.append(text[i + 1 : j])
            i = j + 1
            continue
        if ch == '"':
            content, inner, i = _read_double_quoted(text, i + 1)
            buf.append(content)
            subs.extend(inner)
            continue
        if ch == "$" and i + 1 < n and text[i + 1] == "(":
            content, i = _read_balanced(text, i + 2)
            buf.append("$(" + content + ")")
            subs.append(content)
            continue
        if ch == "`":
            content, i = _read_backtick(text, i + 1)
            buf.append("`" + content + "`")
            subs.append(content)
            continue
        if ch == "\\" and i + 1 < n:
            buf.append(text[i + 1])
            i += 2
            continue
        buf.append(ch)
        i += 1
    return _CmdToken(text="".join(buf), substitutions=tuple(subs)), i


def _split_command_segments(command: str) -> list[list[_CmdToken]]:
    """把命令串切成「命令段」：分隔符 = 空白 ; & | ( )（引号内不算）。"""
    segments: list[list[_CmdToken]] = []
    current: list[_CmdToken] = []
    i = 0
    n = len(command)
    while i < n:
        if command[i] in _SEGMENT_BREAK_CHARS:
            if current:
                segments.append(current)
                current = []
            i += 1
            continue
        if command[i] in _TOKEN_BREAK_CHARS:
            i += 1
            continue
        token, i = _read_token(command, i)
        current.append(token)
    if current:
        segments.append(current)
    return segments


def _command_base(text: str) -> str:
    """取 basename（兼容 / 与 \\）："/usr/bin/sudo" → "sudo"。"""
    cleaned = text.strip().replace("\\", "/").rstrip("/")
    return cleaned.rsplit("/", 1)[-1]


def _privilege_word_of(text: str) -> str | None:
    """token 是否是提权词：精确相等 + 大小写不敏感 + basename 比较。"""
    name = _command_base(text).lower()
    return name if name in PRIVILEGE_ESCALATION_WORDS else None


def _is_env_assignment(text: str) -> bool:
    """token 是不是 env 赋值（NAME=value）。"""
    name, sep, _ = text.partition("=")
    return bool(sep) and name.isidentifier()


def _is_skippable_after_wrapper(text: str) -> bool:
    """包装器之后可跳过的 token：选项（-x / --long）、env 赋值、数值。"""
    stripped = text.strip()
    if not stripped:
        return True
    if stripped.startswith("-"):
        return True
    if _is_env_assignment(stripped):
        return True
    return stripped[0].isdigit()


def _next_command_index(tokens: list[_CmdToken], start: int) -> int | None:
    """包装器解包后，下一个「命令词位」的 token 下标。"""
    for idx in range(start, len(tokens)):
        if _is_skippable_after_wrapper(tokens[idx].text):
            continue
        return idx
    return None


def _shell_c_payload(tokens: list[_CmdToken], start: int) -> str | None:
    """shell 的 -c 载荷（bash -c '...' / bash -lc '...'）；没有则 None。"""
    for idx in range(start, len(tokens)):
        text = tokens[idx].text
        if text.startswith("--"):
            continue
        if text.startswith("-") and "c" in text[1:]:
            if idx + 1 < len(tokens):
                return tokens[idx + 1].text
            return None
    return None


def _eval_payload(tokens: list[_CmdToken], start: int) -> str | None:
    """eval <载荷>：下一个 token 即载荷（引号在 _read_token 已去）。"""
    if start >= len(tokens):
        return None
    return tokens[start].text


def _find_exec_payload(tokens: list[_CmdToken], start: int) -> str | None:
    """find ... -exec <cmd> ... ：-exec/-execdir 之后的整段。

    find 的 -exec 命令以 ';'（或 '+'）结尾，而 ';' 是**命令段分隔符**
    （_SEGMENT_BREAK_CHARS）⇒ 同一段天然就是「-exec 到分号之前」⇒ 不切碎。
    '{}' 占位符不是提权词（_privilege_word_of 返回 None）⇒ 忽略即可。
    """
    for pos in range(start, len(tokens)):
        if tokens[pos].text in ("-exec", "-execdir"):
            payload = tokens[pos + 1 :]
            if not payload:
                return None
            return " ".join(t.text for t in payload)
    return None


def _ssh_remote_command(tokens: list[_CmdToken], start: int) -> str | None:
    """ssh [选项] <host> <远端命令>：主机名之后的全部 token。

    选项带值时要成对跳过（-p 22）⇒ 否则 22 会被当成主机名。
    主机名本身不是命令词 ⇒ 不参与判定。
    """
    idx = start
    total = len(tokens)
    while idx < total and tokens[idx].text.startswith("-") and tokens[idx].text != "-":
        idx += 1
        if tokens[idx - 1].text in _SSH_VALUE_OPTIONS and idx < total:
            idx += 1
    if idx >= total:
        return None
    idx += 1  # 跳过主机名：主机名不是命令词
    if idx >= total:
        return None
    return " ".join(t.text for t in tokens[idx:])


def _watch_monitored_command(tokens: list[_CmdToken], start: int) -> str | None:
    """watch [选项] <被监控命令>：跳过选项**及其值**（-n 1）后的命令。"""
    idx = start
    total = len(tokens)
    while idx < total and tokens[idx].text.startswith("-") and tokens[idx].text != "-":
        idx += 1
        if tokens[idx - 1].text in _WATCH_VALUE_OPTIONS and idx < total:
            idx += 1
    if idx >= total:
        return None
    return " ".join(t.text for t in tokens[idx:])


def _payload_after_wrapper(tokens: list[_CmdToken], idx: int) -> str | None:
    """载荷型包装器的载荷子串；没有载荷返回 None。

    idx 是**命令词位**上包装器 token 的下标 ⇒ 只有命令词位上的 eval /
    find / ssh / watch 才算包装器（`echo eval` 里的 eval 是参数 ⇒ 不算）。
    """
    base = _command_base(tokens[idx].text).lower()
    if base == "eval":
        return _eval_payload(tokens, idx + 1)
    if base == "find":
        return _find_exec_payload(tokens, idx + 1)
    if base == "ssh":
        return _ssh_remote_command(tokens, idx + 1)
    if base == "watch":
        return _watch_monitored_command(tokens, idx + 1)
    return None


def _scan_all_tokens(text: str) -> str | None:
    """扫**全部** token（命令替换内容用：替换结果是文本，会落到命令词位）。"""
    for segment in _split_command_segments(text):
        for token in segment:
            hit = _privilege_word_of(token.text)
            if hit:
                return hit
            for sub in token.substitutions:
                hit = _scan_all_tokens(sub)
                if hit:
                    return hit
    return None


def _scan_segment(tokens: list[_CmdToken], depth: int) -> str | None:
    """扫描一段的「命令词位」（含包装器解包 + -c 载荷递归）。"""
    idx = 0
    total = len(tokens)
    while idx < total:
        token = tokens[idx]
        hit = _privilege_word_of(token.text)
        if hit:
            return hit
        base = _command_base(token.text).lower()
        if base in _COMMAND_WRAPPERS:
            nxt = _next_command_index(tokens, idx + 1)
            if nxt is None:
                return None
            idx = nxt
            continue
        if base in _COMMAND_SHELLS:
            payload = _shell_c_payload(tokens, idx + 1)
            if payload is not None and depth < _MAX_SCAN_DEPTH:
                hit = _scan_privilege_word(payload, depth + 1)
                if hit:
                    return hit
        if base in _PAYLOAD_WRAPPERS:
            payload = _payload_after_wrapper(tokens, idx)
            if payload is not None and depth < _MAX_SCAN_DEPTH:
                hit = _scan_privilege_word(payload, depth + 1)
                if hit:
                    return hit
        return None
    return None


def _scan_privilege_word(command: str, depth: int = 0) -> str | None:
    """扫描命令串里的提权词位；命中返回提权词，否则 None。"""
    segments = _split_command_segments(command)
    for segment in segments:
        for token in segment:
            for sub in token.substitutions:
                hit = _scan_all_tokens(sub)
                if hit:
                    return hit
    for segment in segments:
        hit = _scan_segment(segment, depth)
        if hit:
            return hit
    return None


class PermissionEvaluator:
    """Resolve a tool call to one of ``allow | ask | deny``.

    Resolution order (mirrors opencode's behavior):
      1. R0 tools auto-allow — no rule lookup.
      2. Walk the ruleset in order; collect every rule whose
         ``permission`` matches ``tool_name`` (or ``"*"``) AND whose
         ``pattern`` matches the call's target via ``fnmatch``.
      3. The LAST matching rule wins (allows narrow exceptions
         after broad defaults, e.g. deny *.env after allow *).
      4. If no rule matched, fall back to ``ASK`` (safe default).
    """

    def __init__(
        self,
        ruleset: list[PermissionRule] | None = None,
        *,
        hard_deny: tuple[HardDenyRule, ...] | list[HardDenyRule] | None = None,
        interactive: bool = True,
        on_decision: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        # Copy on construction so the caller can mutate their list
        # without disturbing the evaluator's state. None -> defaults.
        if ruleset is None:
            self._rules: list[PermissionRule] = list(DEFAULT_RULES)
        else:
            self._rules = list(ruleset)
        # hard_deny 独立于 ruleset（P1 修复）：用户 YAML / 永久允许都改不了它。
        self._hard_deny: tuple[HardDenyRule, ...] = (
            tuple(hard_deny) if hard_deny is not None
            else tuple(DEFAULT_HARD_DENY)
        )
        # 非交互模式（CI / -p 脚本）：一切 ASK → DENY（对齐 Gemini
        # "ask_user 在非交互模式按 deny 处理"）。
        self.interactive = interactive
        # 审计（流水线第 6 步）：每次决策发一条 dict。
        self.on_decision = on_decision

    @property
    def rules(self) -> list[PermissionRule]:
        """Read-only view of the active ruleset (for UI display)."""
        return list(self._rules)

    def add_rule(self, rule: PermissionRule) -> None:
        """Append a rule at evaluation-priority-last (overrides
        earlier entries)."""
        self._rules.append(rule)

    def reload(self, ruleset: list[PermissionRule]) -> None:
        """Replace the entire ruleset (used after the user edits
        ``permissions.yaml``)."""
        self._rules = list(ruleset)

    def evaluate(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        path_params: tuple[str, ...] | None = None,
        owner: str | None = None,
    ) -> PermissionDecision:
        """Resolve the verdict for ``tool_name(**args)``.

        ``args`` may be empty when the caller only knows the tool
        name (e.g. UI preflight before a user submits).

        **多文件 patch（G3 / Q2 拍板）**：``edit`` 带 ``patch`` 时按**逐文件**判定，
        调用级闸门取聚合结论——hard deny 或全部 deny → DENY；部分 deny 或任何
        ask → ASK（一次审批请求带全部文件）；全部 allow → ALLOW。逐文件裁决放
        在 ``decision.per_file``（审阅闸与工具落盘过滤都用它）。
        """
        # registry 真实工具名 -> 枚举规范名（2026-11-11，缺陷 2）：
        # Permission.WEB_FETCH.value 是 "web_fetch"，registry 里的真实名字
        # 是 "webfetch"——不归一则云 metadata 的 hard_deny 对真实名不生效。
        # 枚举里只有这一个拼法分歧（WEB_SEARCH = "websearch" 恰好一致）。
        tool_name = _TOOL_ALIASES.get(tool_name, tool_name)
        args = args or {}
        paths = self._extract_patch_paths(tool_name, args)
        if paths:
            decision = self._evaluate_many(tool_name, paths, owner=owner)
        else:
            targets = self._extract_targets(tool_name, args, path_params)
            if len(targets) == 1:
                decision = self._decide(tool_name, targets[0], owner=owner)
            else:
                decision = self._evaluate_many(tool_name, targets, owner=owner)
        self._audit(decision, tool_name, decision.target)
        return decision

    def evaluate_paths(
        self,
        tool_name: str,
        paths: Iterable[str],
        *,
        audit: bool = True,
        owner: str | None = None,
    ) -> dict[str, PermissionDecision]:
        """**逐文件**权限判定入口（Q2 拍板：不能只给一个多路径 target）。

        同一工具名 + 单文件 target，各自走完整流水线；返回 ``{path: decision}``
        （保持入参顺序）。审阅闸用它生成「一次请求带全部文件、逐文件批准/
        拒绝」的裁决面；``edit`` 工具用它把规则 deny 的文件挡在落盘集之外。
        """
        name = _TOOL_ALIASES.get(tool_name, tool_name)
        out: dict[str, PermissionDecision] = {}
        for path in paths:
            decision = self._decide(name, path, owner=owner)
            if audit:
                self._audit(decision, name, path)
            out[path] = decision
        return out

    def _evaluate_many(
        self, tool_name: str, paths: list[str], *, owner: str | None = None,
    ) -> PermissionDecision:
        """多文件聚合：hard deny / 全 deny → DENY；部分 deny 或 ask → ASK。

        hard deny 是**不可覆盖**层（凭据、自我授权）⇒ 整批拒绝、不弹审批；
        规则 deny 允许「该文件不落盘、其余照做」（工具按 ``per_file`` 过滤）。
        """
        per_file = {path: self._decide(tool_name, path, owner=owner) for path in paths}
        hard = next(
            (
                d
                for d in per_file.values()
                if d.action == PermissionAction.DENY
                and bool(getattr(d, "hard", False))
            ),
            None,
        )
        if hard is not None:
            decision = PermissionDecision(
                action=PermissionAction.DENY, rule=hard.rule, target=hard.target
            )
            decision.hard = True  # type: ignore[attr-defined]
            decision.reason = getattr(hard, "reason", "")  # type: ignore[attr-defined]
            decision.per_file = per_file
            return decision
        actions = {decision.action for decision in per_file.values()}
        if actions == {PermissionAction.DENY}:
            first = next(iter(per_file.values()))
            decision = PermissionDecision(
                action=PermissionAction.DENY, rule=first.rule, target=first.target
            )
            decision.per_file = per_file
            return decision
        if PermissionAction.DENY in actions or PermissionAction.ASK in actions:
            decision = PermissionDecision(
                action=PermissionAction.ASK, rule=None, target=", ".join(paths)
            )
            decision.per_file = per_file
            return decision
        decision = PermissionDecision(
            action=PermissionAction.ALLOW, rule=None, target=", ".join(paths)
        )
        decision.per_file = per_file
        return decision

    def _decide(
        self, tool_name: str, target: str, *, owner: str | None = None,
    ) -> PermissionDecision:
        """单 target 的完整流水线（第 1'–5 步；**不含审计**）。"""

        # 1'. 提权词位扫描（阶段二加严，plan §8.4）：**在 hard_deny 之前**。
        #      hard_deny 的提权规则是首词前缀式 ⇒ 提权词不在首词位 /
        #      大小写不同 / 路径形态时漏（L2 下 shell = ALLOW ⇒ 直接执行）。
        #      这一层独立于规则表：任何 hard_deny 配置都关不掉它（fail-closed）。
        if tool_name in _COMMAND_SURFACE_TOOLS:
            word = _scan_privilege_word(target)
            if word is not None:
                decision = PermissionDecision(
                    action=PermissionAction.DENY,
                    rule=None,
                    target=target,
                )
                decision.hard = True  # type: ignore[attr-defined]
                decision.reason = PRIVILEGE_ESCALATION_REASON  # type: ignore[attr-defined]
                return decision

        # 1. hard_deny（P1 修复）：独立层，先于一切规则，不可覆盖。
        #    对 target 与规范化 target 双匹配（P2）。
        hit = self._match_hard_deny(tool_name, target)
        if hit is not None:
            decision = PermissionDecision(
                action=PermissionAction.DENY,
                rule=None,
                target=target,
            )
            decision.hard = True          # type: ignore[attr-defined]
            decision.reason = hit.reason  # type: ignore[attr-defined]
            return decision

        # 2. 规则匹配（last-match-wins，用户规则 / 模式预设）。
        #    **必须在 R0 之前**（批次 6 修）：旧实现 R0 快路径在规则前
        #    返回 ALLOW，用户对 read 的 deny/allow 规则是死代码。
        matched = self._matching_rules(tool_name, target, owner=owner)
        if matched:
            last = matched[-1]
            decision = PermissionDecision(
                action=last.action,
                rule=last,
                target=target,
            )
        elif _is_auto_allowed(tool_name):
            # 3. R0 快路径：无规则命中时只读工具自动放行
            decision = PermissionDecision(
                action=PermissionAction.ALLOW,
                rule=None,
                target=target,
            )
        else:
            # 4. 兜底 ASK
            decision = PermissionDecision(
                action=PermissionAction.ASK,
                rule=None,
                target=target,
            )

        # 5. 非交互降级：**一切** ASK → DENY（CI / -p 脚本语义，
        #    对齐 Gemini "ask_user 在非交互模式按 deny 处理"）。
        #    allow / deny 不受影响。
        if decision.action == PermissionAction.ASK and not self.interactive:
            decision = PermissionDecision(
                action=PermissionAction.DENY,
                rule=decision.rule,
                target=target,
            )

        return decision

    # ── hard deny / 审计 ───────────────────────────────────────

    def _match_hard_deny(
        self, tool_name: str, target: str
    ) -> HardDenyRule | None:
        """hard_deny 多形态匹配：raw / normpath / Windows 归一化，任一命中即拒。"""
        candidates = _hard_deny_candidates(target)
        for hd in self._hard_deny:
            if hd.permission != tool_name and hd.permission != "*":
                continue
            pattern = hd.pattern.casefold()
            for cand in candidates:
                if _glob_match(pattern, cand.casefold()):
                    return hd
        return None

    def _audit(
        self,
        decision: PermissionDecision,
        tool_name: str,
        target: str,
    ) -> None:
        if self.on_decision is None:
            return
        try:
            self.on_decision({
                "tool": tool_name,
                "target": target,
                "action": decision.action.value,
                "rule": (
                    f"{decision.rule.permission}:{decision.rule.pattern}"
                    if decision.rule is not None else None
                ),
                "hard": bool(getattr(decision, "hard", False)),
                "reason": getattr(decision, "reason", "") or "",
            })
        except Exception:  # noqa: BLE001 —— 决策审计回调失败只 warning：审计失败不影响判定结果
            logger.warning("permission audit callback failed", exc_info=True)

    # ── Helpers ────────────────────────────────────────────────

    def _matching_rules(
        self,
        tool_name: str,
        target: str,
        *,
        owner: str | None = None,
    ) -> list[PermissionRule]:
        """规则匹配（P2 双匹配语义）。

        - **deny**：raw 或 normpath 任一命中即算命中（变体不放过）
        - **allow/ask**：需两形态都命中（防"规范化后越界"的误放行）
        """
        raw_cand = target
        norm_cand = _norm_target(target)
        out: list[PermissionRule] = []
        win_cand = _windows_norm_target(target)
        owner_norm = owner or ""
        for rule in self._rules:
            # P1-20：带属主的规则只对该用户会话生效；空属主是全局规则（所有人）。
            rule_owner = getattr(rule, "owner", "") or ""
            if rule_owner and rule_owner != owner_norm:
                continue
            if rule.permission != tool_name and rule.permission != "*":
                continue
            raw_hit = _glob_match(rule.pattern, raw_cand)
            if rule.action == PermissionAction.DENY:
                if (
                    raw_hit
                    or _glob_match(rule.pattern, norm_cand)
                    or _glob_match(rule.pattern, win_cand)
                ):
                    out.append(rule)
                continue
            if raw_hit and _glob_match(rule.pattern, norm_cand):
                out.append(rule)
        return out

    @staticmethod
    def _extract_patch_paths(tool_name: str, args: dict[str, Any]) -> list[str]:
        """``edit`` 带 ``patch`` 时抽出**全部**目标路径（Q2：逐文件判定）。

        patch 是 freeform 文本，单个 ``args["path"]`` 取不到多文件；不抽出来
        就等于「按路径的 deny / hard_deny 规则对 patch 整片失效」（R2 / R-018）。
        用宽松扫描（不校验语法）：语法错的 patch 也先按它声明的路径判权限，
        真正落盘前工具会再报语法错（零写入）。
        """
        if tool_name != Permission.EDIT.value:
            return []
        patch = args.get("patch")
        if not isinstance(patch, str) or not patch.strip():
            return []
        paths: list[str] = []
        for _kind, path in iter_patch_paths(patch):
            if path and path not in paths:
                paths.append(path)
        return paths

    @staticmethod
    def _extract_targets(
        tool_name: str,
        args: dict[str, Any],
        path_params: tuple[str, ...] | None = None,
    ) -> list[str]:
        """按工具声明的路径参数提取权限目标（1-3 泛化）。

        - 执行面（shell / run_bg_command）：整条命令串 + 声明的路径参数
          （cwd / log）。命令串必须整体作为目标，旧实现取首词会让
          ``**/.ssh/**`` 对 ``cat ~/.ssh/id_rsa`` 失效。
        - web_fetch：URL（云 metadata hard deny 需要看到 URL）。
        - 其它工具：按 ``path_params``（缺省用通用路径参数名）逐个取
          非空值；没有路径值时回退工具名（保持 ``pattern="*"`` 规则可用）。

        返回多个目标时由 evaluate 走聚合判定；单目标保持原 target。
        """
        declared = (
            tuple(path_params)
            if path_params is not None
            else _DEFAULT_PATH_PARAM_NAMES
        )
        targets: list[str] = []

        def _add(value: Any) -> None:
            if isinstance(value, str):
                val = value.strip()
                if val and val not in targets:
                    targets.append(val)

        if tool_name in (
            Permission.RUN_COMMAND.value,
            Permission.RUN_BG_COMMAND.value,
        ):
            _add(args.get("command"))
            for key in declared:
                _add(args.get(key))
            return targets or [tool_name]
        if tool_name == Permission.WEB_FETCH.value:
            _add(args.get("url"))
            if not targets:
                _add(args.get("u"))
            return targets or [tool_name]
        for key in declared:
            _add(args.get(key))
        return targets or [tool_name]


def _norm_target(target: str) -> str:
    """P2：target 的规范化形态（用于 deny 规则的变体匹配）。

    只做**文本层**规范化：反斜杠归一、``./`` 前缀去除、
    ``a/../b`` 折叠（``os.path.normpath`` 的跨平台语义）。
    **不做 symlink 解析**——evaluator 没有 workspace 根，无法 realpath；
    文件边界由 ``PathWhitelist``（sandbox/legacy.py，已有
    ``.resolve() + relative_to`` 双保险）把守，见批次 6 设计 §0。
    """
    if not target:
        return target
    try:
        normalized = os.path.normpath(target).replace("\\", "/")
    except (ValueError, TypeError):  # pragma: no cover — 防御
        return target
    return normalized or target


def _windows_norm_target(target: str) -> str:
    """Windows 路径等价变体（大小写折叠 + 每段去尾随点/空格）。

    Win32 文件名大小写不敏感且忽略末尾的点与空格：.ENV / .env. / .env␠
    都指向 .env。hard_deny 与 deny 规则用本变体做追加匹配，避免这些形态
    绕过凭据/自我配置规则。
    """
    if not target:
        return target
    base = _norm_target(target)
    parts: list[str] = []
    for segment in base.split("/"):
        if segment and segment not in (".", ".."):
            segment = segment.rstrip(" .") or segment
        parts.append(segment)
    return "/".join(parts).casefold()


def _hard_deny_candidates(target: str) -> set[str]:
    return {target, _norm_target(target), _windows_norm_target(target)}


def credential_path_denied(path: str) -> bool:
    """凭据路径判定（复用 DEFAULT_HARD_DENY 的 credential paths 规则源）。

    读类工具与路径白名单用它拒绝凭据文件名（含 Windows 大小写/尾点/
    尾空格变体），不另抄一份凭据名清单，避免与 hard_deny 漂移。
    目录形态（.ssh/.aws/.kube）用追加子路径探针匹配其 ``/**`` 规则。
    """
    if not path:
        return False
    candidates = _hard_deny_candidates(path)
    probes = {cand.rstrip("/") + "/__credential_probe__" for cand in candidates}
    patterns = [
        hd.pattern.casefold()
        for hd in DEFAULT_HARD_DENY
        if hd.permission == "*" and hd.reason == "credential paths"
    ]
    for pattern in patterns:
        for cand in candidates | probes:
            if _glob_match(pattern, cand.casefold()):
                return True
    return False


def _glob_match(pattern: str, target: str) -> bool:
    """``fnmatch`` with one extension: ``**`` matches any path
    segment including slashes. ``fnmatch`` already treats ``*`` as
    any-non-slash run, so we only need to translate ``**`` into
    ``*`` after collapsing separators.

    **裸相对形态必须同被匹配**（2026-11-11，缺陷 1）：``**/.env`` 替换后
    成为 ``*/.env``，仍要求一个 ``/``——于是 ``read .env``（模型最自然的
    写法）恰好是唯一被放过的形态，实测读出密钥。这里在主匹配失败时回退
    匹配「去掉 ``*/`` 前缀」的形态。只影响 hard_deny 与规则的 ``**/``
    模式（MODE_PRESETS 全是 ``"*"``），方向是拒得更宽 = fail-closed。
    """
    if not pattern:
        return True
    # ``**`` -> ``*`` (already non-segment in fnmatch); ``**/x`` -> ``x``.
    # For the modest rules our users actually write we don't need
    # full globstar; keep it simple.
    p = pattern.replace("**", "*")
    t = target or ""
    if fnmatch.fnmatchcase(t, p):
        return True
    if p.startswith("*/") and fnmatch.fnmatchcase(t, p[2:]):
        return True
    return False
