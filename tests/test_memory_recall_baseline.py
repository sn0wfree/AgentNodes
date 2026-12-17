# -*- coding: utf-8 -*-
"""记忆召回基线的回归测试（阶段 4 批 B）。

**断言的是绝对值**：本文件把批 B 在提交 30a81c0a（detached worktree）里
量到的基线数字逐字钉住——precision@1 / precision@3 / recall@3，以及每条
查询的完整命中顺序。后续改动（批 C 的过滤链、加语义召回）一旦动了关键词
召回的行为，这里会直接红。

**为什么敢钉这么死**：期望命中集是人工标注写在语料里的（不是事后凑的），
检索路径是库自己的实现（``PersistentMemory._find_keyword``），基线锚定
在具体提交上——三个条件同时成立，数字才可复核。

若某次改动确实要改召回行为：**先人工复核，再决定是否重新锚定基线**，
不要直接把断言改成「大于 0」。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

import pytest

from agentnodes.kernel.memory import persistent as persistent_module

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    """按 scripts/ 下的工具加载脚本模块（沿用 tests/test_scripts_arch.py 的写法）。"""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    # 必须先登记 sys.modules 再 exec_module：模块级 @dataclass 在装饰期会
    # 通过 sys.modules[cls.__module__] 反查模块命名空间。
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def baseline():
    """跑一遍基线测量，返回 (脚本模块, 逐条结果, 总体统计)。"""
    mod = _load("eval_memory_recall_baseline")
    results, stats = mod.run()
    return mod, results, stats


# ── 语料形状 ────────────────────────────────────────────────────────────────


class TestCorpusShape:
    def test_entry_and_query_counts(self, baseline):
        mod, _, _ = baseline
        assert len(mod.CORPUS_ENTRIES) == 12
        assert len(mod.CORPUS_QUERIES) == 8

    def test_covers_all_four_memory_types(self, baseline):
        mod, _, _ = baseline
        assert sorted({e.memory_type for e in mod.CORPUS_ENTRIES}) == [
            "feedback",
            "project",
            "reference",
            "user",
        ]

    def test_has_at_least_two_negative_queries(self, baseline):
        mod, _, _ = baseline
        negatives = [q for q in mod.CORPUS_QUERIES if not q.expected]
        assert len(negatives) == 3

    def test_expected_ids_all_exist(self, baseline):
        mod, _, _ = baseline
        entry_ids = {e.id for e in mod.CORPUS_ENTRIES}
        assert len(entry_ids) == 12
        for query in mod.CORPUS_QUERIES:
            for expected_id in query.expected:
                assert expected_id in entry_ids, query.id

    def test_ids_are_unique(self, baseline):
        mod, _, _ = baseline
        query_ids = [q.id for q in mod.CORPUS_QUERIES]
        assert len(set(query_ids)) == len(query_ids)


# ── 基线锚定 ────────────────────────────────────────────────────────────────


class TestBaselineAnchor:
    def test_commit_is_pinned(self, baseline):
        mod, _, _ = baseline
        assert mod.BASELINE_COMMIT == "30a81c0a"

    def test_report_carries_commit_and_synthetic_marker(self, baseline):
        mod, results, stats = baseline
        report = mod.render_report(results, stats)
        assert "本基线锚定提交 = 30a81c0a" in report
        assert "合成集" in report
        assert "不是生产分布的统计" in report

    def test_json_carries_commit_and_boundary(self, baseline):
        mod, results, stats = baseline
        payload = json.loads(mod.render_json(results, stats))
        assert payload["baseline_commit"] == "30a81c0a"
        assert "合成集" in payload["honest_boundary"]
        assert payload["corpus"]["kind"] == "synthetic"
        assert payload["corpus"]["entries"] == 12
        assert payload["corpus"]["queries"] == 8
        assert payload["corpus"]["negatives"] == 3


# ── 基线数字（绝对值）────────────────────────────────────────────────────────


class TestOverallMetrics:
    def test_precision_at_1(self, baseline):
        _, _, stats = baseline
        assert stats["precision_at_1"] == 0.625

    def test_precision_at_3(self, baseline):
        _, _, stats = baseline
        # 4/3 + 1 = 7/3，除以 8 条查询 = 7/24
        assert stats["precision_at_3"] == pytest.approx(7 / 24, abs=1e-12)
        assert round(stats["precision_at_3"], 3) == 0.292

    def test_recall_at_3(self, baseline):
        _, _, stats = baseline
        assert stats["recall_at_3"] == 0.625

    def test_positive_only_metrics(self, baseline):
        _, _, stats = baseline
        assert stats["positive_precision_at_1"] == 0.8
        assert stats["positive_precision_at_3"] == pytest.approx(4 / 15, abs=1e-12)
        assert stats["positive_recall_at_3"] == 0.8

    def test_negative_false_positive_rate(self, baseline):
        _, _, stats = baseline
        assert stats["negative_false_positive_rate"] == pytest.approx(2 / 3, abs=1e-12)

    def test_query_counts(self, baseline):
        _, _, stats = baseline
        assert stats["queries"] == 8
        assert stats["positives"] == 5
        assert stats["negatives"] == 3


# ── 逐条对照（绝对值）───────────────────────────────────────────────────────


#: 每条查询的完整命中顺序（按库的打分排出来的位次）。
EXPECTED_RETRIEVED = {
    "Q1": ("user_editor_pref", "user_timezone", "feedback_chinese_commit"),
    "Q2": ("feedback_chinese_commit", "feedback_no_force_push", "reference_ruff_rules"),
    "Q3": ("project_stage4_memory", "reference_memory_layout", "project_roadmap_2026"),
    "Q4": ("feedback_no_force_push", "feedback_chinese_commit", "reference_ruff_rules"),
    "Q5": (),
    "Q6": ("user_editor_pref",),
    "Q7": (),
    "Q8": ("user_timezone", "user_editor_pref", "project_stage4_memory"),
}

#: 每条查询的 p@1 / p@3 / r@3。
EXPECTED_METRICS = {
    "Q1": (1.0, 1 / 3, 1.0),
    "Q2": (1.0, 1 / 3, 1.0),
    "Q3": (1.0, 1 / 3, 1.0),
    "Q4": (1.0, 1 / 3, 1.0),
    "Q5": (0.0, 0.0, 0.0),
    "Q6": (0.0, 0.0, 0.0),
    "Q7": (1.0, 1.0, 1.0),
    "Q8": (0.0, 0.0, 0.0),
}


class TestPerQuery:
    def test_all_queries_present(self, baseline):
        _, results, _ = baseline
        assert [r.query_id for r in results] == list(EXPECTED_RETRIEVED)

    @pytest.mark.parametrize("query_id", sorted(EXPECTED_RETRIEVED))
    def test_retrieved_order_is_pinned(self, baseline, query_id):
        _, results, _ = baseline
        by_id = {r.query_id: r for r in results}
        assert by_id[query_id].retrieved == EXPECTED_RETRIEVED[query_id]

    @pytest.mark.parametrize("query_id", sorted(EXPECTED_METRICS))
    def test_metrics_are_pinned(self, baseline, query_id):
        _, results, _ = baseline
        by_id = {r.query_id: r for r in results}
        expected = EXPECTED_METRICS[query_id]
        actual = by_id[query_id]
        assert actual.precision_at_1 == pytest.approx(expected[0], abs=1e-12)
        assert actual.precision_at_3 == pytest.approx(expected[1], abs=1e-12)
        assert actual.recall_at_3 == pytest.approx(expected[2], abs=1e-12)

    def test_paraphrase_query_misses_by_design(self, baseline):
        """Q5 是同义改写（linter vs Ruff），关键词路径抓不到——语义天花板。"""
        _, results, _ = baseline
        by_id = {r.query_id: r for r in results}
        assert by_id["Q5"].expected == ("reference_ruff_rules",)
        assert by_id["Q5"].retrieved == ()

    def test_clean_negative_returns_nothing(self, baseline):
        """Q7 与语料零词面重叠：应当干净地什么都不给。"""
        _, results, _ = baseline
        by_id = {r.query_id: r for r in results}
        assert by_id["Q7"].retrieved == ()
        assert by_id["Q7"].precision_at_3 == 1.0

    def test_body_mention_negatives_get_false_positives(self, baseline):
        """Q6 / Q8：主题不在语料里，但正文里的通用词把无关条目拽进来了。"""
        _, results, _ = baseline
        by_id = {r.query_id: r for r in results}
        assert by_id["Q6"].retrieved == ("user_editor_pref",)
        assert by_id["Q8"].retrieved == ("user_timezone", "user_editor_pref", "project_stage4_memory")


# ── 离线性与可重复性 ────────────────────────────────────────────────────────


class TestOfflineAndRepeatable:
    def test_two_runs_give_identical_numbers(self, baseline):
        mod, _, _ = baseline
        first_results, first_stats = mod.run()
        second_results, second_stats = mod.run()
        assert first_stats == second_stats
        assert [r.retrieved for r in first_results] == [r.retrieved for r in second_results]

    def test_corpus_is_written_into_temp_dir_and_cleaned_up(self, baseline, monkeypatch):
        mod, _, _ = baseline
        created = []
        real = tempfile.TemporaryDirectory

        def _spy(*args, **kwargs):
            tmp = real(*args, **kwargs)
            created.append(Path(tmp.name))
            return tmp

        monkeypatch.setattr(mod.tempfile, "TemporaryDirectory", _spy)
        mod.run()
        assert len(created) == 1
        assert not created[0].exists()

    def test_never_writes_to_user_memory_dir(self, baseline, monkeypatch, tmp_path):
        """脚本必须用临时目录，不得写 ~/.agentnodes/memory。"""
        mod, _, _ = baseline
        forbidden = tmp_path / "user-home" / ".agentnodes" / "memory"
        monkeypatch.setattr(persistent_module, "MEMORY_BASE", forbidden)
        mod.run()
        assert not forbidden.exists()
        assert not forbidden.parent.exists()

    def test_uses_library_keyword_path(self, baseline):
        """打分规则来自库本身，脚本不复制实现。"""
        mod, _, _ = baseline
        assert hasattr(mod.PersistentMemory, "_find_keyword")
        source = Path(persistent_module.__file__).read_text(encoding="utf-8")
        assert "def _find_keyword(" in source
