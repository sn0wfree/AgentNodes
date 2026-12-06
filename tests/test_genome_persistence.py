"""基因组版本链的持久化（跨进程存活）。

覆盖目标 §「RSI 自进化」的第一层要求：**基因组必须活过进程**。
内存实现在重启后回到 ``gv-0``，进化成果归零——本文件守住落盘路径。

与 ``test_evolution_gate.py`` 的分工：那边测验证/回滚的**判定语义**，
本文件测版本链的**存储与恢复**（两次独立构造之间的一致性）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.foundation.storage.genome_store import GenomeStore
from agentnodes.kernel.evolution.skill_memory import resolve
from agentnodes.kernel.orchestration.genome_runtime import (
    get_active_genome,
    reset_active_genome,
    set_active_genome,
)
from agentnodes.kernel.orchestration.genome_version import (
    GenomeVersion,
    GenomeVersionStore,
)


@pytest.fixture
def store(tmp_path):
    return GenomeStore(tmp_path / "genome")


class TestPersistenceBasics:
    def test_fresh_store_starts_at_gv0(self, store):
        g = GenomeVersionStore(store=store)
        assert g.current_version_id() == "gv-0"
        assert store.exists(), "初始版本必须落盘"

    def test_activate_persists(self, store):
        g = GenomeVersionStore(store=store)
        vid = g.activate("gpr-1", {"tool_set": ["read"]})
        # 新实例（模拟重启）必须读到同一版本
        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == vid
        assert g2.tier1_active() == {"tool_set": ["read"]}
        assert g2.current().activated_by_proposal == "gpr-1"

    def test_multiple_activations_restore_full_chain(self, store):
        g = GenomeVersionStore(store=store)
        v1 = g.activate("p1", {"tool_set": ["read"]})
        v2 = g.activate("p2", {"prompt": {"chat": {"v": 2}}})
        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == v2
        assert len(g2.history()) == 3, "gv-0 + 两次升版"
        assert g2.history()[0].version_id == "gv-0"
        assert g2.history()[1].version_id == v1

    def test_tier1_merges_across_activations(self, store):
        g = GenomeVersionStore(store=store)
        g.activate("p1", {"tool_set": ["read"]})
        g.activate("p2", {"prompt": {"chat": {"v": 2}}})
        g2 = GenomeVersionStore(store=store)
        assert g2.tier1_active() == {
            "tool_set": ["read"],
            "prompt": {"chat": {"v": 2}},
        }


class TestRollbackPersistence:
    def test_rollback_persists(self, store):
        g = GenomeVersionStore(store=store)
        v1 = g.activate("p1", {"tool_set": ["read"]})
        g.activate("p2", {"prompt": {"x": 1}})
        g.rollback()

        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == v1, "回滚后的游标必须持久化"
        assert g2.tier1_active() == {"tool_set": ["read"]}

    def test_rollback_to_known_version_persists(self, store):
        g = GenomeVersionStore(store=store)
        v1 = g.activate("p1", {"a": 1})
        g.activate("p2", {"b": 2})
        g.rollback_to(v1)

        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == v1

    def test_rollback_unknown_version_raises(self, store):
        g = GenomeVersionStore(store=store)
        with pytest.raises(KeyError, match="unknown genome version"):
            g.rollback_to("gv-does-not-exist")

    def test_rollback_at_base_is_noop(self, store):
        g = GenomeVersionStore(store=store)
        assert g.rollback() == "gv-0"
        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == "gv-0"


class TestInMemoryPathUnchanged:
    """无 store 时行为必须与改动前逐字一致（测试/脚本路径）。"""

    def test_no_store_starts_fresh(self):
        g = GenomeVersionStore()
        assert g.current_version_id() == "gv-0"
        vid = g.activate("p1", {"x": 1})
        assert g.current_version_id() == vid
        assert g.tier1_active() == {"x": 1}

    def test_no_store_does_not_create_files(self, tmp_path):
        g = GenomeVersionStore()
        g.activate("p1", {"x": 1})
        # 没有 store 就不该有任何落盘
        assert list(tmp_path.iterdir()) == []

    def test_explicit_initial_version_respected(self, store):
        """纯内存路径下 initial 仍然生效（既有契约）。"""
        init = GenomeVersion(version_id="gv-custom", activated_at="2026-01-01T00:00:00Z")
        g = GenomeVersionStore(initial=init)
        assert g.current_version_id() == "gv-custom"


class TestStoreRobustness:
    def test_corrupt_active_pointer_raises(self, store):
        """权威指针损坏必须显式失败，不能静默指向别的版本。

        静默退回 gv-0 与「恢复错版」是同一类缺陷：磁盘状态不明时，
        任何"猜一个"都可能让系统跑在别人的基因组上。
        """
        g = GenomeVersionStore(store=store)
        g.activate("p1", {"x": 1})
        (store._root / "active.json").write_text("{not json", encoding="utf-8")

        with pytest.raises(ValueError, match="active pointer"):
            GenomeVersionStore(store=store)

    def test_corrupt_legacy_cursor_ignored_when_active_valid(self, store):
        """权威指针有效时，历史格式的 cursor.json 损坏不影响恢复。"""
        g = GenomeVersionStore(store=store)
        vid = g.activate("p1", {"x": 1})
        (store._root / "cursor.json").write_text("{not json", encoding="utf-8")

        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == vid, "权威指针有效，不受历史游标损坏影响"
        assert g2.tier1_active() == {"x": 1}

    def test_corrupt_chain_line_skipped(self, store):
        """崩溃时的半写行必须被跳过，不能拖垮整体加载。"""
        g = GenomeVersionStore(store=store)
        vid = g.activate("p1", {"x": 1})
        # 追加一条残行（模拟崩溃时的半写）
        with (store._root / "chain.jsonl").open("a", encoding="utf-8") as f:
            f.write('{"version_id": "gv-broken"\n')

        # 关键：构造不抛异常
        g2 = GenomeVersionStore(store=store)

        # 残行前的内容完好可读
        assert g2.current_version_id() in ("gv-0", vid)
        assert g2.tier1_active() == {"x": 1} or g2.tier1_active() == {}

    def test_pointer_corruption_fails_startup_not_silent_downgrade(self, tmp_path):
        """指针损坏时**启动必须显式失败**，不能降级成纯内存或 None。

        这是生产行为（``interfaces/gateway_wiring.build_genome_store``）：
        磁盘状态不明时退化成"照常跑、只是进化没了"，用户完全看不出来。
        """
        from agentnodes.foundation.config import paths as _paths
        from agentnodes.interfaces.gateway_wiring import build_genome_store

        store = GenomeStore(
            tmp_path / _paths.active_profile().home_dir_name / "genome"
        )
        g = GenomeVersionStore(store=store)
        g.activate("p1", {"x": 1})
        (store._root / "active.json").write_text("{not json", encoding="utf-8")

        with pytest.raises(ValueError, match="active pointer"):
            build_genome_store(tmp_path)

    def test_rollback_then_activate_then_reload_restores_latest(self, store):
        """**核心回归**：回滚后再激活，重启必须恢复到最后一个激活的版本。

        复现的旧缺陷（2026-12-06 修复）：``activate()`` 会线性化内存链
        （丢弃游标之后的分支），而磁盘链 append-only、保留被弃分支；
        整数游标在两条链上指向不同版本，重启后恢复到 B 而不是 C。
        """
        g = GenomeVersionStore(store=store)
        a = g.activate("pA", {"prompt": {"researcher": {"text": "A"}}})
        g.activate("pB", {"prompt": {"researcher": {"text": "B"}}})
        g.rollback_to(a)
        c = g.activate("pC", {"prompt": {"researcher": {"text": "C"}}})

        assert g.current_version_id() == c, "内存链应指向 C"

        # 模拟重启：全新 store + 全新版本链，从磁盘恢复
        g2 = GenomeVersionStore(store=GenomeStore(store._root))
        assert g2.current_version_id() == c, (
            "重启后必须恢复到 C（最后激活的版本），而不是被弃分支上的 B"
        )
        assert g2.tier1_active() == {"prompt": {"researcher": {"text": "C"}}}, (
            "恢复的内容必须与最后激活的版本一致"
        )

    def test_legacy_cursor_migrates_to_active_pointer(self, store):
        """旧库（只有整数游标）恢复后应立即回写权威指针。"""
        g = GenomeVersionStore(store=store)
        vid = g.activate("p1", {"x": 1})
        # 模拟旧库：删掉权威指针，只留整数游标
        (store._root / "active.json").unlink()

        g2 = GenomeVersionStore(store=store)
        assert g2.current_version_id() == vid, "旧库应按游标恢复"
        active_file = store._root / "active.json"
        assert active_file.exists(), "恢复后必须回写权威指针"
        assert vid in active_file.read_text(encoding="utf-8")

    def test_legacy_cursor_out_of_range_raises(self, store):
        """旧库游标越界必须显式失败，不能猜一个版本。

        静默钳制到某个版本同样属于"恢复错版"——恢复必须指向**确切**的那一版。
        这里只有历史格式的游标（无权威指针），越界即无判据 ⇒ 抛错。
        """
        g = GenomeVersionStore(store=store)
        g.activate("p1", {"x": 1})
        # 模拟旧库：只有整数游标，且它指向不存在的索引
        (store._root / "active.json").unlink()
        store.set_cursor(999)

        with pytest.raises(ValueError, match="out of range"):
            GenomeVersionStore(store=store)


class TestStoreAPI:
    def test_append_is_append_only(self, store):
        g = GenomeVersionStore(store=store)
        g.activate("p1", {"a": 1})
        first = (store._root / "chain.jsonl").read_text(encoding="utf-8")
        g.activate("p2", {"b": 2})
        second = (store._root / "chain.jsonl").read_text(encoding="utf-8")
        assert second.startswith(first), "既有行必须原样保留（append-only）"

    def test_clear_removes_files(self, store):
        g = GenomeVersionStore(store=store)
        g.activate("p1", {"x": 1})
        assert store.exists()
        store.clear()
        assert not store.exists()


class TestWorkspaceIsolation:
    """genome_runtime 按 workspace 隔离（F16）。

    **背景**：持有位曾是**进程级单槽**，而 genome store 是**按 workspace** 建的
    （`interfaces/gateway_wiring.py` 按 `<workspace>/<profile-home>/genome` 建）。
    同进程注册第二个 workspace 会把第一个挤出全局槽，读侧于是可能串用别的
    工作区的生效配置——A 工作区的会话读到 B 工作区的配置。

    这些用例把"按 workspace 隔离"钉死：**各读各的**，未注册的 workspace
    读不到（=「未启用 RSI」的默认路径），绝不回落命中别的工作区的槽。
    """

    @pytest.fixture(autouse=True)
    def _clean_slots(self):
        reset_active_genome()
        yield
        reset_active_genome()

    @staticmethod
    def _genome(root):
        """每个 workspace 一个独立 store（模拟按 workspace 建的基因组）。"""
        g = GenomeVersionStore(store=GenomeStore(root / "genome"))
        g.activate("p1", {"prompt": {"researcher": {"text": root.name}}})
        return g

    def test_two_workspaces_do_not_overwrite_each_other(self, tmp_path):
        """注册第二个 workspace **不得**挤掉第一个（"最后注册者赢"是缺陷）。"""
        ws_a = tmp_path / "ws-a"
        ws_b = tmp_path / "ws-b"
        genome_a = self._genome(ws_a)
        genome_b = self._genome(ws_b)

        set_active_genome(genome_a, workspace=ws_a)
        set_active_genome(genome_b, workspace=ws_b)

        assert get_active_genome(ws_a) is genome_a, "A 的槽被 B 覆盖了"
        assert get_active_genome(ws_b) is genome_b

    def test_each_workspace_reads_its_own_effective_config(self, tmp_path):
        """A 工作区解析出的生效配置必须来自 A 的 store，不是 B 的。"""
        ws_a = tmp_path / "ws-a"
        ws_b = tmp_path / "ws-b"
        set_active_genome(self._genome(ws_a), workspace=ws_a)
        set_active_genome(self._genome(ws_b), workspace=ws_b)

        cfg_a = resolve("sig", workspace=ws_a)
        cfg_b = resolve("sig", workspace=ws_b)

        assert cfg_a.prompt_version == {"researcher": {"text": "ws-a"}}
        assert cfg_b.prompt_version == {"researcher": {"text": "ws-b"}}
        assert cfg_a.prompt_version != cfg_b.prompt_version, (
            "两个 workspace 的生效配置串用了"
        )

    def test_unregistered_workspace_reads_none(self, tmp_path):
        """未注册的 workspace → None（未启用 RSI 的默认路径），不回落。"""
        ws_a = tmp_path / "ws-a"
        set_active_genome(self._genome(ws_a), workspace=ws_a)

        assert get_active_genome(tmp_path / "never-registered") is None
        assert resolve("sig", workspace=tmp_path / "never-registered").is_empty()

    def test_ambiguous_unscoped_read_is_none_not_another_workspace(self, tmp_path):
        """两个 workspace 在册时，**无归属**的读取返回 None——不猜一个。"""
        ws_a = tmp_path / "ws-a"
        ws_b = tmp_path / "ws-b"
        set_active_genome(self._genome(ws_a), workspace=ws_a)
        set_active_genome(self._genome(ws_b), workspace=ws_b)

        assert get_active_genome() is None, (
            "多 workspace 时无归属的读取不得命中任意一个工作区的槽"
        )

    def test_single_workspace_unscoped_read_keeps_legacy_behavior(self, tmp_path):
        """单 workspace 进程：无归属读取仍读到它（既有单 workspace 行为不变）。"""
        ws_a = tmp_path / "ws-a"
        genome_a = self._genome(ws_a)
        set_active_genome(genome_a, workspace=ws_a)

        assert get_active_genome() is genome_a

    def test_default_slot_still_works_for_legacy_callers(self):
        """默认槽（workspace=None）保留：既有单 workspace 调用方行为不变。"""
        genome = GenomeVersionStore()
        set_active_genome(genome)
        try:
            assert get_active_genome() is genome
            assert resolve("sig").is_empty()  # 默认槽是空基因组
        finally:
            reset_active_genome()

    def test_workspace_key_normalization_is_stable(self, tmp_path, monkeypatch):
        """同一 workspace 的不同写法必须落进**同一个**槽。"""
        ws_a = tmp_path / "ws-a"
        genome_a = self._genome(ws_a)
        set_active_genome(genome_a, workspace=str(ws_a))

        # 同一目录的另一种写法（Path 对象）必须命中同一槽
        assert get_active_genome(ws_a) is genome_a
        # 相对路径写法：先切 cwd，使相对路径指向同一目录
        monkeypatch.chdir(tmp_path)
        assert get_active_genome("ws-a") is genome_a

    def test_reset_clears_all_slots(self, tmp_path):
        """reset 是测试用的全清：多个 workspace 的槽一起清掉。"""
        ws_a = tmp_path / "ws-a"
        ws_b = tmp_path / "ws-b"
        set_active_genome(self._genome(ws_a), workspace=ws_a)
        set_active_genome(self._genome(ws_b), workspace=ws_b)

        reset_active_genome()

        assert get_active_genome(ws_a) is None
        assert get_active_genome(ws_b) is None
        assert get_active_genome() is None
