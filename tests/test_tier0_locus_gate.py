"""Tier 0 真闸：治理 locus 不是提案靶面（2026-12-13）。

上游依据：`docs/design/tier0-vs-30-loci-gap-20261210.md` §4 P0-1 / P0-2
（映射表 + 真闸）；施工方案 `docs/design/tier0-locus-gate-20261213.md`。

**注入法（R-019）**：本文件的价值不在「当前 0 违规」，而在两条注入：

- **注入 A**：把 manifest 里某条 locus 的 `tier` 改成 `mutable` → 提案**仍被拒**
  （拒绝不靠标签；且有正向断言证明标签确实变了）。
- **注入 B**：把映射表里某条 locus 的归属改成一个 Tier 1 组件 → 提案**进入 gate**
  （闸是数据驱动的，可以开，不是写死的「一律拒绝」）。

**断言必须有正向前提（R-009）**：每条「应当被拒」的断言旁边都有
「确实触发了目标行为」的断言，不靠对照物。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.evolution import locus_registry as locus_registry_module
from agentnodes.kernel.evolution.genome_proposals import (
    TIER1_COMPONENTS,
    GenomeProposal,
    ProposalStatus,
    TierViolation,
)
from agentnodes.kernel.evolution.holdout import HoldoutSet
from agentnodes.kernel.evolution.locus_registry import load_registry
from agentnodes.kernel.evolution.locus_targets import (
    FROZEN_TARGET,
    LOCUS_TARGET_COMPONENT,
    is_frozen_locus,
    is_locus_id,
    locus_target_component,
    missing_target_mappings,
    resolve_locus_component,
)
from agentnodes.kernel.evolution.validation_gate import ValidationGate
from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore

ROOT = Path(__file__).resolve().parents[1]
#: 清单 JSON 的唯一副本（随包分发，运行期数据）。
MANIFEST = (
    ROOT / "src" / "agentnodes" / "kernel" / "evolution"
    / "gene-locus-manifest-20261206.json"
)


# ── 测试替身（与 tests/test_evolution_gate.py 同形态）────────────────


class _Emitter:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def __call__(self, kind, data):
        self.events.append((kind, data))


def _holdout() -> HoldoutSet:
    return HoldoutSet(trajectories=(), seed=42, task_signature="sig")


def _gate(metric_fn=lambda: 1.0, baseline: float = 1.0) -> ValidationGate:
    """held-in / held-out 两侧同读数 ⇒ 两侧判定一致（只测闸的判定机制）。"""
    last: dict[str, float] = {}

    def _heldin(proposal, holdout):
        value = float(metric_fn())
        last["metric"] = value
        return value

    return ValidationGate(
        genome=GenomeVersionStore(),
        emit=_Emitter(),
        replay=_heldin,
        baseline_metric=lambda: baseline,
        heldout_replay=lambda proposal, holdout: last.get("metric", baseline),
        heldout_baseline=lambda: baseline,
    )


def _prompt_change(text: str = "v2") -> dict:
    return {"researcher": {"text": str(text)}}


# ── P0-1：映射表覆盖（30 条 locus 全部有归属、无孤儿）──────────────


class TestLocusMappingCoverage:
    def test_manifest_has_30_loci_plus_2_structural_blocks(self):
        """**正向前提**：清单本身的口径没变（30 + 2），否则覆盖断言无意义。"""
        registry = load_registry(MANIFEST)
        assert len(registry.loci) == 30
        assert len(registry.structural_blocks) == 2

    def test_every_registered_locus_has_a_target(self):
        """30 个 locus + 2 个结构块全部有归属。"""
        registry = load_registry(MANIFEST)
        registered = {x.gene_id for x in registry.list_loci()}
        assert len(registered) == 32
        assert missing_target_mappings(registered) == ()
        for gene_id in registered:
            assert locus_target_component(gene_id) is not None

    def test_mapping_has_no_orphan_entries(self):
        """映射表不得有清单之外的条目（幽灵条目）。"""
        registry = load_registry(MANIFEST)
        registered = {x.gene_id for x in registry.list_loci()}
        assert set(LOCUS_TARGET_COMPONENT) - registered == set()

    def test_targets_are_frozen_or_a_tier1_component(self):
        """归属值只能是 frozen 或四个 Tier 1 组件（不新增第五个组件名）。"""
        for gene_id, target in LOCUS_TARGET_COMPONENT.items():
            assert target == FROZEN_TARGET or target in TIER1_COMPONENTS, gene_id

    def test_all_governance_loci_are_frozen(self):
        """30 条治理文本逐条归类结果：全部 frozen（见施工方案 §3 的内容域对照）。"""
        registry = load_registry(MANIFEST)
        for locus in registry.loci:
            assert is_frozen_locus(locus.gene_id), locus.gene_id
            assert resolve_locus_component(locus.gene_id) is None

    def test_unmapped_locus_is_detected(self):
        """**注入法**：清单新增一条未映射的 locus → 判据必须报出来。

        没有这条，「无孤儿」只是当前恰好成立（空集合通过）。
        """
        registry = load_registry(MANIFEST)
        registered = {x.gene_id for x in registry.list_loci()}
        assert missing_target_mappings(registered | {"R-021"}) == ("R-021",)


# ── P0-2：真闸（stable locus 一律以 TierViolation 拒绝）────────────


class TestStableLocusRejected:
    @pytest.mark.parametrize("gene_id", sorted(LOCUS_TARGET_COMPONENT))
    def test_proposal_to_locus_is_rejected(self, gene_id):
        """对任一 stable locus 提提案 → 构造期拒绝，且信息说明它不是提案靶面。"""
        with pytest.raises(TierViolation) as exc:
            GenomeProposal.new(gene_id, _prompt_change())
        message = str(exc.value)
        assert "is not a proposal target" in message
        assert gene_id in message

    def test_rejection_differs_from_unknown_component(self):
        """拒绝 locus ≠ 拒绝未知组件：两者的信息量不同，不能混同。"""
        with pytest.raises(TierViolation) as exc:
            GenomeProposal.new("R-002", _prompt_change())
        assert "is not a proposal target" in str(exc.value)

        with pytest.raises(TierViolation) as exc:
            GenomeProposal.new("made_up_component", {})
        assert "unknown target_component" in str(exc.value)

    def test_tier1_proposals_still_work(self):
        """**正向前提（R-009）**：闸没把正常提案一起拒掉。"""
        valid = {
            "prompt": _prompt_change(),
            "skill": ["skill-x"],
            "tool_set": {"tools": ["read"]},
            "compaction": {"tail_turns": 3},
        }
        for comp in TIER1_COMPONENTS:
            proposal = GenomeProposal.new(comp, valid[comp])
            assert proposal.target_component == comp
            assert proposal.status is ProposalStatus.DRAFT

    def test_gate_rejects_wild_locus_object(self):
        """绕过 new() 的野生对象，gate 仍必须拒（第二道闸）。"""
        wild = GenomeProposal(
            proposal_id="gpr-wild",
            target_component="R-002",
            change=_prompt_change(),
        )
        out = _gate().validate(wild, _holdout())
        assert out.status is ProposalStatus.REJECTED
        assert "is not a proposal target" in (out.rejection_reason or "")
        assert out.rejection_reason is not None


# ── 注入 A：拒绝不靠 manifest 的 tier 标签 ──────────────────────────


class TestRejectionDoesNotDependOnTierLabel:
    def test_mutated_tier_label_still_rejected(self, tmp_path, monkeypatch):
        """**注入 A**：manifest 里 R-002 的 tier 改成 mutable → 提案**仍被拒**。

        三步断言，缺一不可：
        1. 标签真的变了（注入生效，否则测的是没发生的事）；
        2. 标签变了，提案**仍被拒**（拒绝不靠标签）；
        3. 拒绝信息仍指向「不是提案靶面」。
        """
        raw = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for entry in raw["loci"]:
            if entry["id"] == "R-002":
                entry["tier"] = "mutable"
        mutated = tmp_path / "gene-locus-manifest-mutated.json"
        mutated.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        # 让「默认清单路径」指向被改过的清单：万一有代码读它，读到的
        # 就是 mutable 那份（否则注入只是改了 tmp 里的一个无关文件）。
        monkeypatch.setattr(
            locus_registry_module, "default_manifest_path", lambda: mutated
        )

        registry = load_registry()
        assert registry.get("R-002").tier == "mutable", "注入失败：标签没变"

        with pytest.raises(TierViolation) as exc:
            GenomeProposal.new("R-002", _prompt_change())
        message = str(exc.value)
        assert "is not a proposal target" in message
        assert "R-002" in message

    def test_mutated_label_does_not_open_the_gate(self, tmp_path, monkeypatch):
        """**注入 A（续）**：标签改成 mutable 也不能放行——闸不读标签。"""
        raw = json.loads(MANIFEST.read_text(encoding="utf-8"))
        for entry in raw["loci"]:
            if entry["id"] == "L0-P09":
                entry["tier"] = "mutable"
        mutated = tmp_path / "manifest2.json"
        mutated.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        monkeypatch.setattr(
            locus_registry_module, "default_manifest_path", lambda: mutated
        )
        assert load_registry().get("L0-P09").tier == "mutable"

        with pytest.raises(TierViolation) as exc:
            GenomeProposal.new("L0-P09", _prompt_change())
        assert "is not a proposal target" in str(exc.value)


# ── 注入 B：闸可开（映射表是数据，不是写死的拒绝）──────────────────


class TestGateCanBeOpened:
    def test_opened_locus_enters_the_gate(self, monkeypatch):
        """**注入 B**：映射表放行一条 → 提案不再被构造期拒绝，进入 gate。"""
        monkeypatch.setitem(LOCUS_TARGET_COMPONENT, "R-002", "prompt")
        assert resolve_locus_component("R-002") == "prompt"
        assert is_frozen_locus("R-002") is False

        proposal = GenomeProposal.new("R-002", _prompt_change())
        assert proposal.target_component == "prompt", "归一后应按该组件提案"

        out = _gate().validate(proposal, _holdout())
        assert out.status is ProposalStatus.PENDING_REVIEW

    def test_opened_locus_wild_object_is_normalised(self, monkeypatch):
        """野生对象走同一归一路径（否则 activate 会写进脏键）。"""
        monkeypatch.setitem(LOCUS_TARGET_COMPONENT, "R-002", "prompt")
        wild = GenomeProposal(
            proposal_id="gpr-wild",
            target_component="R-002",
            change=_prompt_change(),
        )
        out = _gate().validate(wild, _holdout())
        assert out.status is ProposalStatus.PENDING_REVIEW
        assert out.target_component == "prompt"

    def test_unknown_mapping_value_is_rejected(self, monkeypatch):
        """映射表被改成非法组件名 → 拒绝（fail-closed），不静默放行。"""
        monkeypatch.setitem(LOCUS_TARGET_COMPONENT, "R-002", "not_a_component")
        with pytest.raises(TierViolation) as exc:
            GenomeProposal.new("R-002", _prompt_change())
        assert "maps to unknown component" in str(exc.value)

    def test_locus_id_helpers(self):
        """判定 API 的边界：未登记 ≠ 冻结。"""
        assert is_locus_id("R-002") is True
        assert is_locus_id("made_up_component") is False
        assert is_frozen_locus("R-002") is True
        assert is_frozen_locus("made_up_component") is False
        assert locus_target_component("made_up_component") is None
        assert resolve_locus_component("made_up_component") is None
