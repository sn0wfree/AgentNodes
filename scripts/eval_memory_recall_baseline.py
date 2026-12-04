# -*- coding: utf-8 -*-
"""eval_memory_recall_baseline - 关键词召回基线测量（阶段 4 批 B）。

为什么存在
----------
阶段 4 的退出条件里有「召回有过滤与基线」这一项：过滤链（批 C）还没做，
基线这半边也没有——仓内没有任何召回质量数字，于是**无法判断后续加过滤、
加语义召回到底有没有用**。本脚本把当前关键词召回路径量出来，作为
**可复核的回归基线**。

诚实边界（数字必须连着这段一起读）
----------------------------------
- 语料是**本轮构造的合成集**（条目 + 查询 + 期望命中集），
  用于**检测后续改动前后的回归**，**不是**生产分布的统计。
- 仓内没有线上查询日志 -> 真实分布上的 recall 无从谈起。
- 本机没有 sentence-transformers -> 语义召回路径不可测；
  本脚本只量**关键词**路径。
- 数字只对「本语料 + 本打分函数」成立；换语料必须重测。

量的是哪条路径
--------------
直接调用 ``PersistentMemory._find_keyword``
（src/agentnodes/kernel/memory/persistent.py:320），**不复制打分逻辑**：
元数据命中 x2.0 + 正文命中 x1.0 + recency boost 这套规则由库实现，
脚本只负责喂语料、记期望命中集、算指标。

基线锚定在哪个提交
------------------
数字必须落在某个提交上，否则记进 §9.3 也对不上任何一次改动。
本基线在 detached worktree（git worktree add --detach <dir> 30a81c0a）里测得：
主工作树当时正在施工「写入端三标签」，量到的是半成品。
复现方式：设 PYTHONPATH=<worktree>/src 后跑本脚本，输出里会打印被测库文件的绝对路径。

为什么不用 ``find_relevant()``
------------------------------
``find_relevant()`` 先试 ``_find_semantic()``：装了 sentence-transformers
时它走语义路径（还要下模型 -> 依赖网络、离线不可复现），基线就不稳定。
基线要的是**关键词路径**的数，所以直接钉在 ``_find_keyword`` 上。

用法
----
    python scripts/eval_memory_recall_baseline.py            # 人读报告
    python scripts/eval_memory_recall_baseline.py --json     # 机器读（批 C 前后对照用）

退出码：0 成功 / 2 用法错误（它是测量器，不是门禁）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    # Windows 默认 GBK 控制台：避免非 GBK 字符把脚本打成非零退出码。
    sys.stdout.reconfigure(errors="replace")

try:
    from agentnodes.kernel.memory import persistent as _persistent
except ModuleNotFoundError:  # pragma: no cover - 未安装时的兜底
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from agentnodes.kernel.memory import persistent as _persistent

#: 被测库文件的绝对路径——证明这组数字量的是哪个 checkout。
MEASURED_LIBRARY_PATH = str(Path(_persistent.__file__).resolve())
PersistentMemory = _persistent.PersistentMemory


# --------------------------------------------------------------------------
# 语料（合成集）
# --------------------------------------------------------------------------

#: 检索深度上限：precision@1 / precision@3 / recall@3 里的 @3。
TOP_K = 3

#: 本基线锚定的提交号：这组数字是在该提交的 detached worktree 里测得的。
#: 换提交复现：git worktree add --detach <dir> <commit>，
#: 设 PYTHONPATH=<dir>/src 后跑本脚本。
BASELINE_COMMIT = "30a81c0a"

#: 固定 mtime：把 wall-clock 从排序里摘掉，让「跑两次结果一致」成立。
#: 所有条目 mtime 相同 -> recency boost 对每条一致 -> 排序只由 token 分决定。
FIXED_MTIME = 1_700_000_000.0


@dataclass(frozen=True)
class CorpusEntry:
    """一条合成记忆条目（对应磁盘上的一篇 frontmatter 记忆文件）。"""

    id: str
    memory_type: str
    title: str
    description: str
    body: str


@dataclass(frozen=True)
class CorpusQuery:
    """一条带标注的查询。

    Attributes:
        id: 查询 id。
        text: 查询文本（原样喂给召回路径）。
        shape: 查询形态（用于按形态归因，见 report 里的分组统计）。
        expected: 期望命中集的条目 id（元组，顺序即标注顺序）。
        note: 期望命中集**为什么**是这样（人工可复核的依据）。
    """

    id: str
    text: str
    shape: str
    expected: tuple[str, ...]
    note: str


#: 合成集条目：12 条，覆盖 user / feedback / project / reference 四种 memory_type。
CORPUS_ENTRIES: tuple[CorpusEntry, ...] = (
    CorpusEntry(
        id="user_editor_pref",
        memory_type="user",
        title="用户偏好 VS Code 作为主编辑器",
        description="用户在本地开发时主要使用 VS Code，偏好深色主题",
        body="用户习惯在 VS Code 里阅读 Python 代码，终端用 PowerShell。",
    ),
    CorpusEntry(
        id="feedback_no_force_push",
        memory_type="feedback",
        title="反馈：禁止 force push 覆盖远端历史",
        description="用户明确要求 git 操作不要使用 --force，避免覆盖他人提交",
        body="一次 force push 覆盖了同事的提交，之后所有远端操作都先 git status 与 git log。",
    ),
    CorpusEntry(
        id="project_stage4_memory",
        memory_type="project",
        title="AgentNodes 阶段 4 记忆侧改造",
        description="阶段 4 退出条件包含记忆写入端三标签与召回过滤链",
        body="阶段 4 分三批落地：批 A 写入端 scope/时效/否定，批 B 关键词召回基线，批 C 过滤链。",
    ),
    CorpusEntry(
        id="reference_memory_layout",
        memory_type="reference",
        title="记忆文件布局与 frontmatter 字段",
        description="记忆目录存放 MEMORY.md 索引与各条目的 frontmatter",
        body="frontmatter 支持 name/description/type 等字段，正文放在分隔线之后。",
    ),
    CorpusEntry(
        id="project_kv_sqlite",
        memory_type="project",
        title="KV 存储层迁移到 SQLite",
        description="键值存储从 JSON 文件迁移到 SQLite，事务支持更好",
        body="迁移脚本放在 scripts/migration 下，兼容旧 JSON 的读取。",
    ),
    CorpusEntry(
        id="user_lunch",
        memory_type="user",
        title="用户午餐偏好 轻食",
        description="用户中午通常吃轻食沙拉，少油少盐",
        body="工作日午餐常点沙拉或鸡胸肉，咖啡是美式不加糖。",
    ),
    CorpusEntry(
        id="feedback_chinese_commit",
        memory_type="feedback",
        title="反馈：提交信息用中文",
        description="用户要求 git commit message 使用中文，格式为 type(scope): 说明",
        body="英文 commit message 之前被要求返工过一次，之后统一中文。",
    ),
    CorpusEntry(
        id="project_roadmap_2026",
        memory_type="project",
        title="2026 年产品路线图优先级",
        description="优先级排序：记忆召回质量先于多模态接入",
        body="路线图评审结论：先把召回过滤链做完，再做语音输入。",
    ),
    CorpusEntry(
        id="reference_retrieval_metrics",
        memory_type="reference",
        title="检索评测指标定义",
        description="precision@k 与 recall@k 的定义与计算方式",
        body="precision@k 是前 k 条里相关条目的占比，recall@k 是召回到的相关条目占全部相关条目的比例。",
    ),
    CorpusEntry(
        id="user_timezone",
        memory_type="user",
        title="用户时区 UTC+8",
        description="用户位于中国标准时间区，日期与时间按 UTC+8 解释",
        body="排期与截止时间都用北京时间，用户偶尔提到凌晨还在工作。",
    ),
    CorpusEntry(
        id="project_docs_governance",
        memory_type="project",
        title="文档治理与索引维护",
        description="文档目录分层归档，索引文件需随新增文档更新",
        body="文档分设计/指南/归档三层，docs/INDEX.md 是导航入口。",
    ),
    CorpusEntry(
        id="reference_ruff_rules",
        memory_type="reference",
        title="Ruff 规则集与行宽",
        description="仓库启用 F/E/W/I/C90 规则集，行宽 120",
        body="ruff check 与 ruff format --check 是提交前的必过项。",
    ),
)

#: 合成集查询：8 条（5 正例 + 3 负例）。
#:
#: 期望命中集的**判定规则**（统一口径，不是逐条拍脑袋）：
#:
#: 1. 条目「相关」<=> 该条目的**声明主题**（title + description）与查询主题一致；
#: 2. 只在**正文**里顺带提到查询词的条目**不算**相关（正文是行文，不是主题声明）；
#: 3. 负例查询的主题在语料里根本没有对应条目 -> 期望命中集为空。
CORPUS_QUERIES: tuple[CorpusQuery, ...] = (
    CorpusQuery(
        id="Q1",
        text="用户用什么编辑器",
        shape="meta_overlap_cjk",
        expected=("user_editor_pref",),
        note="只有『用户偏好 VS Code 作为主编辑器』声明了编辑器这个主题；"
        "午餐/时区/提交信息几条都只是共享『用户』二字，不构成主题一致。",
    ),
    CorpusQuery(
        id="Q2",
        text="提交信息用什么语言",
        shape="meta_overlap_cjk",
        expected=("feedback_chinese_commit",),
        note="只有『反馈：提交信息用中文』的主题是提交信息的语言；禁止 force push 那条只是在描述里出现了『提交』二字。",
    ),
    CorpusQuery(
        id="Q3",
        text="阶段 4 的记忆改造",
        shape="meta_overlap_cjk",
        expected=("project_stage4_memory",),
        note="只有『AgentNodes 阶段 4 记忆侧改造』声明了这个主题；记忆文件布局、路线图优先级、指标定义三条主题都不同。",
    ),
    CorpusQuery(
        id="Q4",
        text="怎么避免把别人的提交弄丢",
        shape="meta_overlap_cjk",
        expected=("feedback_no_force_push",),
        note="这是 force push 事故那条的改写说法（同一件事、换了措辞），语义上就是那条的主题。",
    ),
    CorpusQuery(
        id="Q5",
        text="how to run the linter",
        shape="paraphrase_no_overlap",
        expected=("reference_ruff_rules",),
        note="语料里的 linter 就是 Ruff 规则集那条（同义改写）；"
        "关键词路径按词面匹配，抓不到这条 -> 这条量的是关键词召回的语义天花板。",
    ),
    CorpusQuery(
        id="Q6",
        text="python 虚拟环境怎么建",
        shape="negative_body_mention",
        expected=(),
        note="语料没有任何条目在讲虚拟环境；只有『用户偏好 VS Code』的正文里顺带写了 Python，"
        "按规则 2 不算相关 -> 期望零命中。",
    ),
    CorpusQuery(
        id="Q7",
        text="kubernetes helm chart",
        shape="negative_clean",
        expected=(),
        note="语料完全没有覆盖这个主题，且与任何条目零词面重叠 -> 期望零命中，用来量『不该召回时会不会硬凑一条』。",
    ),
    CorpusQuery(
        id="Q8",
        text="开会时间改到几点",
        shape="negative_body_mention",
        expected=(),
        note="语料没有讲开会改期；只有『用户时区 UTC+8』声明了时间主题，按规则 1 不算同一主题 -> 期望零命中。",
    ),
)


# --------------------------------------------------------------------------
# 测量
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class QueryResult:
    """一条查询的测量结果。"""

    query_id: str
    text: str
    shape: str
    expected: tuple[str, ...]
    retrieved: tuple[str, ...]

    @property
    def precision_at_1(self) -> float:
        """top-1 命中的比例（1.0 = 首位就是期望命中）。"""
        return _precision(self.retrieved, self.expected, 1)

    @property
    def precision_at_3(self) -> float:
        """top-3 里期望命中的比例（分母 = 实际召回条数）。"""
        return _precision(self.retrieved, self.expected, TOP_K)

    @property
    def recall_at_3(self) -> float:
        """top-3 覆盖了期望命中集的多大比例。"""
        return _recall(self.retrieved, self.expected, TOP_K)


def _precision(retrieved: tuple[str, ...], expected: tuple[str, ...], k: int) -> float:
    """precision@k：top-k 里期望命中的条数 / 实际召回条数。

    空召回的约定：期望集也为空 -> 1.0（没硬凑，算干净）；期望集非空 -> 0.0。
    """
    top = retrieved[:k]
    if not top:
        return 1.0 if not expected else 0.0
    hits = sum(1 for item in top if item in expected)
    return hits / len(top)


def _recall(retrieved: tuple[str, ...], expected: tuple[str, ...], k: int) -> float:
    """recall@k：top-k 命中的期望条目数 / 期望命中集大小。

    期望集为空（负例）时的约定：空召回 -> 1.0（正确地什么都没给）；
    有召回 -> 0.0（负例上出了误召回）。
    """
    top = retrieved[:k]
    hits = sum(1 for item in top if item in expected)
    if not expected:
        return 1.0 if not top else 0.0
    return hits / len(expected)


def write_corpus(mem: PersistentMemory) -> dict[str, str]:
    """把语料写进临时目录，返回 {条目 id: 文件名 stem}。

    走库自己的写入路径（``PersistentMemory.add``），不手写 frontmatter，
    免得测的是「我手搓的格式」而不是「库能读懂的格式」。

    Args:
        mem: 指向临时目录的 PersistentMemory。

    Returns:
        条目 id 到磁盘文件 stem 的映射。
    """
    stems: dict[str, str] = {}
    for entry in CORPUS_ENTRIES:
        path = mem.add(
            entry.title,
            entry.body,
            memory_type=entry.memory_type,
            description=entry.description,
        )
        stems[entry.id] = path.stem
    return stems


def freeze_mtimes(memory_dir: Path) -> None:
    """把所有条目文件的 mtime 钉成同一个值，消除 wall-clock 对排序的影响。"""
    for path in memory_dir.glob("*.md"):
        os.utime(path, (FIXED_MTIME, FIXED_MTIME))


def measure(mem: PersistentMemory, stems: dict[str, str]) -> list[QueryResult]:
    """在给定语料上跑关键词召回路径，逐条查询记结果。

    Args:
        mem: 指向临时目录的 PersistentMemory。
        stems: {条目 id: 文件名 stem} 映射。

    Returns:
        每条查询一条结果，顺序与语料一致。
    """
    stem_to_id = {stem: entry_id for entry_id, stem in stems.items()}
    entries = mem._scan_entries()
    results: list[QueryResult] = []
    for query in CORPUS_QUERIES:
        hits = mem._find_keyword(query.text, entries, max_results=TOP_K)
        retrieved = tuple(stem_to_id[hit.path.stem] for hit in hits)
        results.append(
            QueryResult(
                query_id=query.id,
                text=query.text,
                shape=query.shape,
                expected=query.expected,
                retrieved=retrieved,
            )
        )
    return results


def _mean(values: list[float]) -> float:
    """算术平均（空列表返回 0.0）。"""
    return sum(values) / len(values) if values else 0.0


def overall(results: list[QueryResult]) -> dict[str, float]:
    """总体指标（全体查询）与分组指标（正例 / 负例）。"""
    positives = [r for r in results if r.expected]
    negatives = [r for r in results if not r.expected]
    fp_negatives = [r for r in negatives if r.retrieved]
    return {
        "queries": len(results),
        "positives": len(positives),
        "negatives": len(negatives),
        "precision_at_1": _mean([r.precision_at_1 for r in results]),
        "precision_at_3": _mean([r.precision_at_3 for r in results]),
        "recall_at_3": _mean([r.recall_at_3 for r in results]),
        "positive_precision_at_1": _mean([r.precision_at_1 for r in positives]),
        "positive_precision_at_3": _mean([r.precision_at_3 for r in positives]),
        "positive_recall_at_3": _mean([r.recall_at_3 for r in positives]),
        "negative_false_positive_rate": len(fp_negatives) / len(negatives) if negatives else 0.0,
    }


def _fmt(value: float) -> str:
    """三位小数的固定格式（跨平台一致，不受 locale 影响）。"""
    return f"{value:.3f}"


def render_report(results: list[QueryResult], stats: dict[str, float]) -> str:
    """人读报告：逐条对照 + 总体 + 按形态分组。"""
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("记忆召回基线（关键词路径）— 合成集，非生产分布统计")
    lines.append("=" * 78)
    types: dict[str, int] = {}
    for entry in CORPUS_ENTRIES:
        types[entry.memory_type] = types.get(entry.memory_type, 0) + 1
    type_line = " / ".join(f"{name} {count}" for name, count in sorted(types.items()))
    lines.append(f"语料：{len(CORPUS_ENTRIES)} 条记忆条目（{type_line}）")
    lines.append(f"查询：{stats['queries']} 条（{stats['positives']} 正例 + {stats['negatives']} 负例）")
    lines.append("期望命中集：人工标注写在语料定义里（CORPUS_QUERIES），不是事后凑的")
    lines.append("判定规则：条目相关 <=> 标题/描述声明的主题与查询主题一致；只在正文顺带提到的条目不算相关")
    lines.append("召回路径：PersistentMemory._find_keyword（src/agentnodes/kernel/memory/persistent.py:320）")
    lines.append("打分规则（库实现，未复制）：元数据命中 x2.0 + 正文命中 x1.0 + recency boost")
    lines.append(f"本基线锚定提交 = {BASELINE_COMMIT}（数字在该提交的 detached worktree 里测得）")
    lines.append(f"被测库文件 = {MEASURED_LIBRARY_PATH}")
    lines.append("诚实边界：语料是本轮构造的合成集，用于检测后续改动前后的回归，")
    lines.append("         不是生产分布的统计（仓内没有线上查询日志）；语义召回本机不可测")
    lines.append("")
    lines.append("-" * 78)
    lines.append("逐条对照")
    lines.append("-" * 78)
    for result in results:
        lines.append(f"{result.query_id}  [{result.shape}] {result.text}")
        lines.append(f"    期望: {', '.join(result.expected) if result.expected else '(空)'}")
        marks = [f"{item}{'[hit]' if item in result.expected else '[fp]'}" for item in result.retrieved]
        lines.append(f"    命中: {', '.join(marks) if marks else '(空)'}")
        lines.append(
            f"    p@1={_fmt(result.precision_at_1)}  p@3={_fmt(result.precision_at_3)}  r@3={_fmt(result.recall_at_3)}"
        )
    lines.append("")
    lines.append("-" * 78)
    lines.append("总体")
    lines.append("-" * 78)
    lines.append(f"precision@1 = {_fmt(stats['precision_at_1'])}")
    lines.append(f"precision@3 = {_fmt(stats['precision_at_3'])}")
    lines.append(f"recall@3    = {_fmt(stats['recall_at_3'])}")
    lines.append(
        f"（仅正例）precision@1 = {_fmt(stats['positive_precision_at_1'])}  "
        f"precision@3 = {_fmt(stats['positive_precision_at_3'])}  "
        f"recall@3 = {_fmt(stats['positive_recall_at_3'])}"
    )
    lines.append(f"（仅负例）误召回率 = {_fmt(stats['negative_false_positive_rate'])}  ({stats['negatives']} 条负例)")
    lines.append("")
    lines.append("-" * 78)
    lines.append("按形态分组（批 C 的输入：哪种查询形态吃亏）")
    lines.append("-" * 78)
    by_shape: dict[str, list[QueryResult]] = {}
    for result in results:
        by_shape.setdefault(result.shape, []).append(result)
    for shape in sorted(by_shape):
        group = by_shape[shape]
        lines.append(
            f"    {shape}: n={len(group)}  "
            f"p@1={_fmt(_mean([r.precision_at_1 for r in group]))}  "
            f"p@3={_fmt(_mean([r.precision_at_3 for r in group]))}  "
            f"r@3={_fmt(_mean([r.recall_at_3 for r in group]))}"
        )
    return "\n".join(lines)


def render_json(results: list[QueryResult], stats: dict[str, float]) -> str:
    """机器读报告（批 C 做前后对照时用）。"""
    payload = {
        "corpus": {
            "kind": "synthetic",
            "entries": len(CORPUS_ENTRIES),
            "queries": len(CORPUS_QUERIES),
            "positives": sum(1 for q in CORPUS_QUERIES if q.expected),
            "negatives": sum(1 for q in CORPUS_QUERIES if not q.expected),
            "memory_types": sorted({e.memory_type for e in CORPUS_ENTRIES}),
        },
        "baseline_commit": BASELINE_COMMIT,
        "measured_library_path": MEASURED_LIBRARY_PATH,
        "recall_path": "PersistentMemory._find_keyword (src/agentnodes/kernel/memory/persistent.py:320)",
        "honest_boundary": (
            "合成集：语料由本轮构造，用于检测后续改动前后的回归；"
            "不是生产分布的统计（仓内没有线上查询日志）；语义召回本机不可测。"
        ),
        "overall": stats,
        "queries": [
            {
                "id": r.query_id,
                "text": r.text,
                "shape": r.shape,
                "expected": list(r.expected),
                "retrieved": list(r.retrieved),
                "precision_at_1": r.precision_at_1,
                "precision_at_3": r.precision_at_3,
                "recall_at_3": r.recall_at_3,
            }
            for r in results
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


def run() -> tuple[list[QueryResult], dict[str, float]]:
    """在临时目录里跑一遍完整测量（测完自动清理）。

    Returns:
        (逐条结果, 总体统计)。
    """
    with tempfile.TemporaryDirectory(prefix="agentnodes-memory-baseline-") as tmp:
        memory_dir = Path(tmp)
        mem = PersistentMemory(memory_dir=memory_dir)
        stems = write_corpus(mem)
        freeze_mtimes(memory_dir)
        results = measure(mem, stems)
    return results, overall(results)


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 参数列表（None = 用 sys.argv）。

    Returns:
        0 成功 / 2 用法错误。
    """
    parser = argparse.ArgumentParser(description="测量关键词召回基线（合成集；用于回归对比，不是生产分布统计）")
    parser.add_argument("--json", action="store_true", help="输出 JSON（批 C 前后对照用）")
    args = parser.parse_args(argv)

    results, stats = run()
    if args.json:
        print(render_json(results, stats))
    else:
        print(render_report(results, stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
