"""legacy 引擎依赖审计（统一引擎 U6 准备 · R-015 条件 ④）。

**为什么需要**：删 legacy 引擎之前，必须先有**独立于 legacy 本身**的
观测手段——否则删完就没有办法回答「还有谁在依赖它」（批 E 的教训：
「删掉 X」和「删掉能发现 X 的机制」是两件事）。

**三条设计约束**：

1. **只读、零副作用**：不 import 被审计对象、不读环境变量、不写文件。
   纯静态分析（AST + 文本扫描）。
2. **能独立发现依赖**：用 AST 判定「真调用」，而不是 grep 文本——
   注释与文档提及会造成假阳性（实测 21 处提及里只有 1 处是真调用）。
3. **退出码语义**（与批 E-1 的 ``audit-legacy`` 一致）：
   0=干净 / 1=有残留 / 2=审计自身失败。

**审计范围**（**阶段 2 批 3 起：角色翻转**）：

legacy 循环体已于阶段 2 批 3 退役（``_run_loop_core`` 删除）。本审计器随之从
「**阻塞删除 legacy** 的证据」翻转为「**防止 legacy 复活**的看门狗」：
判据从「legacy 符号是否存在」改成「**legacy 是否可达**」。

| 类别 | 判定 | 是否阻塞 |
|---|---|---|
| legacy 引擎真调用（AST）| ``_run_loop_core(...)`` 的 Call 节点 | **是**（复活）|
| legacy 引擎定义 | ``def _run_loop_core`` | **是**（复活）|
| 引擎选择开关读取 | ``AGENTNODES_ENGINE`` / ``AGENTNODES_SKELETON`` 的读取 | **否**——回退链**保留**，但 legacy 值只会被显式拒绝（``core._LEGACY_RETIRED_MSG``），没有可回退的目标 |
| 测试显式依赖 legacy | ``engine="legacy"`` / ``engine='legacy'`` | **否**——现在只用于**断言它被拒绝** |
| 注释 / 文档提及 | 文本命中但非代码 | 否（仅计数）|
"""
from __future__ import annotations

import ast
import io
import os
import re
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import agentnodes as _sr

__all__ = [
    "LEGACY_ENGINE_SYMBOL",
    "LegacyAuditResult",
    "audit_legacy_engine",
    "audit_legacy_engine_text",
]

#: legacy 引擎的核心符号（被审计对象）。
LEGACY_ENGINE_SYMBOL = "_run_loop_core"

#: 引擎选择开关（读取层；U6 时按批 E 先例退役）。
ENGINE_SWITCH_ENV = ("AGENTNODES_ENGINE", "AGENTNODES_SKELETON")

#: 扫描根目录（相对仓库根）。
_SCAN_ROOTS = ("src", "tests")

_SKIP_DIRS = {"__pycache__", "attic", ".git", "node_modules", ".halt",
              "graphify-out"}

#: **触发词**——源文件里出现其一，审计器才需要做 AST + 词法分析。
#:
#: 审计器只产出四类发现，而每一类都以**字面量**出现在源码里：
#:
#: 1. ``_run_loop_core``——legacy 符号（定义 / 真调用 / 文档提及）；
#: 2. ``engine=``——关键字参数（``engine="legacy"`` / ``engine=engine``）；
#: 3. ``AGENTNODES_ENGINE`` / ``AGENTNODES_SKELETON``——开关名（读点 / 提及）。
#:
#: ⇒ **不含任一触发词的文件必然零发现**，可以整文件跳过 AST 解析与
#: 两遍 tokenize（阶段 3 批 2 的性能修复）。
#:
#: **为什么这个过滤是安全的**：触发词取的是各检测层的**最宽松**形式——
#: ``engine\s*=`` **不带** ``\b``（与文本层正则 ``engine\s*=\s*['"]legacy['"]``
#: 同形，宁可多扫也不漏扫）；AST 层的判据（``kw.arg == "engine"``、
#: ``node.name == LEGACY_ENGINE_SYMBOL``、``node.attr in ENGINE_SWITCH_ENV``）
#: 在源码里同样只能是这些字面量。⇒ 过滤是原逻辑的**超集**。
#:
#: 实测：全仓 1087 个待审计文件 → 审计耗时 **2.90s → 0.39s**（7.4×）；
#: 改动前后全仓发现数与内容**逐条相同**（49 条）。
_TRIGGER_RE = re.compile(
    r"_run_loop_core|AGENTNODES_ENGINE|AGENTNODES_SKELETON|engine\s*=",
)


@dataclass
class _Finding:
    """一条发现。

    ``kind``:
    - ``call``        —— 真调用（AST 确认）
    - ``definition``  —— 函数定义
    - ``env_read``    —— 开关读取
    - ``test_legacy`` —— 测试显式走 legacy
    - ``mention``     —— 注释/文档提及（不阻塞）
    """

    kind: str
    path: str
    line: int
    text: str
    blocking: bool = True


@dataclass
class LegacyAuditResult:
    """审计结果（机器可读形态）。"""

    findings: list[_Finding] = field(default_factory=list)
    scanned_files: int = 0
    scanned_lines: int = 0
    error: str | None = None

    def by_kind(self, kind: str) -> list[_Finding]:
        return [f for f in self.findings if f.kind == kind]

    @property
    def blocking(self) -> list[_Finding]:
        """阻塞删除 legacy 的发现。"""
        return [f for f in self.findings if f.blocking]

    @property
    def mentions(self) -> list[_Finding]:
        """仅注释/文档提及（不阻塞）。"""
        return [f for f in self.findings if not f.blocking]

    def to_dict(self) -> dict[str, Any]:
        return {
            "scanned_files": self.scanned_files,
            "scanned_lines": self.scanned_lines,
            "blocking_count": len(self.blocking),
            "mention_count": len(self.mentions),
            "findings": [
                {
                    "kind": f.kind,
                    "path": f.path,
                    "line": f.line,
                    "text": f.text,
                    "blocking": f.blocking,
                }
                for f in self.findings
            ],
            "error": self.error,
        }


def _repo_root() -> Path:
    """Return the repository root relative to the installed agentnodes package."""
    return Path(_sr.__file__).resolve().parents[2]


def _is_loop_entry_call(node: ast.Call) -> bool:
    """判断这个 Call 是不是 loop 引擎的入口调用（``arun`` / ``run``）。

    用于收窄 ``engine=`` 关键字参数的审计范围——别的领域也有叫
    ``engine`` 的参数（fence 的 ``SupersedingEngine``、graph 的引擎等），
    与 loop 引擎无关（实测假阳性：``test_r1_fence_wiring.py``）。
    """
    fn = node.func
    name = getattr(fn, "attr", None) or getattr(fn, "id", None)
    return name in ("arun", "run")


def _code_line_numbers(source: str) -> set[int]:
    """返回「含真实代码 token」的行号集合。

    用 tokenize 精确区分：注释（COMMENT）与字符串字面量（STRING）不计入。
    这样 subprocess 模板里的 docstring 不会被误判成依赖，而模板里的
    **代码行**（模板字符串内部的 Python 代码）仍会被计入——那正是
    我们要抓的（``test_loop_engine_equivalence.py`` 的模板里就有
    ``engine="legacy"``）。

    tokenize 失败（语法错误）时退化为「全部行都算代码」——宁可多算
    mention（不阻塞），不可漏算。
    """
    out: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING):
                continue
            if tok.type in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                            tokenize.DEDENT, tokenize.ENDMARKER):
                continue
            out.add(tok.start[0])
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return set(range(1, source.count("\n") + 2))
    return out


def _template_assign_lines(toks: list[tokenize.TokenInfo]) -> set[int]:
    """找出「赋值语句右侧的多行字符串」的行号（`NAME = <多行字符串>`）。

    三态扫描：0=还没看到 `=` / 1=刚看到 `=` / 2=刚看到 `=` + 目标名。
    只有状态 2 的多行字符串才算「模板」——docstring 是**裸表达式**，
    不是赋值右侧。
    """
    assign_lines: set[int] = set()
    state = 0   # 0=无 1=刚见 "=" 2=刚见 "=" + 目标名
    for tok in toks:
        if state == 0:
            if tok.type == tokenize.OP and tok.string == "=":
                state = 1
            continue
        if state == 1:
            if tok.type == tokenize.NAME:
                state = 2
            elif tok.type == tokenize.STRING and "\n" in tok.string:
                assign_lines.add(tok.start[0])
                state = 0
            else:
                state = 0
            continue
        # state == 2：等右侧的值
        if tok.type == tokenize.STRING and "\n" in tok.string:
            assign_lines.add(tok.start[0])
        state = 0
    return assign_lines


def _strip_string_delimiters(body: str) -> str:
    """去掉字符串字面量的前缀（r/b/u）与三引号定界，只留内容。

    **先去前缀，再去三引号定界**（顺序反了会漏：`r'''...'''` 先按三引号
    匹配会失败，因为开头是 `r'''`）。
    """
    if body[:1] in ("r", "R", "b", "B", "u", "U"):
        body = body[1:]
    for q in ('"""', "'''"):
        if body.startswith(q):
            body = body[len(q):]
            if body.endswith(q):
                body = body[:-len(q)]
            break
    return body


def _template_code_lines(body: str) -> set[int]:
    """模板字符串**内部**的真实代码行号（相对模板首行，1 起）。

    tokenize 失败（模板内容不是合法 Python）时退化为「零行」——模板里
    本来就没有可审计的代码。
    """
    try:
        inner = list(tokenize.generate_tokens(io.StringIO(body).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return set()
    out: set[int] = set()
    for it in inner:
        if it.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        if it.type in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                       tokenize.DEDENT, tokenize.ENDMARKER):
            continue
        out.add(it.start[0])
    return out


def _code_lines_in_templates(source: str) -> set[int]:
    """**赋值给变量的多行字符串**（subprocess 模板）内部的代码行号。

    tokenize 把整个模板字符串当一个 STRING token——内部的 Python 代码
    全被排除，于是模板里的 `engine="legacy"` 抓不到。这里把每个
    **赋值右侧**的多行字符串 token 的内容**再 tokenize 一遍**，得到模板内
    真实的代码行号（映射回原文件的行号）。

    **只处理赋值右侧的字符串**：模块/类/函数的 docstring 是**裸表达式**
    位置的字符串，不是模板——否则 docstring 里提到 `engine="legacy"`
    会被误判成依赖（实测 test_legacy_engine_net.py 的模块 docstring
    就有一处）。
    """
    out: set[int] = set()
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return out

    # 找出「赋值语句右侧的多行字符串」：`NAME = <多行字符串>`
    assign_lines = _template_assign_lines(toks)

    for tok in toks:
        if tok.type != tokenize.STRING or "\n" not in tok.string:
            continue
        if tok.start[0] not in assign_lines:
            continue  # docstring / 裸字符串 —— 不当模板
        start_line = tok.start[0]
        body = _strip_string_delimiters(tok.string)
        # **行号偏移**：模板字符串的首行（`_INNER = r'''` 那一行）与
        # 模板内容的第 1 行**同一行**——所以模板内第 N 行对应原文件
        # `start_line + N - 1`。
        offset = start_line - 1
        for inner_line in _template_code_lines(body):
            out.add(offset + inner_line)
    return out


def _iter_source_files(root: Path):
    """遍历待审计的 .py 文件。

    **跳过审计器自身**（``legacy_audit.py``）——否则它的常量与文档
    会成为自指的噪音（实测：审计器自身的 ``LEGACY_ENGINE_SYMBOL``
    与表格里的 ``engine="legacy"`` 都会被命中）。
    """
    self_name = "legacy_audit.py"
    for sub in _SCAN_ROOTS:
        base = root / sub
        if not base.is_dir():
            continue
        for dp, dn, fn in os.walk(base):
            dn[:] = [d for d in dn if d not in _SKIP_DIRS]
            for f in sorted(fn):
                if f.endswith(".py") and f != self_name:
                    yield Path(dp) / f


def _is_comment_or_docstring_line(text: str) -> bool:
    """粗判：整行是注释或落在字符串里。

    docstring 内的行以 ``"`` 结尾或多行字符串续行——用「行内出现
    三引号或行首是引号」粗判。够用：宁可多算 mention（不阻塞），
    不可漏算（会误判为可删除）。
    """
    s = text.strip()
    if s.startswith("#"):
        return True
    # docstring / 多行字符串的续行：以引号开头或结尾
    if s.startswith(('"""', "'''", '"', "'")):
        return True
    if s.endswith(('"""', "'''", '"', "'")):
        return True
    return False


def _parse_source_tree(source: str) -> ast.AST | None:
    """解析源码为 AST；语法错误时返回 None（该文件只走文本层）。"""
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


def _scan_call_node(
    node: ast.Call,
    rel: str,
    lines: list[str],
    in_test: bool,
    result: LegacyAuditResult,
) -> None:
    """一个 Call 节点：legacy 真调用 + `engine=` 关键字参数。"""
    fn = node.func
    name = getattr(fn, "attr", None)
    if name == LEGACY_ENGINE_SYMBOL:
        result.findings.append(_Finding(
            kind="call", path=rel, line=node.lineno,
            text=_snippet(lines, node.lineno),
        ))
    # engine="legacy" —— 关键字参数（AST 判定，避开注释/docstring）
    for kw in node.keywords:
        if kw.arg != "engine":
            continue
        # **只关心 loop 引擎入口**（arun / run）——
        # 别的领域也有 `engine=` 参数（fence 的 SupersedingEngine
        # 等），它们与 loop 引擎无关（实测 test_r1_fence_wiring
        # 的假阳性）。
        if not _is_loop_entry_call(node):
            continue
        _scan_engine_kwarg(kw.value, rel, lines, in_test, result)


def _scan_engine_kwarg(
    value: ast.expr,
    rel: str,
    lines: list[str],
    in_test: bool,
    result: LegacyAuditResult,
) -> None:
    """`engine=` 的取值判定：字面量 `"legacy"` 或**静态不可判定**。"""
    if isinstance(value, ast.Constant) and value.value == "legacy":
        result.findings.append(_Finding(
            kind="test_legacy" if in_test else "call",
            path=rel, line=value.lineno,
            text=_snippet(lines, value.lineno),
            # 测试里的 engine="legacy" 现在只用于**断言它被拒绝**
            # （阶段 2 批 3 起 legacy 值显式报错）⇒ 不阻塞；
            # 非测试代码里的同名字面量仍算「活的 legacy 路径」→ 阻塞。
            blocking=not in_test,
        ))
    elif isinstance(value, (ast.Name, ast.Call)):
        # engine=<变量> —— **静态不可判定**（值来自
        # 参数/字典/命令行）。这类必须人工确认，
        # 列为需确认项（不阻塞，但必须看见）。
        result.findings.append(_Finding(
            kind="engine_var", path=rel, line=value.lineno,
            text=_snippet(lines, value.lineno),
            blocking=False,
        ))


def _scan_ast_findings(
    tree: ast.AST,
    rel: str,
    lines: list[str],
    in_test: bool,
    result: LegacyAuditResult,
) -> None:
    """AST 层：真调用 / 定义 / 开关读取。"""
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            _scan_call_node(node, rel, lines, in_test, result)
        elif (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == LEGACY_ENGINE_SYMBOL
        ):
            result.findings.append(_Finding(
                kind="definition", path=rel, line=node.lineno,
                text=_snippet(lines, node.lineno),
            ))
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in ENGINE_SWITCH_ENV
        ):
            result.findings.append(_Finding(
                kind="env_read", path=rel, line=node.lineno,
                text=_snippet(lines, node.lineno),
                # **不阻塞**（阶段 2 批 3 起）：回退链的开关读取点**保留**
                # ——但 legacy 值只会被显式拒绝（`core._LEGACY_RETIRED_MSG`），
                # 没有任何可回退的目标 ⇒ 不是「活的 legacy 路径」。
                # 阻塞判据交给 definition/call 两类（legacy 复活检测）。
                blocking=False,
            ))


def _has_finding(
    result: LegacyAuditResult,
    kinds: tuple[str, ...],
    rel: str,
    line: int,
) -> bool:
    """该行是否已经有指定类别的发现（AST 层已抓到的不重复记）。"""
    return any(
        f.kind in kinds and f.path == rel and f.line == line
        for f in result.findings
    )


def _record_engine_kwarg_text(
    kind: str,
    rel: str,
    line_no: int,
    lines: list[str],
    seen: set[tuple[str, int]],
    result: LegacyAuditResult,
) -> None:
    """文本层的 `engine=` 发现（同一行只记一次）。"""
    if (rel, line_no) in seen:
        return
    seen.add((rel, line_no))
    result.findings.append(_Finding(
        kind=kind, path=rel, line=line_no, text=_snippet(lines, line_no),
        # 测试里的 engine="legacy" 只用于断言它被拒绝 → 不阻塞。
        blocking=False,
    ))


def _record_text_mentions(
    rel: str,
    line_no: int,
    line: str,
    lines: list[str],
    in_code: bool,
    result: LegacyAuditResult,
) -> None:
    """文本层：开关名的字符串出现 + legacy 符号的注释/文档提及。"""
    # 开关名的字符串出现（settings 声明表 / 文档）
    for env in ENGINE_SWITCH_ENV:
        if env in line:
            # AST 已抓到的读取点不重复记
            if _has_finding(result, ("env_read",), rel, line_no):
                continue
            is_comment = not in_code
            result.findings.append(_Finding(
                kind="mention" if is_comment else "env_read",
                path=rel, line=line_no, text=_snippet(lines, line_no),
                # 回退链保留 ⇒ env_read 不再阻塞（见上）。
                blocking=False,
            ))
            break
    # legacy 引擎符号的注释/文档提及
    if LEGACY_ENGINE_SYMBOL in line and not in_code:
        if not _has_finding(result, ("call", "definition"), rel, line_no):
            result.findings.append(_Finding(
                kind="mention", path=rel, line=line_no,
                text=_snippet(lines, line_no), blocking=False,
            ))


def _scan_text_findings(
    lines: list[str],
    rel: str,
    in_test: bool,
    code_lines: set[int],
    result: LegacyAuditResult,
) -> None:
    """文本层：引擎字面量 + 开关字符串 + 注释提及。"""
    seen_test_legacy: set[tuple[str, int]] = {
        (f.path, f.line) for f in result.findings if f.kind == "test_legacy"
    }
    seen_engine_var: set[tuple[str, int]] = {
        (f.path, f.line) for f in result.findings if f.kind == "engine_var"
    }
    for i, line in enumerate(lines, 1):
        in_code = i in code_lines
        # engine="legacy" / engine='legacy'（真实代码行）
        if in_test and in_code and re.search(
            r"""engine\s*=\s*['"]legacy['"]""", line
        ):
            _record_engine_kwarg_text(
                "test_legacy", rel, i, lines, seen_test_legacy, result)
            continue
        # engine=<变量>（真实代码行，静态不可判定）
        if in_test and in_code and re.search(
            r"""\bengine\s*=\s*engine\b""", line
        ):
            _record_engine_kwarg_text(
                "engine_var", rel, i, lines, seen_engine_var, result)
            continue
        _record_text_mentions(rel, i, line, lines, in_code, result)


def _scan_file(path: Path, root: Path, result: LegacyAuditResult) -> None:
    rel = path.relative_to(root).as_posix()
    try:
        source = io.open(path, encoding="utf-8", errors="replace").read()
    except OSError:
        return
    lines = source.splitlines()
    result.scanned_files += 1
    result.scanned_lines += len(lines)

    # ── 预筛：不含触发词的文件**必然零发现** → 跳过 AST + 词法分析 ──
    # （详见 _TRIGGER_RE 的说明；计数照常累加，审计覆盖面不变。）
    if not _TRIGGER_RE.search(source):
        return

    in_test = rel.startswith("tests/")

    # ── AST 层：真调用 / 定义 ──
    tree = _parse_source_tree(source)
    if tree is not None:
        _scan_ast_findings(tree, rel, lines, in_test, result)

    # ── 文本层：引擎字面量 + 开关字符串 + 注释提及 ──
    #
    # **为什么还需要文本层**：subprocess 模板（`_INNER = r'''...'''`）
    # 里的代码是**字符串**，AST 看不到——但那里也可能有真实的
    # `engine="legacy"` 调用（实测 test_loop_engine_equivalence.py:91
    # 就在模板里）。
    #
    # **模板内代码怎么算「代码行」**：模板字符串整体是一个 STRING token，
    # tokenize 会把它的所有行都排除。所以对「多行字符串 token」做二次
    # 扫描——把它内部的文本再 tokenize 一遍，得到**模板内真实的代码行**。
    code_lines = _code_line_numbers(source)
    code_lines |= _code_lines_in_templates(source)
    _scan_text_findings(lines, rel, in_test, code_lines, result)


def _snippet(lines: list[str], lineno: int, width: int = 90) -> str:
    if 1 <= lineno <= len(lines):
        return lines[lineno - 1].strip()[:width]
    return ""


def audit_legacy_engine(root: Path | None = None) -> LegacyAuditResult:
    """审计 legacy 引擎依赖（只读）。

    :param root: 仓库根；默认按本文件位置推导。
    :returns: :class:`LegacyAuditResult`（含 findings / 计数）
    """
    result = LegacyAuditResult()
    try:
        base = Path(root) if root else _repo_root()
        # **容忍部分结构**：只要 src/ 或 tests/ 有一个即可审计。
        # （严格要 src/ 会让「只注入 tests/ 的最小仓库」无法审计——
        #   而注入法正是验证审计器有效性的主要手段，R-019。）
        if not (base / "src").is_dir() and not (base / "tests").is_dir():
            result.error = f"不是仓库根（缺 src/ 与 tests/）：{base}"
            return result
        for path in _iter_source_files(base):
            _scan_file(path, base, result)
    except Exception as exc:  # noqa: BLE001 —— 审计任意失败落成 result.error 供 CI 看见：不抛栈，但结论必须可见
        result.error = str(exc)
    return result


def audit_legacy_engine_text(result: LegacyAuditResult | None = None) -> tuple[str, int]:
    """人读版审计报告。返回 (文本, 退出码)。

    退出码：0=干净 / 1=有阻塞残留 / 2=审计失败。
    """
    if result is None:
        result = audit_legacy_engine()
    if result.error:
        return f"审计失败: {result.error}", 2

    lines: list[str] = []
    lines.append("=== 1. legacy 引擎代码（运行时残留）===")
    calls = result.by_kind("call")
    defs = result.by_kind("definition")
    if not calls and not defs:
        lines.append("  （无）")
    else:
        for f in defs:
            lines.append(f"  [定义] {f.path}:{f.line}: {f.text}")
        for f in calls:
            lines.append(f"  [调用] {f.path}:{f.line}: {f.text}")

    lines.append("")
    lines.append("=== 2. 引擎选择开关 ===")
    envs = result.by_kind("env_read")
    if not envs:
        lines.append("  （无）")
    else:
        for f in envs:
            lines.append(f"  {f.path}:{f.line}: {f.text}")

    lines.append("")
    lines.append("=== 3. 测试显式依赖 legacy ===")
    tests = result.by_kind("test_legacy")
    if not tests:
        lines.append("  （无）")
    else:
        for f in tests:
            lines.append(f"  {f.path}:{f.line}: {f.text}")

    lines.append("")
    lines.append("=== 3b. engine=<变量>（静态不可判定，需人工确认）===")
    varf = result.by_kind("engine_var")
    if not varf:
        lines.append("  （无）")
    else:
        for f in varf:
            lines.append(f"  {f.path}:{f.line}: {f.text}")
        lines.append(
            "  ⚠ 这些调用把 engine 值来自参数/字典/命令行——静态不可判定。"
            "删除 legacy 前必须人工确认它们不会传 'legacy'。"
        )

    lines.append("")
    lines.append("=== 4. 注释 / 文档提及（不阻塞删除）===")
    mentions = result.mentions
    lines.append(f"  {len(mentions)} 处")
    for f in mentions[:10]:
        lines.append(f"    {f.path}:{f.line}: {f.text}")
    if len(mentions) > 10:
        lines.append(f"    ... 还有 {len(mentions) - 10} 处")

    lines.append("")
    lines.append(
        f"扫描 {result.scanned_files} 个文件 / {result.scanned_lines} 行；"
        f"阻塞项 {len(result.blocking)} 处"
    )
    if result.blocking:
        lines.append(
            "→ **检测到 legacy 复活**：清掉上述阻塞项（legacy 引擎的定义 / 真调用）"
        )
    else:
        lines.append(
            "→ **无 legacy 残留依赖**（legacy 已退役；回退链保留但只用于显式拒绝）"
        )

    return "\n".join(lines), (1 if result.blocking else 0)
