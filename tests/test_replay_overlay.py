"""D7-3：replay 候选走 overlay，不写生产版本链。"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.foundation.storage.genome_store import GenomeStore
from agentnodes.interfaces.rsi_wiring import _make_applier
from agentnodes.kernel.evolution.genome_proposals import GenomeProposal
from agentnodes.kernel.evolution.skill_memory import resolve
from agentnodes.kernel.orchestration.genome_runtime import (
    get_active_genome,
    reset_active_genome,
    set_active_genome,
)
from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore


def _base(tmp_path: Path) -> tuple[GenomeVersionStore, GenomeStore]:
    store = GenomeStore(tmp_path / "genome")
    genome = GenomeVersionStore(store=store)
    genome.activate("base", {"prompt": {"researcher": {"text": "BASE"}}})
    return genome, store


def test_overlay_makes_candidate_visible_and_restores(tmp_path: Path):
    genome, store = _base(tmp_path)
    set_active_genome(genome)
    try:
        before_chain = store.load_chain()
        before_bytes = (tmp_path / "genome" / "chain.jsonl").read_bytes()
        proposal = GenomeProposal.new(
            "prompt", {"researcher": {"text": "CANDIDATE"}}
        )
        undo = _make_applier(SimpleNamespace(genome=genome))(proposal)
        assert undo is not None

        cfg = resolve("sig")
        assert cfg.prompt_version == {"researcher": {"text": "CANDIDATE"}}
        assert store.load_chain() == before_chain, "replay 不得写生产链"
        assert (tmp_path / "genome" / "chain.jsonl").read_bytes() == before_bytes

        undo()
        cfg = resolve("sig")
        assert cfg.prompt_version == {"researcher": {"text": "BASE"}}
        assert get_active_genome() is genome
        assert store.load_chain() == before_chain
    finally:
        reset_active_genome()


def test_overlay_undo_restores_none(tmp_path: Path):
    genome, _ = _base(tmp_path)
    reset_active_genome()
    proposal = GenomeProposal.new("prompt", {"researcher": {"text": "X"}})
    undo = _make_applier(SimpleNamespace(genome=genome))(proposal)
    assert undo is not None
    assert get_active_genome() is not None
    undo()
    assert get_active_genome() is None


def test_no_genome_returns_none():
    applier = _make_applier(SimpleNamespace(genome=None))
    assert applier(GenomeProposal.new("prompt", {"r": {"text": "x"}})) is None
