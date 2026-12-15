# -*- coding: utf-8 -*-
"""阶段 6 批①（G14）—— 内置技能包是否符合 skills 开放标准。

钉住四件事：

1. 26 个内置技能已迁移为 <name>/SKILL.md 目录布局，name == 父目录名；
2. 标准可选字段（license / compatibility / metadata / allowed-tools）可解析；
3. 旧扁平形态仍可加载（**加载兼容是硬要求**——迁移不能把既有加载路径打断）；
4. 校验规则由 loader 与 scripts/arch/check_skills_format.py 共用，checker 自检
   与真实仓库扫描都全绿。

失败意味着外部加载器（Claude Code 等按 <dir>/SKILL.md 找）读不到这些技能，
或兼容期被切断。**不新增 batch_gate 步数**：本文件就是那条拦截（设计 §3.3）。
"""

from __future__ import annotations

import importlib.util
import sys
from importlib import resources
from pathlib import Path

import pytest

import agentnodes
from agentnodes.kernel.skills import SkillRegistry
from agentnodes.kernel.skills.loader import (
    check_frontmatter,
    parse_skill_file,
    strict_format_enabled,
)
from agentnodes.kernel.skills.models import Skill

SKILLS_DIR = Path(agentnodes.__file__).parent / "templates" / ".skills"
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

#: 26 个内置技能的**回归基线**（迁移前由设计 §2.6 V1 实测：26 文件 / 26 唯一名）。
#: 迁移的验收之一就是这张表逐字不变——改名等于改工具面。
EXPECTED_NAMES = (
    "asset-allocation",
    "backtest-diagnose",
    "bottleneck-hunter",
    "correlation-analysis",
    "crypto-derivatives",
    "data-routing",
    "event-driven",
    "factor-research",
    "macro-analysis",
    "micro-cap-flow",
    "ml-strategy",
    "multi-factor",
    "options-payoff",
    "pair-trading",
    "performance-attribution",
    "quant-statistics",
    "report-generate",
    "research-discipline",
    "risk-analysis",
    "seasonal",
    "sector-rotation",
    "sentiment-analysis",
    "strategy-generate",
    "thesis-tracker",
    "tushare",
    "volatility",
)


@pytest.fixture(scope="module")
def bundled() -> SkillRegistry:
    registry = SkillRegistry()
    registry.load_directory(SKILLS_DIR)
    return registry


def _write_package(root: Path, dir_name: str, frontmatter: str, body: str = "body\n") -> Path:
    target = root / dir_name
    target.mkdir(parents=True, exist_ok=True)
    skill_md = target / "SKILL.md"
    skill_md.write_text("---\n" + frontmatter + "---\n" + body, encoding="utf-8")
    return skill_md


def _load_checker():
    spec = importlib.util.spec_from_file_location(
        "check_skills_format", SCRIPTS / "arch" / "check_skills_format.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("check_skills_format", module)
    spec.loader.exec_module(module)
    return module


class TestPackageLayout:
    """26 个内置技能的目标形态。"""

    def test_only_skill_packages_at_root(self):
        entries = sorted(p.name for p in SKILLS_DIR.iterdir())
        assert entries == sorted(EXPECTED_NAMES), f"目录清单变了: {entries}"
        assert not list(SKILLS_DIR.glob("*.md")), "根下不应再有扁平 .md"

    def test_each_package_has_skill_md(self):
        for name in EXPECTED_NAMES:
            assert (SKILLS_DIR / name / "SKILL.md").is_file(), f"{name}/SKILL.md 缺失"

    def test_loaded_names_match_frozen_snapshot(self, bundled: SkillRegistry):
        loaded = sorted(s.name for s in bundled.list_all())
        assert loaded == sorted(EXPECTED_NAMES)
        assert len(bundled) == 26

    def test_name_equals_parent_directory(self, bundled: SkillRegistry):
        for skill in bundled.list_all():
            assert skill.source_format == "package", f"{skill.name} 仍是扁平形态"
            assert skill.path is not None
            assert skill.name == skill.path.parent.name, (
                f"name {skill.name!r} != 目录 {skill.path.parent.name!r}"
            )

    def test_descriptions_present(self, bundled: SkillRegistry):
        for skill in bundled.list_all():
            assert skill.description.strip(), f"{skill.name} 缺 description"

    def test_importlib_resources_finds_all_packages(self):
        """装包后（package-data / MANIFEST recursive）必须仍能发现 26 个。"""
        root = resources.files("agentnodes").joinpath("templates/.skills")
        found = sorted(p.name for p in root.iterdir() if p.is_dir())
        assert found == sorted(EXPECTED_NAMES)
        for name in EXPECTED_NAMES:
            assert root.joinpath(name).joinpath("SKILL.md").is_file()


class TestOptionalStandardFields:
    """license / compatibility / metadata / allowed-tools 四个可选字段。"""

    def test_all_optional_fields_parsed(self, tmp_path):
        _write_package(
            tmp_path,
            "opt-skill",
            "name: opt-skill\n"
            "description: 带全部可选字段\n"
            "license: MIT\n"
            "compatibility: claude-code gemini-cli\n"
            "allowed-tools: read grep\n"
            "metadata:\n"
            "  author: agentnodes\n"
            "  version: \"1\"\n",
        )
        skill = parse_skill_file(tmp_path / "opt-skill" / "SKILL.md")
        assert skill is not None
        assert skill.metadata["license"] == "MIT"
        assert skill.metadata["compatibility"] == "claude-code gemini-cli"
        assert skill.metadata["allowed-tools"] == "read grep"
        assert skill.metadata["author"] == "agentnodes"
        assert skill.metadata["version"] == "1"
        # 可选字段不污染 category / tags
        assert skill.category == "general"
        assert skill.tags == []

    def test_optional_fields_absent_is_fine(self, bundled: SkillRegistry):
        skill = bundled.get("factor-research")
        assert skill is not None
        assert "license" not in skill.metadata
        assert "allowed-tools" not in skill.metadata

    def test_skill_model_defaults(self):
        skill = Skill(name="x")
        assert skill.metadata == {}
        assert skill.source_format == "flat"

    def test_backward_compatible_category_and_tags(self, bundled: SkillRegistry):
        skill = bundled.get("factor-research")
        assert skill is not None
        assert skill.category == "strategy"
        assert "factor" in skill.tags


#: 包形态的 name 类违规——**非严格模式也致命**（标准要求 name == 目录名）。
NAME_VIOLATIONS = {
    "uppercase": ("Upper-Name", "Upper-Name"),
    "leading-hyphen": ("-leading", "-leading"),
    "mismatch": ("dir-a", "other-name"),
}

#: 严格模式下全部致命（含 description 两类与缺 name）。
STRICT_VIOLATIONS = {
    "uppercase": ("Upper-Name", "name: Upper-Name\ndescription: ok\n"),
    "leading-hyphen": ("-leading", "name: -leading\ndescription: ok\n"),
    "mismatch": ("dir-a", "name: other-name\ndescription: ok\n"),
    "missing-name": ("no-name", "description: ok\n"),
    "empty-description": ("empty-desc", "name: empty-desc\ndescription:\n"),
    "long-description": (
        "long-desc",
        "name: long-desc\ndescription: " + "x" * 2000 + "\n",
    ),
}


class TestValidation:
    @pytest.mark.parametrize("case", sorted(NAME_VIOLATIONS))
    def test_package_name_violations_rejected(self, tmp_path, case):
        dir_name, declared = NAME_VIOLATIONS[case]
        skill_md = _write_package(tmp_path, dir_name, f"name: {declared}\ndescription: ok\n")
        assert parse_skill_file(skill_md) is None

    @pytest.mark.parametrize("case", sorted(STRICT_VIOLATIONS))
    def test_strict_mode_rejects_all_violations(self, tmp_path, case):
        dir_name, frontmatter = STRICT_VIOLATIONS[case]
        skill_md = _write_package(tmp_path, dir_name, frontmatter)
        assert parse_skill_file(skill_md, strict=True) is None

    def test_lenient_mode_warns_but_keeps_missing_description(self, tmp_path, caplog):
        skill_md = _write_package(tmp_path, "empty-desc", "name: empty-desc\ndescription:\n")
        skill = parse_skill_file(skill_md, strict=False)
        assert skill is not None
        assert skill.description == ""
        assert "missing required field: description" in caplog.text

    def test_package_without_frontmatter_rejected(self, tmp_path):
        target = tmp_path / "bare"
        target.mkdir()
        (target / "SKILL.md").write_text("# just a body\n", encoding="utf-8")
        assert parse_skill_file(target / "SKILL.md") is None

    def test_check_frontmatter_is_shared_rule_source(self):
        problems = check_frontmatter({"name": "a", "description": ""}, dir_name="b")
        assert any("description" in p for p in problems)
        assert any("must equal parent directory" in p for p in problems)

    def test_strict_flag_reads_settings(self, monkeypatch):
        monkeypatch.setenv("AGENTNODES_SKILLS_STRICT_FORMAT", "1")
        assert strict_format_enabled() is True
        monkeypatch.setenv("AGENTNODES_SKILLS_STRICT_FORMAT", "0")
        assert strict_format_enabled() is False

    def test_strict_flag_via_env_rejects(self, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTNODES_SKILLS_STRICT_FORMAT", "1")
        skill_md = _write_package(tmp_path, "empty-desc", "name: empty-desc\ndescription:\n")
        assert parse_skill_file(skill_md) is None


class TestFlatCompatibility:
    """旧扁平形态必须继续可读——迁移不得打断既有加载路径。"""

    def test_flat_file_with_frontmatter_loads(self, tmp_path):
        flat = tmp_path / "old-skill.md"
        flat.write_text(
            "---\nname: old-skill\ndescription: legacy\n---\n# body\n", encoding="utf-8"
        )
        skill = parse_skill_file(flat)
        assert skill is not None
        assert skill.name == "old-skill"
        assert skill.source_format == "flat"

    def test_flat_file_without_frontmatter_keeps_stem_fallback(self, tmp_path):
        flat = tmp_path / "plain-skill.md"
        flat.write_text("# Plain\nJust content.\n", encoding="utf-8")
        skill = parse_skill_file(flat)
        assert skill is not None
        assert skill.name == "plain-skill"
        assert skill.source_format == "flat"

    def test_flat_deprecation_warning_once_per_path(self, tmp_path, caplog):
        flat = tmp_path / "warned-skill.md"
        flat.write_text("---\nname: warned-skill\ndescription: ok\n---\nbody\n", encoding="utf-8")
        caplog.clear()
        parse_skill_file(flat)
        parse_skill_file(flat)
        warnings = [r for r in caplog.records if "is deprecated" in r.getMessage()]
        assert len(warnings) == 1

    def test_registry_loads_flat_dir_alongside_packages(self, tmp_path):
        (tmp_path / "root-flat.md").write_text(
            "---\nname: root-flat\ndescription: ok\n---\nbody\n", encoding="utf-8"
        )
        _write_package(tmp_path, "pkg-skill", "name: pkg-skill\ndescription: ok\n")
        registry = SkillRegistry()
        assert registry.load_directory(tmp_path) == 2
        assert registry.get("root-flat").source_format == "flat"
        assert registry.get("pkg-skill").source_format == "package"

    def test_references_dir_not_loaded_as_skill(self, tmp_path):
        pkg = _write_package(tmp_path, "with-refs", "name: with-refs\ndescription: ok\n")
        refs = pkg.parent / "references"
        refs.mkdir()
        (refs / "deep.md").write_text("---\nname: deep\ndescription: 不是技能\n---\n", encoding="utf-8")
        registry = SkillRegistry()
        registry.load_directory(tmp_path)
        assert registry.get("with-refs") is not None
        assert registry.get("deep") is None


class TestChecker:
    """scripts/arch/check_skills_format.py —— 规则与 loader 同源。"""

    def test_selftest_passes(self):
        assert _load_checker()._selftest() == 0

    def test_real_repo_is_clean(self):
        assert _load_checker().scan(SKILLS_DIR) == []

    def test_detects_flat_file(self, tmp_path):
        (tmp_path / "flat.md").write_text("---\nname: flat\n---\n", encoding="utf-8")
        hits = _load_checker().scan(tmp_path)
        assert len(hits) == 1
        assert "flat skill file" in hits[0][1][0]

    def test_detects_name_mismatch(self, tmp_path):
        _write_package(tmp_path, "dir-b", "name: other\ndescription: ok\n")
        hits = _load_checker().scan(tmp_path)
        assert len(hits) == 1
        assert any("must equal parent directory" in p for p in hits[0][1])

    def test_report_mode_exits_zero(self):
        assert _load_checker().main(["--report"]) == 0
