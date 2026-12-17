"""golden 集导出/拆分机械层门禁（P2-1 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P2。

**这一层为什么重要**：审计把 ``evals/golden_sets.py`` 记成 60.8%，
但**评分口径与拆分判定其实已经测得很扎实**（``test_eval_scorecard.py``
21 例 + ``test_golden_sets.py`` 39 例钉住了 ``must_contain`` 的 ``|``
备选、forbidden 扣分、budget 越界、``cost=None`` ≠ 0、seed 注入、
held-out 不在仓库内）。真正没覆盖的是**导出/拆分的机械层**——也就是
「并集 == 原集」「同一份拆分可复现」「产物是源文件的行子集」这套
**保证评测集不被泄漏/漂移**的机制：

- ``partition`` / ``split_rows``：按 ``sha256(task_id)`` 分桶，**只依赖 id**
  （与文件顺序、随机种子、进程、Python 版本无关）；
- ``canonical_row`` / ``row_fingerprint`` / ``ids_digest`` / ``rows_digest``：
  规范化与聚合指纹（清单里只放指纹不放明文）；
- ``render_rows`` / ``render_lines`` / ``read_rows`` / ``read_lines``：
  产物必须是**源文件的行子集**（保留原始行文本，diff 只有删除没有改写）；
- ``find_source_path``：显式 > 外部并集母本 > 兼容文件 > None（重跑拆分
  不会把 held-out 永久截掉）；
- ``load_heldin_tasks``：缺文件时回退兼容文件 / 返回空表（由调用方决定语义）。

诚实边界：不覆盖真机评测（跑真 LLM 拿真分数，属 ``run_evals_llm`` 的
在线路径）与 held-out 门禁的策略判定（已由 ``test_golden_sets.py`` 覆盖）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from agentnodes.evals.golden_sets import (
    HELDIN_BUCKET_MAX,
    canonical_row,
    compat_golden_path,
    find_source_path,
    heldin_path,
    heldout_dir,
    heldout_path,
    ids_digest,
    is_heldin,
    load_heldin_tasks,
    partition,
    read_lines,
    read_rows,
    render_lines,
    render_rows,
    row_fingerprint,
    rows_digest,
    split_rows,
    union_master_path,
)
from agentnodes.evals.scorecard import GoldenTask

# ── 夹具 ─────────────────────────────────────────────────────────────


def _task(task_id: str) -> GoldenTask:
    return GoldenTask(id=task_id, prompt=f"做 {task_id}")


#: 20 个确定性 id（覆盖面足够又不至于把用例写成长表）。
_IDS = [f"task-{i:03d}" for i in range(20)]


class TestBucketing:
    def test_bucket_matches_independent_sha256(self):
        """桶值 = sha256(id) 前 8 字节 % 100（写死期望值，不自证循环）。"""
        # 独立算一遍：sha256("task-000") 前 8 字节取模 100
        expected = int.from_bytes(
            hashlib.sha256(b"task-000").digest()[:8], "big",
        ) % 100
        from agentnodes.evals.golden_sets import bucket_of

        assert bucket_of("task-000") == expected

    def test_bucket_is_stable_and_id_only(self):
        from agentnodes.evals.golden_sets import bucket_of

        assert bucket_of("task-000") == bucket_of("task-000")
        # 换 id 就换桶（不是常量）
        assert len({bucket_of(i) for i in _IDS}) > 1

    def test_is_heldin_matches_bucket_boundary(self):
        from agentnodes.evals.golden_sets import bucket_of

        for task_id in _IDS:
            assert is_heldin(task_id) == (bucket_of(task_id) < HELDIN_BUCKET_MAX)

    def test_split_ratio_is_roughly_70_30(self):
        """分流比例大致 70/30（过粗会失去检验意义，过细会不稳）。"""
        heldin = sum(1 for i in _IDS if is_heldin(i))
        assert 8 <= heldin <= 16, f"20 条里 held-in={heldin}，偏离 70/30 太多"


class TestPartition:
    def test_partition_is_deterministic_and_complementary(self):
        tasks = [_task(i) for i in _IDS]
        heldin, heldout = partition(tasks)
        # 互补且完备
        assert len(heldin) + len(heldout) == len(tasks)
        assert not ({t.id for t in heldin} & {t.id for t in heldout})
        assert {t.id for t in heldin} | {t.id for t in heldout} == set(_IDS)
        # 再跑一次结果相同（可复现）
        assert partition(tasks) == (heldin, heldout)

    def test_partition_preserves_input_order(self):
        tasks = [_task(i) for i in _IDS]
        heldin, heldout = partition(tasks)
        assert [t.id for t in heldin] == [
            t.id for t in tasks if is_heldin(t.id)
        ]
        assert [t.id for t in heldout] == [
            t.id for t in tasks if not is_heldin(t.id)
        ]

    def test_split_rows_is_the_row_level_twin(self):
        rows = [{"id": i, "prompt": f"做 {i}"} for i in _IDS]
        heldin, heldout = split_rows(rows)
        assert [r["id"] for r in heldin] == [i for i in _IDS if is_heldin(i)]
        assert [r["id"] for r in heldout] == [i for i in _IDS if not is_heldin(i)]
        assert len(heldin) + len(heldout) == len(rows)


class TestCanonicalisation:
    def test_canonical_row_sorts_keys_and_is_compact(self):
        row = {"b": 2, "a": 1, "中": "文"}
        out = canonical_row(row)
        assert out == '{"a":1,"b":2,"中":"文"}'
        assert " " not in out  # 紧凑分隔符

    def test_canonical_row_ignores_input_key_order(self):
        assert canonical_row({"a": 1, "b": 2}) == canonical_row({"b": 2, "a": 1})

    def test_row_fingerprint_is_key_order_independent(self):
        f1 = row_fingerprint({"a": 1, "b": 2})
        f2 = row_fingerprint({"b": 2, "a": 1})
        assert f1 == f2
        # 内容变 → 指纹变
        assert row_fingerprint({"a": 2, "b": 2}) != f1

    def test_ids_digest_is_order_independent(self):
        assert ids_digest(["b", "a"]) == ids_digest(["a", "b"])
        assert ids_digest(["a", "b"]) != ids_digest(["a", "c"])

    def test_rows_digest_is_row_order_independent(self):
        r1 = {"id": "x", "v": 1}
        r2 = {"id": "y", "v": 2}
        assert rows_digest([r1, r2]) == rows_digest([r2, r1])
        assert rows_digest([r1, r2]) != rows_digest([r1, {"id": "y", "v": 3}])


class TestRenderAndRead:
    def test_render_rows_ends_with_newline(self):
        out = render_rows([{"id": "a", "v": 1}])
        assert out.endswith("\n")
        assert json.loads(out.strip()) == {"id": "a", "v": 1}

    def test_render_rows_of_empty_is_empty(self):
        assert render_rows([]) == ""

    def test_render_lines_preserves_original_text(self):
        """产物必须是源文件的行子集（不改键序、不重排空白）。"""
        original = '{"z": 1, "a": 2}'
        assert render_lines([original]) == original + "\n"
        assert render_lines([]) == ""

    def test_read_rows_skips_blank_and_comment_lines(self, tmp_path):
        path = tmp_path / "g.jsonl"
        path.write_text(
            "# 注释行\n"
            "\n"
            '{"id": "a"}\n'
            "   \n"
            '{"id": "b"}\n',
            encoding="utf-8",
        )
        assert [r["id"] for r in read_rows(path)] == ["a", "b"]

    def test_read_lines_keeps_original_line_text(self, tmp_path):
        path = tmp_path / "g.jsonl"
        path.write_text(
            '# 注释\n{"z": 1, "a": 2}\n\n{"b": 3}\n', encoding="utf-8",
        )
        lines = read_lines(path)
        assert lines == ['{"z": 1, "a": 2}', '{"b": 3}']
        # 关键：键序**没被**规范化（否则 diff 会变成全文重写）
        assert lines[0].index('"z"') < lines[0].index('"a"')


class TestSourceResolution:
    def test_explicit_path_wins_when_it_exists(self, tmp_path):
        path = tmp_path / "src.jsonl"
        path.write_text('{"id": "a"}\n', encoding="utf-8")
        assert find_source_path(path) == path

    def test_missing_explicit_path_returns_none(self, tmp_path):
        assert find_source_path(tmp_path / "nope.jsonl") is None

    def test_union_master_is_preferred_over_legacy(self, tmp_path, monkeypatch):
        """外部并集母本优先（否则重跑拆分会把 held-out 永久截掉）。"""
        master = tmp_path / "golden_tasks_union.jsonl"
        master.write_text('{"id": "a"}\n', encoding="utf-8")
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.union_master_path", lambda: master,
        )
        assert find_source_path() == master

    def test_falls_back_to_legacy_file(self, tmp_path, monkeypatch):
        legacy = tmp_path / "golden_tasks.jsonl"
        legacy.write_text('{"id": "a"}\n', encoding="utf-8")
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.union_master_path",
            lambda: tmp_path / "missing_union.jsonl",
        )
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.compat_golden_path", lambda: legacy,
        )
        assert find_source_path() == legacy

    def test_no_source_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.union_master_path",
            lambda: tmp_path / "missing_union.jsonl",
        )
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.compat_golden_path",
            lambda: tmp_path / "missing_legacy.jsonl",
        )
        assert find_source_path() is None


class TestHeldoutPaths:
    def test_heldout_path_env_override(self, monkeypatch, tmp_path):
        monkeypatch.setenv("AGENTNODES_GOLDEN_HELDOUT_PATH", str(tmp_path / "ho.jsonl"))
        assert heldout_path() == tmp_path / "ho.jsonl"
        # 并集母本与 held-out 同目录
        assert union_master_path() == tmp_path / "golden_tasks_union.jsonl"
        assert heldout_dir() == tmp_path

    def test_heldout_default_is_outside_the_shipped_package(self):
        """默认 held-out 不得落在**随包分发**的目录里（包内文件 = 公开）。

        注意：测试环境的 home 被沙箱到 ``tests/_user_home_sandbox/``
        （在仓库内但 **gitignore** 掉，.gitignore:127）——所以「仓库外」
        这条在测试里不成立，真正的防泄漏边界是**包目录**（``src/``），
        仓库内是否被 git 跟踪由 .gitignore 保证（另见既有用例
        ``test_golden_sets.py::TestExternalHolding::test_no_heldout_plaintext_in_repo``）。
        """
        repo_root = Path(__file__).resolve().parents[1]
        path = heldout_path().resolve()
        assert (repo_root / "src") not in path.parents, (
            f"held-out 落在随包分发的 src/ 里: {path}"
        )
        assert "eval_heldout" in path.parts
        # 并集母本与 held-out 同目录（重跑拆分不丢 held-out 的物理保证）
        assert union_master_path().parent == heldout_dir()

    def test_heldin_and_compat_paths_are_in_package(self):
        assert heldin_path().parent == compat_golden_path().parent
        assert heldin_path().name == "golden_tasks_heldin.jsonl"
        assert compat_golden_path().name == "golden_tasks.jsonl"


class TestLoadHeldin:
    def test_missing_file_returns_empty_list(self, tmp_path):
        assert load_heldin_tasks(tmp_path / "missing.jsonl") == []

    def test_explicit_path_is_loaded(self, tmp_path):
        path = tmp_path / "g.jsonl"
        path.write_text('{"id": "a", "prompt": "p"}\n', encoding="utf-8")
        tasks = load_heldin_tasks(path)
        assert [t.id for t in tasks] == ["a"]

    def test_legacy_fallback_used_when_default_missing(
        self, tmp_path, monkeypatch,
    ):
        """默认 held-in 缺失时回退兼容文件（旧检出未拆分）。"""
        legacy = tmp_path / "golden_tasks.jsonl"
        legacy.write_text('{"id": "legacy", "prompt": "p"}\n', encoding="utf-8")
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.heldin_path",
            lambda: tmp_path / "golden_tasks_heldin.jsonl",
        )
        monkeypatch.setattr(
            "agentnodes.evals.golden_sets.compat_golden_path", lambda: legacy,
        )
        tasks = load_heldin_tasks()
        assert [t.id for t in tasks] == ["legacy"]


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
