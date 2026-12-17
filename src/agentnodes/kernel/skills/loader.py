"""SkillLoader — parse YAML frontmatter + Markdown body from skill files.

两种形态共存（2026-12-14，G14 skills 标准对齐）：

* **包形态**（目标形态，遵循 agentskills.io/specification）：一个目录
  <name>/SKILL.md，frontmatter 必填 name（== 父目录名）与 description；
  可选 license / compatibility / metadata / allowed-tools。
* **扁平形态**（兼容形态，迁移前 26 个内置技能的形态）：目录下直接的
  *.md。仍然可读（加载兼容是硬要求），但每次装载记一条 deprecation
  告警（同路径去重）——迁移期不该静默。

校验规则的**唯一事实源**是 check_frontmatter：loader 与
scripts/arch/check_skills_format.py 共用它，避免出现两份会漂移的规则。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from pathlib import Path

from agentnodes.kernel.skills.models import Skill

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(
    r"^---\s*\n(.*?)\n---\s*\n",
    re.DOTALL,
)

#: 包形态的固定文件名（开放标准）。
PACKAGE_FILENAME = "SKILL.md"
#: 形态标记，写进 Skill.source_format。
FORMAT_PACKAGE = "package"
FORMAT_FLAT = "flat"

#: 开放标准的字段约束（agentskills.io/specification）。
NAME_MAX_LEN = 64
DESCRIPTION_MAX_LEN = 1024
COMPATIBILITY_MAX_LEN = 500
_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

#: 进 Skill.metadata 的标准可选字段（metadata: 映射另算）。
OPTIONAL_FIELDS = ("license", "compatibility", "allowed-tools")

#: 已告警过的扁平文件（realpath），保证「每个文件一条」而不是每次扫描一条。
_warned_flat_paths: set[str] = set()


def strict_format_enabled() -> bool:
    """AGENTNODES_SKILLS_STRICT_FORMAT（默认 false = 兼容优先）。

    严格模式下 frontmatter 不合规的技能**不进 registry**；非严格模式只
    告警并放行（否则用户既有的扁平技能会在升级当天集体消失）。布局层面的
    偏斜（扁平 vs 包）不受该开关影响——它永远是告警，永远可读。
    """
    # 函数内 import：skills 包被 builtin_tools / CLI / MCP 多处前置 import，
    # 模块层再拉一遍配置层会拖慢冷启动（同 governance.py 的取舍）。
    from agentnodes.foundation.config.settings import EnvConfig

    return EnvConfig.current().get_bool("AGENTNODES_SKILLS_STRICT_FORMAT", False)


def check_frontmatter(
    meta: Mapping[str, object],
    *,
    dir_name: str | None = None,
) -> list[str]:
    """按开放标准校验 frontmatter，返回违规描述列表（空 = 合规）。

    dir_name 非 None 时额外校验「name 必须等于父目录名」——只有包形态有
    父目录语义，扁平形态传 None。

    这是 loader 与 scripts/arch/check_skills_format.py 的共用规则；
    **不要**在 checker 里重写一份。
    """
    problems: list[str] = []

    raw_name = meta.get("name")
    name = _as_str(raw_name) if raw_name is not None else ""
    if not name.strip():
        problems.append("missing required field: name")
    else:
        if len(name) > NAME_MAX_LEN:
            problems.append(f"name too long ({len(name)} > {NAME_MAX_LEN})")
        if not _NAME_RE.match(name):
            problems.append(
                "name must match ^[a-z0-9]+(-[a-z0-9]+)*$ "
                "(lowercase letters, digits, single hyphens; "
                "no leading/trailing hyphen)"
            )
        if dir_name is not None and name != dir_name:
            problems.append(f"name {name!r} must equal parent directory {dir_name!r}")

    raw_desc = meta.get("description")
    description = _as_str(raw_desc) if raw_desc is not None else ""
    if not description.strip():
        problems.append("missing required field: description")
    elif len(description) > DESCRIPTION_MAX_LEN:
        problems.append(
            f"description too long ({len(description)} > {DESCRIPTION_MAX_LEN})"
        )

    compatibility = meta.get("compatibility")
    if compatibility is not None and not isinstance(compatibility, Mapping):
        compat_text = _as_str(compatibility)
        if len(compat_text) > COMPATIBILITY_MAX_LEN:
            problems.append(
                f"compatibility too long ({len(compat_text)} "
                f"> {COMPATIBILITY_MAX_LEN})"
            )

    metadata_block = meta.get("metadata")
    if metadata_block is not None and not isinstance(metadata_block, Mapping):
        problems.append("metadata must be a mapping of string keys to values")

    allowed_tools = meta.get("allowed-tools")
    if isinstance(allowed_tools, Mapping):
        problems.append("allowed-tools must be a space-separated string")

    return problems


def parse_skill_file(path: Path, *, strict: bool | None = None) -> Skill | None:
    """Parse a skill file into a Skill object.

    path.name == "SKILL.md" ⇒ 包形态（父目录名参与校验）；其余 *.md ⇒ 扁平
    兼容形态。strict 为 None 时读 AGENTNODES_SKILLS_STRICT_FORMAT。

    Returns None if the file cannot be read, or if it is rejected: in
    package form name violations are always fatal, and with strict every
    frontmatter violation is fatal.
    """
    if strict is None:
        strict = strict_format_enabled()

    form = FORMAT_PACKAGE if path.name == PACKAGE_FILENAME else FORMAT_FLAT
    dir_name = path.parent.name if form == FORMAT_PACKAGE else None

    try:
        text = path.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001  读技能文件失败记 warning 返回 None：单个技能文件坏掉不影响其余加载
        logger.warning("Failed to read %s: %s", path, exc)
        return None

    if form == FORMAT_FLAT:
        _warn_flat_once(path)

    match = _FRONTMATTER_RE.match(text)
    if match:
        frontmatter_text = match.group(1)
        body = text[match.end():].strip()
        meta = _parse_frontmatter(frontmatter_text)
    else:
        # 无 frontmatter：扁平形态照旧「整篇当正文」（旧行为）；包形态缺
        # name/description，直接拒——回落 path.stem 会得到 "SKILL" 让所有
        # 包互相覆盖（设计 §2.1 的原始缺陷）。
        body = text.strip()
        meta = {}
        if form == FORMAT_PACKAGE:
            logger.warning(
                "Skill package %s has no YAML frontmatter; skipped "
                "(name/description are required fields)",
                path,
            )
            return None

    problems = check_frontmatter(meta, dir_name=dir_name)
    fatal = _fatal_problems(problems, form=form, strict=strict)
    if fatal:
        logger.warning("Skill %s rejected: %s", path, "; ".join(fatal))
        return None
    for problem in problems:
        logger.warning("Skill %s: %s", path, problem)

    raw_name = meta.get("name")
    name = _as_str(raw_name) if raw_name is not None else ""
    if not name.strip():
        # 扁平形态的兼容回落：文件名即技能名（今天的行为）。
        name = path.stem

    return Skill(
        name=name,
        category=_as_str(meta.get("category", "general")),
        description=_as_str(meta.get("description", "")),
        tags=_parse_tags(meta.get("tags", [])),
        content=body,
        path=path,
        metadata=_collect_metadata(meta),
        source_format=form,
    )


def check_skill_package(skill_dir: Path) -> list[str]:
    """校验一个技能包目录（<dir>/SKILL.md），返回违规描述（空 = 合规）。

    scripts/arch/check_skills_format.py 的实现体——结构检查（缺文件/缺
    frontmatter）与字段检查（check_frontmatter）都在这里，checker 只负责
    遍历目录与打印，不重写规则。
    """
    skill_md = skill_dir / PACKAGE_FILENAME
    if not skill_md.is_file():
        return [f"missing {PACKAGE_FILENAME} (a skill package is <name>/SKILL.md)"]
    try:
        text = skill_md.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 —— 读取 SKILL.md 失败返回 unreadable 诊断：不抛出以继续结构检查
        return [f"unreadable: {exc}"]
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return ["missing YAML frontmatter (--- block with name and description)"]
    meta = _parse_frontmatter(match.group(1))
    return check_frontmatter(meta, dir_name=skill_dir.name)


def _fatal_problems(
    problems: list[str],
    *,
    form: str,
    strict: bool,
) -> list[str]:
    """哪些违规会让技能**不进 registry**。

    * 包形态：name 相关一律致命（标准要求 name == 目录名、字符集受限；
      静默改名会让 skill 工具按名找不到）。
    * 严格模式：全部致命。
    * 其余：只告警——加载兼容优先。
    """
    if strict:
        return list(problems)
    if form == FORMAT_PACKAGE:
        return [p for p in problems if p.startswith("name ") or p.startswith("name")]
    return []


def _warn_flat_once(path: Path) -> None:
    """扁平形态每个文件告警一次（迁移期提示，不是错误）。"""
    try:
        key = str(path.resolve())
    except OSError:  # pragma: no cover - resolve 只在极端路径失败
        key = str(path)
    if key in _warned_flat_paths:
        return
    _warned_flat_paths.add(key)
    logger.warning(
        "Flat skill file %s is deprecated (open standard: <name>/SKILL.md). "
        "It still loads; migrate to %s/SKILL.md.",
        path,
        path.stem,
    )


def _collect_metadata(meta: Mapping[str, object]) -> dict[str, str]:
    """标准可选字段 + metadata: 映射的合并视图（扁平字符串值）。"""
    out: dict[str, str] = {}
    nested = meta.get("metadata")
    if isinstance(nested, Mapping):
        for key, value in nested.items():
            out[str(key)] = _as_str(value)
    for field_name in OPTIONAL_FIELDS:
        if field_name in meta and not isinstance(meta[field_name], Mapping):
            out[field_name] = _as_str(meta[field_name])
    return out


def _as_str(v: object) -> str:
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return ", ".join(str(x) for x in v)
    if isinstance(v, Mapping):
        return ", ".join(f"{k}: {v}" for k, v in v.items())
    return str(v)


def _parse_frontmatter(text: str) -> dict[str, object]:
    """Minimal YAML frontmatter parser (no PyYAML dependency).

    支持：标量、[a, b, c] 行内列表、以及**一级缩进映射**（metadata: 下的
    key: value）。后者是标准 metadata 字段的形态——旧实现会把缩进行当顶级
    键，metadata: 的映射因此丢失。
    """
    result: dict[str, object] = {}
    current_map: dict[str, str] | None = None
    for raw_line in text.strip().splitlines():
        if not raw_line.strip() or raw_line.strip().startswith("#"):
            continue
        indented = raw_line[:1].isspace()
        line = raw_line.strip()
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if indented and current_map is not None:
            current_map[key] = value.strip("'\"")
            continue
        if not value:
            current_map = {}
            result[key] = current_map
            continue
        current_map = None
        # Handle YAML list syntax [a, b, c]
        if value.startswith("[") and value.endswith("]"):
            items = [
                v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()
            ]
            result[key] = items
        else:
            result[key] = value.strip("'\"")
    return result


def _parse_tags(tags: str | list[str]) -> list[str]:
    """Normalize tags to list of strings."""
    if isinstance(tags, list):
        return [str(t).strip() for t in tags if t]
    if isinstance(tags, str):
        # Handle "[a, b, c]" format
        if tags.startswith("[") and tags.endswith("]"):
            return [
                t.strip().strip("'\"") for t in tags[1:-1].split(",") if t.strip()
            ]
        return [tags.strip()]
    return []
