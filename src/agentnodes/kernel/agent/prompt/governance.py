"""装配期治理文档（AGENTS.md）加载器 —— 阶段 1 单文件 + 阶段 2 分层。

职责边界（见 docs/design/agents-md-loader-upgrade-20261205.md）：

- 只从 settings 读路径与上限，不直接读环境变量；
- 生成带稳定标记 / 源路径 / sha256 / 截断状态的治理块；
- 幂等去重：传入的 prompt 已含标记时原样返回；
- 失败降级：文件缺失 / 不可读 / 超限均不抛异常，告警一次后继续装配。

阶段 2（G9，2026-12-15）：把单文件扩展成「根 → 子目录」多层装配。

- AGENTNODES_GOVERNANCE_LAYERS_ENABLED 默认 false：开关关时走旧单文件
  分支，输出与阶段 1 逐字节相同（不出现 layer / precedence 行）；
- 开关开：根仍是 AGENTNODES_GOVERNANCE_AGENTS_PATH（空 = 关闭不变），
  再从 workspace 向下按 AGENTNODES_GOVERNANCE_MAX_DEPTH 找同名
  AGENTS.md，按「根 → 深」逐块渲染；同一文件（realpath）只出现一次；
- 所有块正文总字节不超过 AGENTNODES_GOVERNANCE_MAX_BYTES：超限从最深层
  开始丢，被丢的块保留头并写 status: DROPPED (budget)；只剩首块仍超限
  时沿用旧口径截断并标 TRUNCATED；
- 冲突语义：不做正文合并，根块带一行 precedence: 指令（deeper wins）；
- paths: 作用域：治理文件带 YAML frontmatter paths:
  [glob, ...] 时
  不进 system prompt（layer: scoped），而是在工具调用目标路径命中时附到
  该次 tool_result 前缀（工具执行期是唯一知道目标文件的时点）。

不解析条款、不选规则子集、不与 RSI task_signature 交互、不写文件。
ZCode 与本模块读取同一份文件，保持单一事实来源。
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentnodes.foundation.config.settings import EnvConfig

logger = logging.getLogger(__name__)

#: 治理块起始标记（幂等判据，测试与运行时共用）。
GOVERNANCE_MARKER = "<!-- agentnodes:governance:agents-md -->"
_END_MARKER = "<!-- /agentnodes:governance:agents-md -->"

#: 分层块优先级指令（只出现在根块）。
PRECEDENCE_LINE = "precedence: 嵌套规则与上层冲突时，以更靠近该文件的层为准"

LAYER_ROOT = "root"
LAYER_NESTED = "nested"
LAYER_SCOPED = "scoped"

#: 子目录发现时跳过的目录名（隐藏目录按前缀跳过）。
_SKIP_DIR_NAMES = frozenset({"node_modules", "__pycache__", "venv"})
#: 工具参数里代表「目标文件」的键（paths: 作用域匹配用）。
_TARGET_ARG_KEYS = ("path", "file_path", "target")

_FRONTMATTER_RE = re.compile(
    r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)",
    re.DOTALL,
)

_warned: set[str] = set()

__all__ = [
    "GOVERNANCE_MARKER",
    "PRECEDENCE_LINE",
    "GovernanceLayer",
    "apply_governance_block",
    "discover_layers",
    "load_governance_block",
    "render_scoped_for_tool",
    "reset_warnings",
]


@dataclass(frozen=True)
class GovernanceLayer:
    """一层治理文件的解析结果（原始字节 + 渲染正文 + 作用域）。"""

    path: Path
    payload: bytes
    body: str
    layer: str
    sha256: str
    paths: tuple[str, ...] = ()
    depth: int = 0

    @property
    def size(self) -> int:
        """预算与 status 口径的字节数（scoped 去掉 frontmatter 后计）。"""
        if self.layer == LAYER_SCOPED:
            return len(self.body.encode("utf-8"))
        return len(self.payload)


def reset_warnings() -> None:
    """清空告警去重集合（测试用）。"""
    _warned.clear()


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def _resolve_path(raw: str | None, workspace: Path | None) -> Path | None:
    text = (raw or "").strip()
    if not text:
        return None
    path = Path(text).expanduser()
    if path.is_absolute():
        return path
    base = workspace if workspace is not None else Path.cwd()
    return Path(base) / path


def _layers_enabled() -> bool:
    """分层发现开关（默认 false = 阶段 1 单文件行为）。"""
    return bool(
        EnvConfig.current().get_bool("AGENTNODES_GOVERNANCE_LAYERS_ENABLED", False)
    )


def _max_bytes_limit() -> int | None:
    max_bytes = EnvConfig.current().get_int("AGENTNODES_GOVERNANCE_MAX_BYTES")
    return int(max_bytes) if max_bytes is not None and max_bytes > 0 else None


def _real_key(path: Path) -> str:
    try:
        return os.path.normcase(str(path.resolve()))
    except OSError:  # pragma: no cover - resolve 只在极端路径失败
        return os.path.normcase(str(path))


def _strip_quotes(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        return text[1:-1]
    return text


def _parse_paths_patterns(frontmatter: str) -> list[str] | None:
    """从 frontmatter 提取 paths:（缺失返回 None）。

    支持行内列表 paths: ["a/**", b]、单值、以及块列表（- item 续行）。
    """
    lines = frontmatter.splitlines()
    for idx, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not stripped.startswith("paths:"):
            continue
        value = stripped[len("paths:"):].strip()
        if value.startswith("["):
            inner = value[1:-1] if value.endswith("]") else value[1:]
            return [
                item for item in (_strip_quotes(p) for p in inner.split(",")) if item
            ]
        if value:
            return [_strip_quotes(value)]
        items: list[str] = []
        for follow in lines[idx + 1:]:
            text = follow.strip()
            if not text:
                continue
            if not text.startswith("-"):
                break
            item = _strip_quotes(text[1:])
            if item:
                items.append(item)
        return items
    return None


def _split_frontmatter(text: str) -> tuple[tuple[str, ...] | None, str]:
    """识别带 paths: 的 frontmatter；其余文本整篇当正文（不误伤分隔线）。"""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None, text
    patterns = _parse_paths_patterns(match.group(1))
    if patterns is None:
        return None, text
    return tuple(patterns), text[match.end():]


def _warn_unknown_frontmatter_keys(path: Path, text: str) -> None:
    """识别到的 frontmatter 里出现 schema 未登记的顶层键 → 仅告警（不改解析行为）。

    资产 schema 登记表在 ``foundation/config/layers.py``（基因层，批 0）；
    本批只要求「未知键只告警」，文件格式与装载/渲染行为保持不变。
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return
    from agentnodes.foundation.config.layers import unknown_asset_keys

    keys: list[str] = []
    for raw in match.group(1).splitlines():
        if not raw or raw[0].isspace() or raw.lstrip().startswith("#"):
            continue
        if ":" not in raw:
            continue
        keys.append(raw.split(":", 1)[0].strip())
    unknown = unknown_asset_keys("governance_frontmatter", keys)
    if unknown:
        _warn_once(
            f"unknown-frontmatter:{path}:{','.join(unknown)}",
            "[governance] AGENTS.md %s frontmatter has unknown keys (ignored): %s",
            path, ", ".join(unknown),
        )


def _read_layer(path: Path, *, layer: str, depth: int) -> GovernanceLayer | None:
    try:
        if not path.is_file():
            _warn_once(
                f"missing:{path}",
                "[governance] AGENTS.md not found: %s (injection skipped)",
                path,
            )
            return None
        payload = path.read_bytes()
    except OSError as exc:
        _warn_once(
            f"unreadable:{path}",
            "[governance] cannot read AGENTS.md %s: %s (injection skipped)",
            path, exc,
        )
        return None

    try:
        raw_text = payload.decode("utf-8")
    except UnicodeDecodeError:
        raw_text = payload.decode("utf-8", errors="replace")
        _warn_once(
            f"decode:{path}",
            "[governance] AGENTS.md %s is not valid UTF-8; "
            "invalid bytes replaced",
            path,
        )
    # 统一注入换行：Windows 上 write_text 会把 \n 写成 \r\n，
    # 提示词正文不应随平台变化；哈希仍按原始字节计算。
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    patterns, body = _split_frontmatter(text)
    if patterns is not None:
        _warn_unknown_frontmatter_keys(path, text)
    actual_layer = LAYER_SCOPED if patterns is not None else layer
    return GovernanceLayer(
        path=path,
        payload=payload,
        body=body if patterns is not None else text,
        layer=actual_layer,
        sha256=hashlib.sha256(payload).hexdigest(),
        paths=patterns or (),
        depth=depth,
    )


def _iter_nested_agents(workspace: Path, max_depth: int):
    """自 workspace 向下找同名 AGENTS.md（深度上限 max_depth）。"""
    root = Path(workspace)
    if not root.is_dir():
        return
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        directory, depth = stack.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.name == "AGENTS.md" and entry.is_file():
                    yield Path(entry.path), depth
                elif (
                    entry.is_dir(follow_symlinks=False)
                    and not entry.name.startswith(".")
                    and entry.name not in _SKIP_DIR_NAMES
                    and depth < max_depth
                ):
                    stack.append((Path(entry.path), depth + 1))
            except OSError:
                continue


def discover_layers(*, workspace: Path | None = None) -> list[GovernanceLayer]:
    """发现并解析所有治理层：root 在前，nested 按 (深度, 路径) 升序。"""
    raw = EnvConfig.current().get_str("AGENTNODES_GOVERNANCE_AGENTS_PATH")
    root_path = _resolve_path(raw, workspace)
    if root_path is None:
        return []
    layers: list[GovernanceLayer] = []
    seen: set[str] = set()
    root = _read_layer(root_path, layer=LAYER_ROOT, depth=0)
    if root is not None:
        layers.append(root)
        seen.add(_real_key(root_path))
    if workspace is None:
        return layers

    max_depth = EnvConfig.current().get_int("AGENTNODES_GOVERNANCE_MAX_DEPTH")
    depth_limit = max(0, int(max_depth)) if max_depth is not None else 3
    nested: list[GovernanceLayer] = []
    for path, depth in _iter_nested_agents(Path(workspace), depth_limit):
        key = _real_key(path)
        if key in seen:
            continue
        layer = _read_layer(path, layer=LAYER_NESTED, depth=depth)
        if layer is None:
            continue
        seen.add(key)
        nested.append(layer)
    nested.sort(key=lambda item: (item.depth, str(item.path)))
    return layers + nested


def _render_block(
    layer: GovernanceLayer,
    *,
    status: str,
    body: str | None,
    precedence: bool = False,
) -> str:
    lines = [GOVERNANCE_MARKER, f"source: {layer.path}", f"layer: {layer.layer}"]
    if precedence:
        lines.append(PRECEDENCE_LINE)
    lines.extend((f"sha256: {layer.sha256}", status))
    header = "\n".join(lines)
    if body is None:
        return f"{header}\n{_END_MARKER}"
    return f"{header}\n{body.rstrip()}\n{_END_MARKER}"


def _cut_payload(payload: bytes, limit: int) -> bytes:
    cut = payload[:limit]
    newline = cut.rfind(b"\n")
    if newline > 0:
        cut = cut[: newline + 1]
    return cut


def _render_layers(
    layers: list[GovernanceLayer], limit: int | None
) -> str | None:
    """渲染进 system prompt 的层（root + nested；scoped 不进提示词）。"""
    unconditional = [layer for layer in layers if layer.layer != LAYER_SCOPED]
    if not unconditional:
        return None
    kept = list(unconditional)
    dropped: set[int] = set()
    if limit is not None:
        total = sum(layer.size for layer in kept)
        while total > limit and len(kept) > 1:
            removed = kept.pop()
            total -= removed.size
            dropped.add(id(removed))

    blocks: list[str] = []
    for layer in unconditional:
        if id(layer) in dropped:
            _warn_once(
                f"dropped:{layer.path}:{limit}",
                "[governance] AGENTS.md %s dropped (budget %s bytes exceeded)",
                layer.path, limit,
            )
            blocks.append(_render_block(
                layer, status="status: DROPPED (budget)", body=None,
            ))
            continue
        body = layer.body
        size = layer.size
        status = f"status: FULL ({size} bytes)"
        if limit is not None and layer is kept[0] and size > limit:
            shown = _cut_payload(layer.payload, limit)
            try:
                body = shown.decode("utf-8")
            except UnicodeDecodeError:
                body = shown.decode("utf-8", errors="replace")
            body = body.replace("\r\n", "\n").replace("\r", "\n")
            status = (
                f"status: TRUNCATED (injected {len(shown)}/"
                f"{len(layer.payload)} bytes)"
            )
            _warn_once(
                f"truncated:{layer.path}:{len(layer.payload)}",
                "[governance] AGENTS.md %s exceeds %d bytes (%d actual); "
                "injecting marked prefix only",
                layer.path, limit, len(layer.payload),
            )
        blocks.append(_render_block(
            layer,
            status=status,
            body=body,
            precedence=(layer.layer == LAYER_ROOT),
        ))
    return "\n\n".join(blocks)


def _load_layered(workspace: Path | None) -> str | None:
    layers = discover_layers(workspace=workspace)
    if not layers:
        return None
    return _render_layers(layers, _max_bytes_limit())


def load_governance_block(*, workspace: Path | None = None) -> str | None:
    """读取 AGENTS.md 并渲染治理块；未启用或失败时返回 None。

    sha256 始终基于原始文件字节，截断只影响注入正文；这样 trace
    中的哈希仍能与磁盘文件逐字节核对。
    """
    if _layers_enabled():
        return _load_layered(workspace)

    # ── 阶段 1 单文件分支（开关关：输出与改动前逐字节相同）──────────
    # 字面量调用形态：tests/test_settings.py 的扫描器只认
    # EnvConfig.current().get_*("NAME")，用常量间接传名会逃过「死声明」
    # 门禁（R-011 的已知盲区）。
    raw = EnvConfig.current().get_str("AGENTNODES_GOVERNANCE_AGENTS_PATH")
    path = _resolve_path(raw, workspace)
    if path is None:
        return None

    try:
        if not path.is_file():
            _warn_once(
                f"missing:{path}",
                "[governance] AGENTS.md not found: %s (injection skipped)",
                path,
            )
            return None
        payload = path.read_bytes()
    except OSError as exc:
        _warn_once(
            f"unreadable:{path}",
            "[governance] cannot read AGENTS.md %s: %s (injection skipped)",
            path, exc,
        )
        return None

    limit = _max_bytes_limit()
    shown = payload
    truncated = False
    if limit is not None and len(payload) > limit:
        shown = _cut_payload(payload, limit)
        truncated = True
        _warn_once(
            f"truncated:{path}:{len(payload)}",
            "[governance] AGENTS.md %s exceeds %d bytes (%d actual); "
            "injecting marked prefix only",
            path, limit, len(payload),
        )

    try:
        text = shown.decode("utf-8")
    except UnicodeDecodeError:
        text = shown.decode("utf-8", errors="replace")
        _warn_once(
            f"decode:{path}",
            "[governance] AGENTS.md %s is not valid UTF-8; "
            "invalid bytes replaced",
            path,
        )
    # 统一注入换行：Windows 上 write_text 会把 \n 写成 \r\n，
    # 提示词正文不应随平台变化；哈希仍按原始字节计算。
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    digest = hashlib.sha256(payload).hexdigest()
    if truncated:
        status = (
            f"status: TRUNCATED (injected {len(shown)}/{len(payload)} bytes)"
        )
    else:
        status = f"status: FULL ({len(payload)} bytes)"
    header = "\n".join((
        GOVERNANCE_MARKER,
        f"source: {path}",
        f"sha256: {digest}",
        status,
    ))
    return f"{header}\n{text.rstrip()}\n{_END_MARKER}"


def _glob_regex(pattern: str) -> re.Pattern[str]:
    """把 workspace 相对 glob 转成正则（支持 ** / * / ?）。"""
    text = pattern.replace("\\", "/")
    parts: list[str] = ["^"]
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "*":
            if i + 1 < n and text[i + 1] == "*":
                if i + 2 < n and text[i + 2] == "/":
                    parts.append("(?:.*/)?")
                    i += 3
                    continue
                parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
        elif ch == "?":
            parts.append("[^/]")
        else:
            parts.append(re.escape(ch))
        i += 1
    parts.append("$")
    return re.compile("".join(parts))


def _tool_targets(workspace: Path, arguments: dict[str, Any]) -> list[str]:
    """从工具参数取目标文件并归一成 workspace 相对 posix 路径。"""
    try:
        ws_resolved = Path(workspace).resolve()
    except OSError:  # pragma: no cover
        ws_resolved = Path(workspace)
    out: list[str] = []
    for key in _TARGET_ARG_KEYS:
        value = arguments.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            candidate = ws_resolved / candidate
        try:
            resolved = candidate.resolve()
            out.append(resolved.relative_to(ws_resolved).as_posix())
        except (OSError, ValueError):
            out.append(str(candidate).replace("\\", "/"))
    return out


def render_scoped_for_tool(
    workspace: Path | None, arguments: Any
) -> str | None:
    """命中 paths: 作用域时返回应附在 tool_result 前缀的治理块。

    只在分层开关打开时生效；未命中、无作用域文件或参数不是 dict 时返回
    None（调用方原样返回工具结果）。
    """
    if workspace is None or not isinstance(arguments, dict):
        return None
    if not _layers_enabled():
        return None
    layers = [
        layer for layer in discover_layers(workspace=workspace)
        if layer.layer == LAYER_SCOPED and layer.paths
    ]
    if not layers:
        return None
    targets = _tool_targets(Path(workspace), arguments)
    if not targets:
        return None
    limit = _max_bytes_limit()
    blocks: list[str] = []
    for layer in layers:
        matched = any(
            _glob_regex(pattern).match(target)
            for pattern in layer.paths
            for target in targets
        )
        if not matched:
            continue
        body = layer.body
        size = layer.size
        status = f"status: FULL ({size} bytes)"
        if limit is not None and size > limit:
            shown = _cut_payload(body.encode("utf-8"), limit)
            body = shown.decode("utf-8", errors="replace")
            status = (
                f"status: TRUNCATED (injected {len(shown)}/{size} bytes)"
            )
        blocks.append(_render_block(layer, status=status, body=body))
    return "\n\n".join(blocks) if blocks else None


def apply_governance_block(
    system_prompt: str | None, *, workspace: Path | None = None
) -> str | None:
    """把治理块追加到 system prompt 末尾；已含标记时原样返回。"""
    block = load_governance_block(workspace=workspace)
    if not block:
        return system_prompt
    if system_prompt and GOVERNANCE_MARKER in system_prompt:
        return system_prompt
    if system_prompt:
        return f"{system_prompt}\n\n{block}"
    return block
