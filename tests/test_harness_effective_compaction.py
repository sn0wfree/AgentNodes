"""3a —— 生效 CompactConfig 的**单一产出点**与提案字段白名单。

覆盖两条此前各走各路的契约：

1. **两套值消失**：chat 路径此前直取 ``LLMConfig.compact_config``（不查基因域
   覆盖），gateway 路径才 ``apply_compaction_overrides`` ⇒ 同一个 agent 可能拿到
   两套生效值。现在覆盖统一由 ``AgentLoop`` 装配期的唯一产出点施加
   （H1 起：``kernel/agent/factory/harness_resolver.py::assemble``；loop 侧只消费它）。

2. **提案字段必须真实生效**（L-5）：``compaction`` 提案里写未知字段或
   运行期被忽略的 DEPRECATED 字段，此前会被消费方**静默丢弃**——提案激活、
   进版本链，运行期一个字节都不变（白改且无信号）。现在提案层显式拒绝。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.llm import LLMConfig
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.factory import harness_resolver
from agentnodes.kernel.agent.loop.core import AgentLoop
from agentnodes.kernel.agent.prompt.builder import PromptBuilderFactory
from agentnodes.kernel.evolution.genome_proposals import (
    ChangeShapeError,
    GenomeProposal,
    TierViolation,
)


@dataclass
class _FakeHarness:
    """最小 HarnessConfig 替身（只填 3a 用得到的字段）。"""

    prompt_version: dict[str, Any] = field(default_factory=dict)
    tool_set: frozenset[str] | None = None
    skill_set: frozenset[str] | None = None
    compaction_config: dict[str, Any] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return not (
            self.prompt_version or self.tool_set or self.skill_set
            or self.compaction_config
        )


def _patch_harness(monkeypatch: pytest.MonkeyPatch, cfg: _FakeHarness) -> list[str]:
    """把 harness_resolver.resolve_harness 换成固定结果，并记录调用签名。"""
    seen: list[str] = []

    def _fake(task_signature: str, *, workspace: Any | None = None) -> _FakeHarness:
        seen.append(task_signature)
        return cfg

    monkeypatch.setattr(harness_resolver, "resolve_harness", _fake)
    return seen


def _build_loop(workspace: Path, *, compact_config: Any = None) -> AgentLoop:
    return AgentLoop(
        stream_mode=False,
        config=LLMConfig(api_key="sk-test"),
        registry=build_default_registry(),
        workspace=workspace,
        task_signature="sig-3a",
        compact_config=compact_config,
    )


# ── 1. 生效值的单一产出点 ──────────────────────────────────────────────


class TestEffectiveCompactConfig:
    def test_chat_path_applies_harness_override(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """chat 路径（不显式给 compact_config）也必须吃到基因域覆盖。"""
        _patch_harness(
            monkeypatch, _FakeHarness(compaction_config={"tail_turns": 4})
        )
        loop = _build_loop(tmp_path)
        assert loop.cc.tail_turns == 4

    def test_gateway_path_yields_same_effective_value(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """gateway 路径（显式给基线）与 chat 路径取到**同一份**生效值。"""
        _patch_harness(
            monkeypatch, _FakeHarness(compaction_config={"tail_turns": 4})
        )
        chat_loop = _build_loop(tmp_path)
        gateway_loop = _build_loop(tmp_path, compact_config=CompactConfig())
        assert chat_loop.cc.tail_turns == gateway_loop.cc.tail_turns == 4

    def test_no_harness_leaves_baseline_untouched(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """未启用 RSI（空配置）⇒ 生效值 = 基线，零语义变化。"""
        _patch_harness(monkeypatch, _FakeHarness())
        loop = _build_loop(tmp_path)
        assert loop.cc == CompactConfig()

    def test_empty_signature_skips_resolution(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """空签名 = 不走基因域 ⇒ 一次解析都不该发生。"""
        seen = _patch_harness(
            monkeypatch, _FakeHarness(compaction_config={"tail_turns": 1})
        )
        loop = AgentLoop(
            stream_mode=False,
            config=LLMConfig(api_key="sk-test"),
            registry=build_default_registry(),
            workspace=tmp_path,
        )
        assert loop.cc == CompactConfig()
        assert seen == []


# ── 2. 提案字段白名单（L-5）────────────────────────────────────────────


class TestCompactionProposalValidation:
    def test_unknown_field_is_rejected(self) -> None:
        """``threshold`` 不是 CompactConfig 字段 —— 此前被静默丢弃（白改）。"""
        with pytest.raises(ChangeShapeError) as exc:
            GenomeProposal.new("compaction", {"threshold": 0.8})
        assert "unknown fields" in str(exc.value)

    def test_runtime_ignored_field_is_rejected(self) -> None:
        """``collapse_keep_recent`` 已 DEPRECATED，运行期忽略 —— 同样等于白改。"""
        with pytest.raises(ChangeShapeError) as exc:
            GenomeProposal.new("compaction", {"collapse_keep_recent": 8})
        assert "runtime-ignored" in str(exc.value)

    @pytest.mark.parametrize(
        "field",
        [
            "enable_incremental_summary",
            "harness_task_signature",
        ],
    )
    def test_field_without_runtime_consumer_is_rejected(self, field: str) -> None:
        """这些字段**没有运行期消费点** ⇒ 提案它们同样是白改，必须显式拒绝。"""
        with pytest.raises(ChangeShapeError) as exc:
            GenomeProposal.new("compaction", {field: 1})
        assert "runtime-ignored" in str(exc.value)

    @pytest.mark.parametrize(
        "field",
        [
            "serialize_tool_max_chars",
            "goal_evidence_truncate_chars",
        ],
    )
    def test_wired_but_non_behavior_axis_field_is_rejected(self, field: str) -> None:
        """这两个字段 2026-12-08 已接线（有运行期消费点）⇒ 不再是 runtime-ignored。

        它们属资源/预算/测量轴 ⇒ 提案面仍不收，但拒绝理由是「非行为轴」，
        不是「写了没人读」—— 两者都拒绝、理由不同，别混为一谈。
        """
        with pytest.raises(ChangeShapeError) as exc:
            GenomeProposal.new("compaction", {field: 1})
        message = str(exc.value)
        assert "non-proposable" in message
        assert "runtime-ignored" not in message

    def test_behavior_axis_field_is_accepted(self) -> None:
        """行为轴字段（改「agent 记得什么」）照常受理。"""
        p = GenomeProposal.new("compaction", {"tail_turns": 3})
        assert p.target_component == "compaction"

    @pytest.mark.parametrize(
        "field",
        [
            "threshold_tokens",
            "compaction_buffer_tokens",
            "fallback_threshold_tokens",
            "summary_output_tokens",
            "llm_summarize_ratio",
            "overflow_ratio",
            "chars_per_token",
            "l4_min_messages",
            "enabled",
            "keep_all_compactions_in_history",
        ],
    )
    def test_resource_axis_field_is_rejected(self, field: str) -> None:
        """资源/预算/测量/护栏轴归 Agent 运行侧 —— 提案面不收（与 Tier 0 budget 同族）。"""
        with pytest.raises(ChangeShapeError) as exc:
            GenomeProposal.new("compaction", {field: 1})
        assert "non-proposable" in str(exc.value)

    def test_graph_shape_no_longer_proposable(self) -> None:
        """graph_shape 移出可提案面（2026-12-07 裁决）：全仓无代码读 tier1["graph_shape"]。"""
        with pytest.raises(TierViolation):
            GenomeProposal.new("graph_shape", {"nodes": []})


# ── 3. 装配期只解析一次 ────────────────────────────────────────────────


class TestSingleResolutionPerAssembly:
    def test_prompt_builder_resolves_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """prompt 覆盖与 skill 块共用同一份解析结果 ⇒ 一次装配只解析一次。"""
        seen = _patch_harness(monkeypatch, _FakeHarness())
        PromptBuilderFactory.get_for_signature("researcher", "sig-3a")
        assert len(seen) == 1
