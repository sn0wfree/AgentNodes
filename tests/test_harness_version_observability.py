"""H2：生效基因版本可观测（2026-12-08）。

契约 G-1 第 6 款：生效边界 = 装配边界。热更新的前提是**可观测**——
回答不了「这次跑的是哪一版基因」，热更新就等于不可归因。

本文件锁四条：

1. 有版本链 ⇒ ``version_id`` 取自 ``source.current_version_id()``；
2. 未启用 RSI（source 为 None）⇒ ``version_id == ""``（没有版本可指）；
3. ``source`` 不提供版本 / 取版本抛错 ⇒ 降级空串，**不影响装配**；
4. ``version_id`` **不参与** ``is_empty()``——否则空配置会变成非空，
   直接破坏 G-1 第 4 条的降级语义。

设计：``docs/design/foundation-param-layers-20261207.md`` §11.3.1
"""

from __future__ import annotations

from typing import Any

from agentnodes.kernel.evolution.skill_memory import (
    EffectiveHarnessConfig,
    resolve,
)

SIG = "sig-h2"


class _FakeSource:
    """最小 tier1 提供者；``version`` 为 None 表示不提供版本号。"""

    def __init__(self, tier1: dict[str, Any] | None = None, version: str | None = "gv-test") -> None:
        self._tier1 = tier1 or {}
        self._version = version

    def tier1_active(self) -> dict[str, Any]:
        return self._tier1

    def current_version_id(self) -> str:
        assert self._version is not None
        return self._version


class _BareSource:
    """只有 ``tier1_active()``，不提供版本号（模拟老替身）。"""

    def tier1_active(self) -> dict[str, Any]:
        return {"compaction": {"tail_turns": 3}}


class _BrokenVersionSource(_FakeSource):
    def current_version_id(self) -> str:
        raise RuntimeError("version store unavailable")


# ── 1. 正常路径 ───────────────────────────────────────────────────


class TestVersionIdIsObservable:
    def test_version_id_comes_from_source(self):
        cfg = resolve(SIG, source=_FakeSource({"compaction": {"tail_turns": 3}}, "gv-abc123"))
        assert cfg.version_id == "gv-abc123"
        assert cfg.compaction_config == {"tail_turns": 3}

    def test_real_genome_store_exposes_current_version_id(self):
        """鸭子类型契约：真实版本链必须有 ``current_version_id()``。

        resolver 用 ``getattr`` 取它、**没有**写进 Protocol。若哪天改名，
        version_id 会静默变空串——这条断言就是那个静默的哨兵。
        """
        from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore

        assert callable(getattr(GenomeVersionStore, "current_version_id", None))


# ── 2. 未启用 / 取不到 ───────────────────────────────────────────


class TestVersionIdDegrades:
    def test_disabled_rsi_has_no_version(self, monkeypatch):
        """未启用 RSI ⇒ 没有版本可指，空串 + 空配置。

        **不能传 ``source=None`` 来模拟"未启用"**：None 的语义是「自动取进程内
        登记的版本链」（``_default_source``），全量并行跑时别的用例可能已登记
        genome ⇒ 取到非空版本。要测降级分支必须把默认源也置空。
        """
        from agentnodes.kernel.evolution import skill_memory

        monkeypatch.setattr(skill_memory, "_default_source", lambda workspace=None: None)
        cfg = resolve(SIG, source=None)
        assert cfg.version_id == ""
        assert cfg.is_empty() is True

    def test_source_without_version_getter_yields_empty_string(self):
        cfg = resolve(SIG, source=_BareSource())
        assert cfg.version_id == ""
        # 其余字段照常解析——观测缺失不该影响生效值
        assert cfg.compaction_config == {"tail_turns": 3}

    def test_version_lookup_failure_does_not_break_assembly(self):
        """取版本抛错只影响观测，装配照常（G-1 第 4 条）。"""
        cfg = resolve(SIG, source=_BrokenVersionSource({"compaction": {"tail_turns": 2}}))
        assert cfg.version_id == ""
        assert cfg.compaction_config == {"tail_turns": 2}


# ── 3. 不污染 is_empty ───────────────────────────────────────────


class TestVersionIdDoesNotAffectIsEmpty:
    def test_version_only_config_is_still_empty(self):
        """只有 version_id 的配置必须判为空——否则降级语义被破坏。"""
        cfg = EffectiveHarnessConfig(task_signature=SIG, version_id="gv-xyz")
        assert cfg.is_empty() is True

    def test_payload_makes_it_non_empty(self):
        cfg = EffectiveHarnessConfig(
            task_signature=SIG, compaction_config={"tail_turns": 3}, version_id="gv-xyz"
        )
        assert cfg.is_empty() is False

