# -*- coding: utf-8 -*-
"""语义召回的最小相似度门槛（阶段 4 · 批 C 前置）。

**为什么有这组测试**：``_find_semantic`` 打分后直接取前 N，全程没有相似度
下限 —— 相似度为 -1 的完全不相关条目照样被召回；又因为 ``find_relevant``
只看「语义结果非空」就整体返回，一条不相关记忆会顶掉关键词路径本该命中的
结果。

**怎么在没装 sentence-transformers 的机器上测**：往 ``sys.modules`` 注入一个
假 ``sentence_transformers`` 模块（``encode`` 返回可控向量），把语义路径真正
跑起来。numpy 是 sentence-transformers 自己的依赖；缺 numpy 时语义用例
importorskip 跳过，其余用例照跑。

**断言的是具体召回集合**（条目标题序列），不是「不抛异常」。
"""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path

import pytest

from agentnodes.kernel.memory import persistent as persistent_module
from agentnodes.kernel.memory.persistent import (
    MAX_RESULTS,
    METADATA_WEIGHT,
    PersistentMemory,
)

QUERY = "python asyncio event loop"


@pytest.fixture
def mem_dir(tmp_path):
    """Use a temp directory for memory storage."""
    d = tmp_path / "memory"
    d.mkdir()
    return d


@pytest.fixture
def mem(mem_dir):
    """Create a PersistentMemory backed by tmp_path."""
    return PersistentMemory(memory_dir=mem_dir)


def _seed(mem: PersistentMemory) -> None:
    """三条记忆，各打一种靶子。

    - ``asyncio notes``   关键词能命中，语义也能命中（相似度 0.9）
    - ``cake recipe``     与查询明确不相关（相似度 -1）
    - ``semantic-only``   关键词命中不了，只有语义路径能捞到（相似度 0.4）
    """
    mem.add("asyncio notes", "python asyncio event loop notes", memory_type="user")
    mem.add("cake recipe", "chocolate cake frosting", memory_type="reference")
    mem.add("semantic-only", "zzz entirely unrelated wording", memory_type="project")


def _fake_sentence_transformer(monkeypatch, vector_for) -> list:
    """注入一个假 ``sentence_transformers`` 模块，返回 encode 调用记录。

    ``vector_for(text)`` 返回该文本的向量；假模型不做任何真实推理，只是把
    打分口径摆出来，让语义路径在本机（没装 sentence-transformers）也能
    真正跑起来。
    """
    np = pytest.importorskip("numpy")
    calls: list[str] = []

    class _FakeSentenceTransformer:
        def __init__(self, model_name: str) -> None:
            self.model_name = model_name

        def encode(self, text: str, normalize_embeddings: bool = True):
            calls.append(text)
            return np.array(vector_for(text), dtype=float)

    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = _FakeSentenceTransformer
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    return calls


def _mixed_vectors(text: str) -> list:
    """查询 → [1,0]；cake → [-1,0]（明确不相关）；zzz → [0.4,0]；asyncio → [0.9,0]。"""
    if text == QUERY:
        return [1.0, 0.0]
    if "cake" in text:
        return [-1.0, 0.0]
    if "zzz" in text:
        return [0.4, 0.0]
    if "asyncio" in text:
        return [0.9, 0.0]
    return [-1.0, 0.0]


def _all_negative_vectors(text: str) -> list:
    """查询 → [1,0]；其余一律 [-1,0]（语义路径全军覆没）。"""
    if text == QUERY:
        return [1.0, 0.0]
    return [-1.0, 0.0]


def _titles(entries) -> list:
    return [e.title for e in entries]


# ============================================================
# 语义路径的相似度门槛
# ============================================================


class TestSemanticSimilarityGate:
    def test_irrelevant_entry_is_not_recalled(self, mem, monkeypatch):
        """相似度为 -1 的条目不进召回结果。"""
        _fake_sentence_transformer(monkeypatch, _mixed_vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        assert "cake recipe" not in _titles(results)

    def test_recall_set_is_exact(self, mem, monkeypatch):
        """具体召回集合：相关的留下、不相关的丢掉、语义独有的留下。"""
        _fake_sentence_transformer(monkeypatch, _mixed_vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        # asyncio notes（相似度 0.9）在前，semantic-only（0.4）在后；
        # cake recipe（-1）被门槛丢掉。
        assert _titles(results) == ["asyncio notes", "semantic-only"]

    def test_semantic_path_really_ran(self, mem, monkeypatch):
        """语义路径必须真的跑了 —— 否则上面的断言会被关键词路径假装通过。

        ``semantic-only`` 与查询零词面重叠，关键词路径命中不了它：它能出现
        只可能是语义路径捞到的。
        """
        calls = _fake_sentence_transformer(monkeypatch, _mixed_vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        assert QUERY in calls
        assert "semantic-only" in _titles(results)

    def test_zero_similarity_entry_is_dropped(self, mem, monkeypatch):
        """相似度恰好为 0 的条目同样被丢掉（门槛下界含 0）。"""

        def vectors(text: str) -> list:
            if text == QUERY:
                return [1.0, 0.0]
            if "cake" in text:
                return [0.0, 0.0]
            return [-1.0, 0.0]

        _fake_sentence_transformer(monkeypatch, vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        assert "cake recipe" not in _titles(results)

    def test_weakly_positive_entry_is_kept(self, mem, monkeypatch):
        """相似度为正（哪怕很小）的条目照常召回 —— 门槛只砍不相关的。"""

        def vectors(text: str) -> list:
            if text == QUERY:
                return [1.0, 0.0]
            if "cake" in text:
                return [0.01, 0.0]
            return [-1.0, 0.0]

        _fake_sentence_transformer(monkeypatch, vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        assert "cake recipe" in _titles(results)


# ============================================================
# 语义结果被门槛滤空 → 回落关键词路径
# ============================================================


class TestSemanticFallbackToKeyword:
    def test_falls_back_to_keyword_when_semantic_is_filtered_empty(self, mem, monkeypatch):
        """语义结果全被门槛滤空时，关键词路径的命中必须回来。"""
        _fake_sentence_transformer(monkeypatch, _all_negative_vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        assert _titles(results) == ["asyncio notes"]

    def test_fallback_result_equals_keyword_result(self, mem, monkeypatch):
        """回落后的结果与关键词路径自己的结果逐条相同。"""
        _fake_sentence_transformer(monkeypatch, _all_negative_vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)
        entries = mem._scan_entries()
        keyword = mem._find_keyword(QUERY, entries, MAX_RESULTS)

        assert _titles(results) == _titles(keyword)
        assert [e.path.name for e in results] == [e.path.name for e in keyword]

    def test_semantic_path_ran_before_falling_back(self, mem, monkeypatch):
        """回落不是因为语义路径没跑，而是因为跑完被门槛滤空了。"""
        calls = _fake_sentence_transformer(monkeypatch, _all_negative_vectors)
        _seed(mem)

        mem.find_relevant(QUERY)

        assert QUERY in calls

    def test_keyword_hit_is_not_crowded_out(self, mem, monkeypatch):
        """关键词路径命中的那条，在语义路径有结果时也不能被顶掉。

        这是卡片里那个具体场景的回归：查询 "python asyncio event loop" 时，
        关键词路径本来只命中 asyncio notes；语义路径以前会额外塞一条无关的
        cake recipe 进来并整体顶掉关键词路径。现在无关条目被门槛丢掉，
        关键词命中依然在结果里。
        """
        _fake_sentence_transformer(monkeypatch, _mixed_vectors)
        _seed(mem)

        results = mem.find_relevant(QUERY)
        entries = mem._scan_entries()
        keyword = mem._find_keyword(QUERY, entries, MAX_RESULTS)

        assert _titles(keyword) == ["asyncio notes"]
        assert "asyncio notes" in _titles(results)


# ============================================================
# 没装 sentence-transformers 时的行为（与改动前完全一致）
# ============================================================


class TestWithoutSentenceTransformers:
    def test_keyword_path_is_used(self, mem, monkeypatch):
        """导入失败 → 语义路径不可用 → 只有关键词路径能命中。"""
        # sys.modules[name] = None ⇒ import 该名字抛 ImportError，
        # 等价于「本机没装 sentence-transformers」。
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        _seed(mem)

        results = mem.find_relevant(QUERY)

        assert _titles(results) == ["asyncio notes"]
        assert "semantic-only" not in _titles(results)

    def test_result_equals_keyword_result(self, mem, monkeypatch):
        """未安装环境下 find_relevant 与关键词路径逐条相同（行为未变）。"""
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        _seed(mem)

        results = mem.find_relevant(QUERY)
        entries = mem._scan_entries()
        keyword = mem._find_keyword(QUERY, entries, MAX_RESULTS)

        assert _titles(results) == _titles(keyword)

    def test_no_memory_returns_empty(self, mem, monkeypatch):
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        assert mem.find_relevant(QUERY) == []


# ============================================================
# 关键词路径的打分与排序口径（逐字未变）
# ============================================================


class TestKeywordScoringUnchanged:
    def test_metadata_weight_constant(self):
        assert METADATA_WEIGHT == 2.0

    def test_metadata_hit_outranks_body_hit(self, mem):
        """元数据命中权重 2.0 > 正文命中权重 1.0 —— 口径未变。"""
        mem.add("python", "nothing relevant here", memory_type="user")
        mem.add("zzz", "python python python", memory_type="project")

        results = mem.find_relevant("python")

        assert _titles(results) == ["python", "zzz"]

    def test_zero_overlap_entry_is_excluded(self, mem):
        """token_score 必须 > 0 才入榜。"""
        mem.add("python", "python notes", memory_type="user")
        mem.add("zzz", "completely different wording", memory_type="project")

        results = mem.find_relevant("python")

        assert _titles(results) == ["python"]

    def test_newer_entry_ranks_first_on_equal_token_score(self, mem):
        """token 分相同时较新者在前（recency boost + 同分按 mtime 倒序）。"""
        # 正文必须不同：add() 按内容哈希去重，同内容会落成同一个文件。
        older = mem.add("alpha", "python notes alpha", memory_type="user")
        newer = mem.add("beta", "python notes beta", memory_type="project")
        os.utime(older, (1_600_000_000, 1_600_000_000))
        os.utime(newer, (1_700_000_000, 1_700_000_000))

        results = mem.find_relevant("python")

        assert _titles(results) == ["beta", "alpha"]

    def test_keyword_scoring_source_is_verbatim(self):
        """把关键词路径的打分/排序口径逐字钉住。

        源码级断言：任何对关键词路径打分或排序的改动都会在这里变红。
        """
        source = Path(persistent_module.__file__).read_text(encoding="utf-8")

        assert "METADATA_WEIGHT = 2.0" in source
        assert (
            "len(query_tokens & meta_tokens) * METADATA_WEIGHT "
            "+ len(query_tokens & body_tokens)" in source
        )
        assert "if token_score > 0:" in source
        assert "recency_score = 1.0 / (1 + days_since / 7)" in source
        assert "score = token_score * recency_score" in source
        assert "scored.sort(key=lambda x: (-x[0], -x[1].modified_at))" in source


# ============================================================
# 语义缓存的键：条目改写后必须重新编码
# ============================================================

REWRITE_QUERY = "python asyncio event loop"


def _rewrite_vectors(text: str) -> list:
    """查询 → [1,0]；zebra → [0.9,0]；quokka → [0.3,0]；anchor → [0.5,0]。

    ``notes`` 条目的正文被改写时，它的向量从 0.9 掉到 0.3 —— 相似度必须
    跟着新正文掉，排序才跟着掉。
    """
    if text == REWRITE_QUERY:
        return [1.0, 0.0]
    if "zebra" in text:
        return [0.9, 0.0]
    if "quokka" in text:
        return [0.3, 0.0]
    if "anchor" in text:
        return [0.5, 0.0]
    return [-1.0, 0.0]


class TestEmbeddingCacheContentKey:
    """语义缓存键必须含内容指纹，不能只有路径。

    **要锁的行为**：``add()`` 同名同类型会覆盖同一个文件。缓存键若只有
    路径，条目改写正文后仍沿用旧向量，语义召回按过期内容排序；叠加相似度
    门槛时，门槛按旧相似度裁决，掩盖真实相关性。
    """

    def test_rewritten_entry_is_ranked_by_new_content(self, mem, monkeypatch):
        """改写正文后，相似度按新内容算 —— 排序跟着新向量走。"""
        _fake_sentence_transformer(monkeypatch, _rewrite_vectors)
        mem.add("notes", "zebra topic", memory_type="user")
        mem.add("anchor", "anchor topic", memory_type="project")

        first = mem.find_relevant(REWRITE_QUERY)
        assert _titles(first) == ["notes", "anchor"]

        # 同名同类型 ⇒ 落到同一个文件；正文换掉。
        path = mem.add("notes", "quokka topic", memory_type="user")
        assert path.name == "user_notes.md"

        second = mem.find_relevant(REWRITE_QUERY)
        assert _titles(second) == ["anchor", "notes"]

    def test_stale_vector_is_not_retained_after_rewrite(self, mem, monkeypatch):
        """改写后旧向量不得留在缓存里（缓存不随改写次数无界增长）。"""
        _fake_sentence_transformer(monkeypatch, _rewrite_vectors)
        mem.add("notes", "zebra topic", memory_type="user")
        mem.add("anchor", "anchor topic", memory_type="project")
        mem.find_relevant(REWRITE_QUERY)  # 缓存旧正文 [0.9,0]

        path = mem.add("notes", "quokka topic", memory_type="user")
        mem.find_relevant(REWRITE_QUERY)  # 必须重新编码成 [0.3,0]

        cached = [
            vec for key, vec in mem._embedding_cache.items()
            if str(path) in key
        ]
        assert cached == [[0.3, 0.0]]

    def test_unchanged_entry_still_hits_cache(self, mem, monkeypatch):
        """改键不能把缓存变成「每次都重编码」—— 未改动的条目仍走缓存。"""
        calls = _fake_sentence_transformer(monkeypatch, _rewrite_vectors)
        mem.add("notes", "zebra topic", memory_type="user")
        mem.add("anchor", "anchor topic", memory_type="project")

        mem.find_relevant(REWRITE_QUERY)
        mem.find_relevant(REWRITE_QUERY)

        entry_calls = [c for c in calls if c != REWRITE_QUERY]
        assert len(entry_calls) == 2   # 两条条目各只编码一次
        assert len(calls) == 4         # 查询编码两次 + 条目各一次

    def test_rewrite_without_sentence_transformers_uses_keyword_path(self, mem, monkeypatch):
        """未装 sentence-transformers 时，改写条目的行为仍是纯关键词路径。"""
        monkeypatch.setitem(sys.modules, "sentence_transformers", None)
        mem.add("notes", "zebra topic", memory_type="user")
        mem.add("anchor", "anchor topic", memory_type="project")
        mem.add("notes", "quokka topic", memory_type="user")

        results = mem.find_relevant("quokka topic")
        entries = mem._scan_entries()
        keyword = mem._find_keyword("quokka topic", entries, MAX_RESULTS)

        assert _titles(results) == ["notes", "anchor"]
        assert _titles(results) == _titles(keyword)
