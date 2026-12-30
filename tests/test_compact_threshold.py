"""Tests for _resolve_threshold_tokens — new 2026-12-29 trigger formula.

l4_threshold = llm_summarize_ratio × (window − expected_output)
expected_output = clamp(1.5 × peak(last 3 turns actual新增), 4000, max_output)
"""
from __future__ import annotations

from agentnodes.kernel.agent.compact.core import (
    CompactConfig,
    _resolve_threshold_tokens,
    resolve_expected_output_tokens,
)


class TestResolveThresholdExplicit:
    """When config.threshold_tokens is set, return it as-is."""

    def test_explicit_1000(self):
        cfg = CompactConfig(threshold_tokens=1000)
        assert _resolve_threshold_tokens(cfg, 1_000_000, 128_000) == 1000

    def test_explicit_zero(self):
        """threshold_tokens=0 is a sentinel meaning 'force all layers'."""
        cfg = CompactConfig(threshold_tokens=0)
        assert _resolve_threshold_tokens(cfg, 1_000_000, 128_000) == 0

    def test_explicit_negative(self):
        """Even negative is returned as-is — caller's responsibility."""
        cfg = CompactConfig(threshold_tokens=-500)
        assert _resolve_threshold_tokens(cfg, 1_000_000, 128_000) == -500


class TestExpectedOutput:
    def test_no_history_uses_4000_floor(self):
        assert resolve_expected_output_tokens(None, 128_000) == 4_000
        assert resolve_expected_output_tokens([], 128_000) == 4_000

    def test_peak_times_1_5(self):
        assert resolve_expected_output_tokens([1_000, 5_000, 2_000], 128_000) == 7_500

    def test_clamped_to_model_max_output(self):
        assert resolve_expected_output_tokens([100_000], 30_000) == 30_000

    def test_min_floor_applies_after_factor(self):
        assert resolve_expected_output_tokens([100], 128_000) == 4_000


class TestResolveThresholdDerived:
    """Derived final L4 trigger = ratio × (window - expected_output)."""

    def test_1m_context_128k_output(self):
        cfg = CompactConfig()
        # default recent -> expected=4000; 0.95 * 996000 = 946200
        assert _resolve_threshold_tokens(cfg, 1_000_000, 128_000) == 946_200

    def test_1m_context_no_output(self):
        cfg = CompactConfig()
        assert _resolve_threshold_tokens(cfg, 1_000_000, None) == 946_200

    def test_200k_context_16k_output(self):
        cfg = CompactConfig()
        assert _resolve_threshold_tokens(cfg, 200_000, 16_000) == 186_200

    def test_200k_context_64k_output(self):
        # max_output no longer reserved in full; only expected_output(4000)
        cfg = CompactConfig()
        assert _resolve_threshold_tokens(cfg, 200_000, 64_000) == 186_200

    def test_buffer_no_longer_affects_trigger(self):
        cfg = CompactConfig(compaction_buffer_tokens=100_000)
        assert _resolve_threshold_tokens(cfg, 200_000, 10_000) == 186_200

    def test_recent_three_turns_drive_expected_output(self):
        cfg = CompactConfig()
        # peak 5000 -> expected 7500; 0.95 * 192500 = 182875
        assert _resolve_threshold_tokens(
            cfg, 200_000, 30_000, recent_turn_tokens=[1000, 5000, 2000],
        ) == 182_875

    def test_expected_output_clamped_by_model_max_output(self):
        cfg = CompactConfig()
        # peak 100000 -> 150000 clamped to max_output 30000; 0.95*170000=161500
        assert _resolve_threshold_tokens(
            cfg, 200_000, 30_000, recent_turn_tokens=[100_000],
        ) == 161_500

    def test_ratio_is_configurable(self):
        cfg = CompactConfig(llm_summarize_ratio=0.5)
        assert _resolve_threshold_tokens(cfg, 200_000, 30_000) == 98_000

    def test_unknown_context_returns_fallback(self):
        cfg = CompactConfig()
        assert _resolve_threshold_tokens(cfg, None, None) == 8_000
        assert _resolve_threshold_tokens(cfg, 0, None) == 8_000

    def test_tiny_window_floors_to_one(self):
        cfg = CompactConfig()
        assert _resolve_threshold_tokens(cfg, 100, 5_000) == 1


class TestResolveThresholdCombinations:
    def test_explicit_overrides_derived(self):
        cfg = CompactConfig(threshold_tokens=50_000)
        assert _resolve_threshold_tokens(cfg, 1_000_000, 128_000) == 50_000

    def test_only_model_context_no_output(self):
        cfg = CompactConfig()
        assert _resolve_threshold_tokens(cfg, 500_000, None) == 471_200
