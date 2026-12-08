"""locus 坐标系测试（基因系统仪表①）。

**关键设计**：断言必须有正向前提（R-009）——
不只测「错的时候报错」，还要测「对的时候通过」，
否则两边同时坏成一样也会绿。

**注入法（R-019）**：校验类函数的正确性靠「注入违规会不会红」证明，
不靠「当前 0 违规」。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentnodes.kernel.evolution import locus_registry as locus_registry_module
from agentnodes.kernel.evolution.locus_registry import (
    GeneRef,
    LocusNotFound,
    LocusRegistry,
    default_manifest_path,
    format_ref,
    load_registry,
    registry_from_payload,
)

ROOT = Path(__file__).resolve().parents[1]
#: 清单 JSON 的**唯一副本**：随包分发的运行期数据（与消费方同目录）。
MANIFEST = (
    ROOT / "src" / "agentnodes" / "kernel" / "evolution"
    / "gene-locus-manifest-20261206.json"
)


@pytest.fixture(scope="module")
def registry() -> LocusRegistry:
    return load_registry(MANIFEST)


# ── 登记集形状 ──────────────────────────────────────────────────────

def test_registry_has_30_loci_plus_structural_blocks(registry):
    """30 个原则级 locus + 2 个结构区块（结构区块不计入 30）。"""
    assert len(registry.loci) == 30
    assert len(registry.structural_blocks) == 2
    assert len(registry.active_loci) == 30


def test_gene_ids_are_stable_namespace(registry):
    """gene_id 沿用清单里的既有编号，不另造一套。"""
    ids = {x.gene_id for x in registry.loci}
    assert "R-002" in ids
    assert "L0-P01" in ids
    # 10 原则 + 20 规则
    assert len([i for i in ids if i.startswith("L0-P")]) == 10
    assert len([i for i in ids if i.startswith("R-")]) == 20


def test_text_sha256_matches_manifest_raw(registry):
    """模块的 text_sha256 与清单的 content_sha256 逐条一致（同口径）。"""
    raw = json.loads(MANIFEST.read_text(encoding="utf-8"))
    raw_map = {x["id"]: x["content_sha256"] for x in raw["loci"]}
    for locus in registry.loci:
        assert locus.text_sha256 == raw_map[locus.gene_id]


def test_registry_set_sha256_self_consistent(registry):
    """集合指纹自洽：重算 == 清单登记（证明指纹算法与清单同口径）。"""
    assert registry.verify_set_sha256() is True
    assert registry.compute_set_sha256() == registry.locus_set_sha256


def test_duplicate_gene_id_rejected():
    """ID 重复必须显式失败，不静默取第一个。"""
    payload = {
        "loci": [
            {
                "id": "R-001", "kind": "rule", "tier": "stable",
                "source": ".rules/rules.md", "start_line": 1, "end_line": 2,
                "title": "t", "level": "MUST", "content_sha256": "a" * 64,
                "char_count": 1, "version": 1, "status": "active",
            },
            {
                "id": "R-001", "kind": "rule", "tier": "stable",
                "source": ".rules/rules.md", "start_line": 3, "end_line": 4,
                "title": "t2", "level": "MUST", "content_sha256": "b" * 64,
                "char_count": 1, "version": 1, "status": "active",
            },
        ]
    }
    with pytest.raises(ValueError, match="duplicate gene_id"):
        registry_from_payload(payload)


# ── 清单定位 ────────────────────────────────────────────────────────

def test_default_manifest_path_is_module_relative():
    """默认清单路径相对**本模块目录**（清单与消费方同目录），不是相对 CWD。

    相对 CWD 的话，从别的工作目录调用就找不到清单——
    症状是「查不到位点」，很难定位。

    **为什么不是仓库根相对**（旧口径是 `parents[4]`）：那在源码树布局下
    恰好成立，装包布局下却落到 `site-packages` 的上一级 ⇒ 清单找不到 ⇒
    `RuleObserver()` 抛 `FileNotFoundError`（实测复现）。
    """
    path = default_manifest_path()
    assert path.is_absolute()
    assert path.is_file()
    assert path.name == "gene-locus-manifest-20261206.json"
    # 与消费模块同目录 ⇒ 源码树与装包布局下同一条规则成立
    assert path.parent == Path(locus_registry_module.__file__).resolve().parent


def test_load_registry_works_outside_repo_cwd(tmp_path, monkeypatch):
    """**回归**：换工作目录后仍能加载（路径不依赖 CWD）。"""
    monkeypatch.chdir(tmp_path)
    reg = load_registry()
    assert len(reg.loci) == 30


# ── 查 ─────────────────────────────────────────────────────────────

def test_get_returns_locus(registry):
    locus = registry.get("R-002")
    assert locus.gene_id == "R-002"
    assert locus.source == ".rules/rules.md"
    assert locus.start_line <= locus.end_line


def test_get_unknown_id_raises(registry):
    """显式失败：坐标系答错比答不响更糟。"""
    with pytest.raises(LocusNotFound):
        registry.get("R-999")
    assert registry.find("R-999") is None


def test_structural_block_is_reachable(registry):
    """结构区块虽不计入 30，但可寻址。"""
    assert registry.get("L0-S01").kind == "checklist"
    assert registry.get("L0-S02").tier == "meta"


# ── 坐标引用 ────────────────────────────────────────────────────────

def test_ref_includes_hash_prefix(registry):
    """引用必须带哈希短前缀（只有 gene_id 定位不了版本）。"""
    locus = registry.get("R-002")
    ref = locus.ref()
    assert ref == f"R-002@{locus.text_sha256[:8]}"
    assert "@" in ref


def test_resolve_bare_and_pinned(registry):
    parsed = registry.resolve("R-002")
    assert parsed == GeneRef("R-002", None)
    pinned = registry.resolve(registry.get("R-002").ref())
    assert pinned.gene_id == "R-002"
    assert pinned.text_sha256 == registry.get("R-002").text_sha256[:8]


def test_resolve_rejects_malformed(registry):
    with pytest.raises(ValueError, match="malformed gene reference"):
        registry.resolve("not a ref!")
    with pytest.raises(ValueError):
        registry.resolve("R-002@ZZZZZZZZ")


def test_resolve_strict_accepts_current_version(registry):
    locus = registry.get("R-002")
    assert registry.resolve_strict(locus.ref()).gene_id == "R-002"


def test_resolve_strict_rejects_stale_hash(registry):
    """**注入法**：把哈希换成别的位点的 → 必须失配报错。

    这条是「目标变异后立刻报警」的落点；没有它，引用只是装饰。
    """
    other = registry.get("R-003")
    stale = f"R-002@{other.text_sha256[:8]}"
    with pytest.raises(ValueError, match="stale gene reference"):
        registry.resolve_strict(stale)


def test_resolve_strict_unknown_id_raises(registry):
    with pytest.raises(LocusNotFound):
        registry.resolve_strict("R-999@abcdef12")


def test_format_ref_truncates_to_8():
    assert format_ref("R-001", "0123456789abcdef") == "R-001@01234567"


# ── 内容校验 ────────────────────────────────────────────────────────

def test_verify_text_sha256_accepts_exact_source_block(registry):
    """正向前提：与清单同源的原文必须通过（口径一致，不是恒红）。"""
    locus = registry.get("R-002")
    source = (ROOT / ".rules" / "rules.md").read_text(encoding="utf-8")
    lines = source.splitlines()
    block = "\n".join(lines[locus.start_line - 1 : locus.end_line])
    assert registry.verify_text_sha256("R-002", block) is True


def test_verify_text_sha256_rejects_mutated_text(registry):
    """**注入法**：改动一个字符 → 必须红。"""
    locus = registry.get("R-002")
    source = (ROOT / ".rules" / "rules.md").read_text(encoding="utf-8")
    lines = source.splitlines()
    block = "\n".join(lines[locus.start_line - 1 : locus.end_line])
    mutated = block.replace("MUST", "MAYBE", 1)
    assert mutated != block, "注入失败：原文里没有 MUST，改动没生效"
    assert registry.verify_text_sha256("R-002", mutated) is False


def test_verify_text_sha256_normalizes_trailing_whitespace(registry):
    """行尾空白不算内容变化（与清单规范化口径一致）。"""
    locus = registry.get("R-002")
    source = (ROOT / ".rules" / "rules.md").read_text(encoding="utf-8")
    lines = source.splitlines()
    block = "\n".join(lines[locus.start_line - 1 : locus.end_line])
    noisy = block + "\n   \n"
    assert registry.verify_text_sha256("R-002", noisy) is True


# ── 清单缺失 ────────────────────────────────────────────────────────

def test_missing_manifest_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_registry(tmp_path / "nope.json")


# ── 坐标引用形态 ──────────────────────────────────────────────────

def test_gene_ref_str_shows_hash_when_present():
    """带哈希的引用 str() 要带短前缀（报告里能直接看出锚的是哪一版）。"""
    assert str(GeneRef("R-002", "f6e53199d66e")) == "R-002@f6e53199"


def test_gene_ref_str_without_hash_is_bare_id():
    assert str(GeneRef("R-002")) == "R-002"


def test_locus_text_sha_short_is_8_chars(registry):
    locus = registry.get("R-002")
    assert len(locus.text_sha_short) == 8
    assert locus.text_sha256.startswith(locus.text_sha_short)


def test_ref_for_returns_pinned_ref(registry):
    """ref_for() 返回当前版本的坐标引用。"""
    locus = registry.get("R-002")
    assert registry.ref_for("R-002") == locus.ref()
    assert registry.ref_for("R-002").startswith("R-002@")


def test_resolve_strict_without_hash_accepts_any_version(registry):
    """裸 gene_id（无版本锚）→ 只要求已登记，不校验版本（宽松模式）。"""
    assert registry.resolve_strict("R-002").gene_id == "R-002"


def test_resolve_strict_accepts_longer_hash_prefix(registry):
    """长哈希前缀也算匹配（引用不必恰好 8 位）。"""
    locus = registry.get("R-002")
    assert registry.resolve_strict(f"R-002@{locus.text_sha256}").gene_id == "R-002"


# ── 规范化口径（必须与清单生成器一致）─────────────────────────────

def test_verify_text_sha256_ignores_leading_blank_lines(registry):
    """前导空行不算内容变化（清单生成器同样去首尾空行）。"""
    locus = registry.get("R-002")
    source = (ROOT / ".rules" / "rules.md").read_text(encoding="utf-8")
    lines = source.splitlines()
    block = "\n".join(lines[locus.start_line - 1 : locus.end_line])
    assert registry.verify_text_sha256("R-002", "\n\n\n" + block) is True


def test_verify_text_sha256_ignores_crlf_line_endings(registry):
    """CRLF 与 LF 是同一内容（跨平台哈希必须一致）。"""
    locus = registry.get("R-002")
    source = (ROOT / ".rules" / "rules.md").read_text(encoding="utf-8")
    lines = source.splitlines()
    block = "\n".join(lines[locus.start_line - 1 : locus.end_line])
    assert registry.verify_text_sha256("R-002", block.replace("\n", "\r\n")) is True


def test_verify_text_sha256_unknown_gene_id_raises(registry):
    with pytest.raises(LocusNotFound):
        registry.verify_text_sha256("R-999", "x")


# ── 结构区块 ──────────────────────────────────────────────────────

def test_structural_blocks_are_listed_but_not_counted(registry):
    """结构区块登记但不计 30（口径与清单一致）。"""
    assert len(registry.list_loci()) == 32
    assert len(registry.loci) == 30
    ids = {x.gene_id for x in registry.list_loci()}
    assert "L0-S01" in ids and "L0-S02" in ids
    assert "L0-S01" not in {x.gene_id for x in registry.loci}


def test_find_returns_none_for_unknown_id(registry):
    assert registry.find("R-999") is None
    assert registry.find("R-002") is not None


def test_registry_from_payload_rejects_missing_fields():
    """缺字段必须显式失败（KeyError），不静默补默认值。"""
    with pytest.raises(KeyError):
        registry_from_payload({"loci": [{"id": "R-001"}]})
