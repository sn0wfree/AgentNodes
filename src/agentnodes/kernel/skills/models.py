"""Skill data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Skill:
    """A skill document with YAML frontmatter + Markdown body.

    Package form (open standard, <name>/SKILL.md)::

        ---
        name: factor-research
        category: strategy
        description: 因子研究方法论
        tags: [factor, alpha, research]
        license: MIT                 # 可选（标准字段）
        compatibility: claude-code   # 可选（标准字段，<=500）
        allowed-tools: read grep     # 可选（标准字段，实验性，不执行）
        metadata:                    # 可选（标准字段，任意字符串键值）
          author: agentnodes
        ---
        # 因子研究方法论

    Flat form (legacy, <name>.md) is still readable — see
    kernel/skills/loader.py.
    """

    name: str
    category: str = "general"
    description: str = ""
    tags: list[str] = field(default_factory=list)
    path: Path | None = None
    content: str = ""
    #: 标准可选字段（license / compatibility / allowed-tools）与 metadata:
    #: 映射的合并视图。**不参与** list_skills / skill 的返回——新增字段
    #: 默认不输出，两个工具的输出逐字不变。
    metadata: dict[str, str] = field(default_factory=dict)
    #: "package"（<name>/SKILL.md）/ "flat"（旧扁平 *.md）。供迁移统计与
    #: 排障用；不影响任何既有返回面。
    source_format: str = "flat"
