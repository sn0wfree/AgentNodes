# -*- coding: utf-8 -*-
"""阶段 4 批 C · 召回过滤链的**失败断言集**（只写测试，不写实现）。

目标语义来自 ``docs/design/agent-next-round-plan-20261204.md`` §9.3：
过滤顺序 **作用域 → 时效 → 否定优先 → 冲突消解**；验收 = 批 B 的基线数字
过滤前后逐条对照，允许下降，但每条下降都要能归因到具体过滤规则。

写法遵循两条测试纪律：
- **R-009**：每条红测试先带「现状机器在岗」的正向前提断言（无过滤路径确实
  命中、字段确实读回、批 B 锚点确实成立），失败时能定位到过滤链而不是语料；
- **R-010**：未实现的目标状态用 ``xfail(strict=True, raises=AssertionError)``
  钉住；实现落地后 XPASS 变红，强制摘 marker。

隔离：只用 ``tmp_path`` + 直接构造 frontmatter / 库自己的 ``add``，禁语义路径，
不联网、不写 ``~/.agentnodes/memory``。
"""
from __future__ import annotations

import importlib.util
import inspect
import os
import sys
import time
from pathlib import Path

import pytest

from agentnodes.kernel.memory import persistent as persistent_module
from agentnodes.kernel.memory.persistent import PersistentMemory

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

#: 固定 mtime：与批 B 同口径，把 wall-clock 从排序里摘掉。
FIXED_MTIME = 1_700_000_000.0
PAST_EPOCH = 1_600_000_000.0
FUTURE_EPOCH = 2_000_000_000.0
PAST_ISO = "2020-01-01T00:00:00Z"
PAST_ISO_EPOCH = 1_577_836_800.0

#: 目标 API 可能接纳 scope 集合的参数名。探测只查签名，绝不把 TypeError
#: 吞成 xfail（R-010 要求 ``raises=AssertionError``）。
_SCOPE_PARAM_NAMES = (
    "scopes", "scope", "query_scopes", "query_scope", "scope_set", "query_scope_set", "allowed_scopes",
)

#: ⑤ 的前后对照：只给批 B 语料里会造成误召回的条目打过滤标签，不碰打分字段。
#: user_editor_pref 同时在 Q1 是期望命中 —— Q1 的下降也允许，归因到时效。
DELTAS = {
    "user_editor_pref": {"expires_at": PAST_EPOCH},
    "user_timezone": {"scope": "project-internal"},
    "project_stage4_memory": {"scope": "project-internal"},
}
QUERY_SCOPES = {"project-public"}

#: 批 B 锚点（逐字复制 tests/test_memory_recall_baseline.py 的逐条命中顺序）。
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


def _load_script(name: str):
    """按批 B 的写法加载 scripts/ 下的测量脚本。"""
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def baseline_script():
    return _load_script("eval_memory_recall_baseline")


@pytest.fixture
def mem(tmp_path):
    """指向 tmp_path 的库实例——不碰全局 home。"""
    return PersistentMemory(memory_dir=tmp_path)


def _write_entry(
    memory_dir: Path, filename: str, *, title: str, description: str, body: str = "",
    scope: str = "", expires_at: object = None, negation: bool = False,
) -> Path:
    """直接构造 frontmatter（含批 A 三字段），mtime 钉死，返回文件路径。"""
    path = memory_dir / filename
    expires_text = "" if expires_at is None else str(expires_at)
    text = (
        "---\n"
        f"name: {title}\n"
        f"description: {description}\n"
        "type: project\n"
        f"scope: {scope}\n"
        f"expires_at: {expires_text}\n"
        f"negation: {'true' if negation else 'false'}\n"
        "---\n\n"
        f"{body}\n"
    )
    path.write_text(text, encoding="utf-8")
    os.utime(path, (FIXED_MTIME, FIXED_MTIME))
    return path


def _no_semantic(*_args, **_kwargs):
    """离线替身：禁掉语义路径（批 B 的不可复现源）。"""
    return []


def _recall(mem, query: str, *, scopes=None, max_results: int = 5):
    """走召回路径；实现接纳 scope 参数就传进去，否则退回当前无过滤关键词路径。

    退回分支让「未实现」以 AssertionError 失败（R-010 的 raises），而不是以
    TypeError / 网络错误失败；探测只查签名，不吞异常。
    """
    mem._find_semantic = _no_semantic
    entries = mem._scan_entries()
    if scopes is not None:
        keyword_params = inspect.signature(mem._find_keyword).parameters
        relevant_params = inspect.signature(mem.find_relevant).parameters
        for name in _SCOPE_PARAM_NAMES:
            if name in keyword_params:
                return mem._find_keyword(query, entries, max_results, **{name: scopes})
            if name in relevant_params:
                return mem.find_relevant(query, max_results=max_results, **{name: scopes})
    return mem._find_keyword(query, entries, max_results)


# ── 正向前提组（必须一直绿：证明「现状机器在岗」）────────────────────────


class TestPositivePremises:
    """必须一直绿的现状在岗组（R-009）/ R-010 的反面：这里的断言不摘标。

    过滤链落地后本组仍须绿——若哪天它们跟着红，说明改坏的是语料或读取路径，
    不是过滤目标状态；目标状态全部由下面的 strict xfail 组钉住。
    """

    def test_keyword_recall_hits_without_filter(self, mem, tmp_path):
        """R-009 前提：无过滤的关键词路径仍能命中声明主题，否则后续红测试是空集合。"""
        _write_entry(
            tmp_path, "user_editor.md",
            title="用户偏好 VS Code 作为主编辑器",
            description="用户本地开发主要使用 VS Code",
            body="用户习惯在 VS Code 里阅读 Python 代码。",
        )
        _write_entry(
            tmp_path, "user_lunch.md",
            title="用户午餐偏好 轻食",
            description="用户中午通常吃轻食沙拉",
            body="工作日午餐常点沙拉。",
        )
        titles = [e.title for e in mem._find_keyword("用户用什么编辑器", mem._scan_entries(), 5)]
        assert "用户偏好 VS Code 作为主编辑器" in titles, "前提失败：关键词路径连主题条目都没命中"
        assert titles[0] == "用户偏好 VS Code 作为主编辑器", "前提失败：主题条目未排首位"

    def test_batch_b_baseline_numbers_still_hold(self, baseline_script):
        """R-009 前提：批 B 基线数字在岗，证明「过滤前后对照」的 before 半边可信。"""
        _, stats = baseline_script.run()
        assert stats["precision_at_1"] == 0.625
        assert stats["negative_false_positive_rate"] == pytest.approx(2 / 3, abs=1e-12)

    def test_three_fields_readback_from_frontmatter(self, mem, tmp_path):
        """批 A 已落地：epoch 时效 + scope + negation 逐字读回（绝对值）。"""
        _write_entry(
            tmp_path, "alpha.md",
            title="Alpha 编辑器配置",
            description="项目 alpha 的编辑器配置",
            scope="project-alpha",
            expires_at=FUTURE_EPOCH,
            negation=True,
        )
        entry = mem.find("Alpha 编辑器配置")
        assert entry is not None
        assert entry.scope == "project-alpha"
        assert entry.expires_at == FUTURE_EPOCH
        assert entry.negation is True

    def test_iso_expires_at_readback_from_frontmatter(self, mem, tmp_path):
        """批 A 已落地：ISO-8601 写法也接受，读回为 epoch 秒（绝对值）。"""
        _write_entry(
            tmp_path, "iso.md",
            title="ISO 时效条目",
            description="ISO-8601 写法",
            expires_at=PAST_ISO,
        )
        entry = mem.find("ISO 时效条目")
        assert entry is not None
        assert entry.expires_at == PAST_ISO_EPOCH

    def test_legacy_entry_keeps_defaults(self, mem, tmp_path):
        """批 A 兼容旧条目：缺三字段时缺省值必须复现旧行为。"""
        path = tmp_path / "legacy.md"
        path.write_text(
            "---\nname: 旧条目\ndescription: 没有三字段\ntype: project\n---\n\n正文。\n",
            encoding="utf-8",
        )
        entry = mem.find("旧条目")
        assert entry is not None
        assert entry.scope == ""
        assert entry.expires_at is None
        assert entry.negation is False

    def test_filter_chain_tests_never_touch_user_home(self, monkeypatch, tmp_path):
        """隔离前提：本文件的召回链测试不得写全局 home（沿用批 B 的守门断言）。"""
        forbidden = tmp_path / "user-home" / ".agentnodes" / "memory"
        monkeypatch.setattr(persistent_module, "MEMORY_BASE", forbidden)
        local = PersistentMemory(memory_dir=tmp_path / "local")
        _write_entry(
            tmp_path / "local", "isolated.md",
            title="隔离条目", description="只在 tmp_path 里",
        )
        _recall(local, "隔离")
        assert not forbidden.exists()
        assert not forbidden.parent.exists()


# ── ① 作用域过滤（§9.3 第一环）────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ①：作用域过滤未落地（§9.3）")
def test_scope_filter_drops_out_of_scope_and_keeps_global(mem, tmp_path):
    """① 作用域过滤 · R-010 strict xfail / R-009 前提。

    目标语义（§9.1/§9.3）：查询携带的 scope 集合必须包含条目 scope；不在集合
    里的条目不得召回，空 scope 条目对任何查询可见（同一断言里一起钉，避免
    「空 scope 可见」在未实现状态下恒真导致 XPASS）。
    """
    _write_entry(
        tmp_path, "alpha_scope.md",
        title="Alpha 编辑器偏好", description="项目 alpha 的编辑器配置", scope="project-alpha",
    )
    _write_entry(
        tmp_path, "global_scope.md",
        title="通用编辑器偏好", description="任何项目都适用的编辑器配置", scope="",
    )
    query = "编辑器 配置"
    unfiltered = [e.title for e in mem._find_keyword(query, mem._scan_entries(), 5)]
    assert set(unfiltered) == {"Alpha 编辑器偏好", "通用编辑器偏好"}, "前提失败：两条候选未同时命中"

    excluded = [e.title for e in _recall(mem, query, scopes={"project-beta"})]
    assert "Alpha 编辑器偏好" not in excluded, "查询 scope 不含条目 scope，条目仍被召回"
    assert "通用编辑器偏好" in excluded, "空 scope 条目应对任何查询可见"

    included = [e.title for e in _recall(mem, query, scopes={"project-alpha"})]
    assert "Alpha 编辑器偏好" in included, "查询 scope 含条目 scope 时条目应被召回"


# ── ② 时效过滤（§9.3 第二环）──────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ②：epoch 时效过滤未落地（§9.3）")
def test_expired_epoch_entry_dropped_but_file_preserved(mem, tmp_path):
    """② 时效过滤（epoch 秒）· R-010 strict xfail / R-009 前提。

    目标语义：expires_at 已过的条目不参与召回；但数据层只读——文件既不删除
    也不改写（frontmatter 逐字不变）。
    """
    expired = _write_entry(
        tmp_path, "epoch_expired.md",
        title="临时编辑器偏好", description="临时项目的编辑器配置", expires_at=PAST_EPOCH,
    )
    _write_entry(
        tmp_path, "epoch_fresh.md",
        title="长期编辑器偏好", description="长期项目的编辑器配置", expires_at=FUTURE_EPOCH,
    )
    original = expired.read_text(encoding="utf-8")
    entries = mem._scan_entries()
    expired_entry = next(e for e in entries if e.path == expired)
    assert expired_entry.expires_at == PAST_EPOCH, "前提失败：epoch 时效字段未读回"
    unfiltered = [e.title for e in mem._find_keyword("编辑器 配置", entries, 5)]
    assert expired_entry.title in unfiltered, "前提失败：关键词路径未命中过期条目"

    titles = [e.title for e in _recall(mem, "编辑器 配置")]
    assert expired_entry.title not in titles, "已过期条目仍参与召回"
    assert "长期编辑器偏好" in titles, "未过期条目应保留"
    assert expired.read_text(encoding="utf-8") == original, "过期条目的文件被删除或改写"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ②：ISO-8601 时效过滤未落地（§9.3）")
def test_expired_iso_entry_dropped_but_file_preserved(mem, tmp_path):
    """② 时效过滤（ISO-8601）· R-010 strict xfail / R-009 前提。

    目标语义同上一例，但时效写成 ``2020-01-01T00:00:00Z``：解析器读回的
    epoch 值与 epoch 写法必须走同一条过滤规则；文件同样不许删/改。
    """
    expired = _write_entry(
        tmp_path, "iso_expired.md",
        title="临时编辑器方案", description="临时项目的编辑器方案", expires_at=PAST_ISO,
    )
    _write_entry(
        tmp_path, "iso_fresh.md",
        title="长期编辑器方案", description="长期项目的编辑器方案", expires_at=FUTURE_EPOCH,
    )
    original = expired.read_text(encoding="utf-8")
    entries = mem._scan_entries()
    expired_entry = next(e for e in entries if e.path == expired)
    assert expired_entry.expires_at == PAST_ISO_EPOCH, "前提失败：ISO 时效字段读回值不对"
    unfiltered = [e.title for e in mem._find_keyword("编辑器 方案", entries, 5)]
    assert expired_entry.title in unfiltered, "前提失败：关键词路径未命中过期条目"

    titles = [e.title for e in _recall(mem, "编辑器 方案")]
    assert expired_entry.title not in titles, "ISO 写法的已过期条目仍参与召回"
    assert "长期编辑器方案" in titles, "未过期条目应保留"
    assert expired.read_text(encoding="utf-8") == original, "过期条目的文件被删除或改写"


# ── ③ 否定优先（§9.3 第三环）──────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ③：否定优先未落地（§9.3）")
def test_negation_entry_wins_over_positive_on_conflict(mem, tmp_path):
    """③ 否定优先 · R-010 strict xfail / R-009 前提。

    目标语义：文档 §9.3 只给了「否定优先」四个字，没有更精确的排序/压制定义，
    因此这里按**字面目标**断言：同一查询冲突时 negation=True 条目被保留且排在
    正面条目之前（正面条目被压制或排序靠后）。前提先证明无过滤时正面条目因
    词面分更高而排首位，保证「冲突」场景真的成立。
    """
    _write_entry(
        tmp_path, "positive.md",
        title="Force Push 操作指南", description="force push 到远端",
        body="按流程执行。",
    )
    _write_entry(
        tmp_path, "negative.md",
        title="远端操作禁令", description="不要 force", negation=True,
        body="禁止强行覆盖远端历史。",
    )
    unfiltered = [e.title for e in mem._find_keyword("force push", mem._scan_entries(), 5)]
    assert unfiltered[0] == "Force Push 操作指南", "前提失败：正面条目未因词面分更高排首位"
    assert "远端操作禁令" in unfiltered, "前提失败：否定条目未进入候选集"

    titles = [e.title for e in _recall(mem, "force push")]
    assert titles[0] == "远端操作禁令", "否定条目应优先于正面条目（§9.3 字面目标）"
    positive_rank = titles.index("Force Push 操作指南") if "Force Push 操作指南" in titles else len(titles)
    assert positive_rank > titles.index("远端操作禁令"), "正面条目未被压制/排序靠后"


# ── ④ 冲突消解（§9.3 第四环）──────────────────────────────────────────────


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ④：冲突消解的确定性顺序未落地（§9.3）")
def test_conflict_resolution_applies_filters_in_deterministic_order(mem, tmp_path):
    """④ 冲突消解 · R-010 strict xfail / R-009 前提。

    目标语义：同一查询上多规则同时命中时按 作用域 → 时效 → 否定优先 → 冲突
    消解 的顺序处理，结果可观察且可重复。构造四条候选：超范围、已过期、普通
    正面、否定；目标态先按 scope/时效剔掉前两条，再由否定优先把否定条目排在
    正面条目之前，重复调用得到同一序列。
    """
    _write_entry(
        tmp_path, "a_scope.md",
        title="Force Push 例外清单", description="force push 例外配置", scope="project-alpha",
    )
    _write_entry(
        tmp_path, "b_expired.md",
        title="Force Push 旧记录", description="force push 历史记录", expires_at=PAST_EPOCH,
    )
    _write_entry(
        tmp_path, "d_positive.md",
        title="Force Push 操作指南", description="force push 到远端",
    )
    _write_entry(
        tmp_path, "c_negation.md",
        title="远端操作禁令", description="不要 force", negation=True,
    )
    unfiltered = [e.title for e in mem._find_keyword("force push", mem._scan_entries(), 5)]
    assert set(unfiltered) == {
        "Force Push 例外清单", "Force Push 旧记录", "Force Push 操作指南", "远端操作禁令",
    }, "前提失败：四条候选未全部进入召回"
    assert unfiltered.index("Force Push 操作指南") < unfiltered.index("远端操作禁令"), (
        "前提失败：词面分应让正面条目排在否定条目之前"
    )

    first = [e.title for e in _recall(mem, "force push", scopes={"project-beta"})]
    second = [e.title for e in _recall(mem, "force push", scopes={"project-beta"})]
    assert "Force Push 例外清单" not in first, "作用域过滤必须最先剔除超范围条目"
    assert "Force Push 旧记录" not in first, "时效过滤必须剔除已过期条目"
    assert first == ["远端操作禁令", "Force Push 操作指南"], "否定优先后应得到确定的最终序列"
    assert first == second, "同一 query + scope 两次调用顺序必须一致"


# ── ⑤ 批 B 前后对照 · 逐条归因（§9.3 验收）────────────────────────────────


@pytest.fixture
def before_after(baseline_script, tmp_path):
    """同一语料 + 同 8 条查询：before 用批 B 原样语料，after 只加过滤标签。"""
    mod = baseline_script
    before_dir = tmp_path / "before"
    after_dir = tmp_path / "after"
    before_dir.mkdir()
    after_dir.mkdir()
    before_mem = PersistentMemory(memory_dir=before_dir)
    after_mem = PersistentMemory(memory_dir=after_dir)

    before_stems: dict[str, str] = {}
    after_stems: dict[str, str] = {}
    for entry in mod.CORPUS_ENTRIES:
        labels = DELTAS.get(entry.id, {})
        before_path = before_mem.add(
            entry.title, entry.body, memory_type=entry.memory_type, description=entry.description,
        )
        after_path = after_mem.add(
            entry.title, entry.body, memory_type=entry.memory_type, description=entry.description,
            scope=labels.get("scope", ""), expires_at=labels.get("expires_at"),
        )
        before_stems[entry.id] = before_path.stem
        after_stems[entry.id] = after_path.stem
    mod.freeze_mtimes(before_dir)
    mod.freeze_mtimes(after_dir)

    before = mod.measure(before_mem, before_stems)
    stem_to_id = {stem: entry_id for entry_id, stem in after_stems.items()}
    after = {}
    for query in mod.CORPUS_QUERIES:
        hits = _recall(after_mem, query.text, scopes=QUERY_SCOPES, max_results=mod.TOP_K)
        after[query.id] = tuple(stem_to_id[hit.path.stem] for hit in hits)
    return mod, before, after, after_mem


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ⑤：negative_body_mention 误召回未被过滤消除")
def test_negative_body_mention_false_positives_eliminated(before_after):
    """⑤ 前后对照（negative_body_mention 组）· R-010 strict xfail / R-009 前提。

    目标语义：批 B 的 Q6/Q8 是正文顺带提到查询词造成的误召回（p@1 = 0），
    过滤后这两条负例应干净地零命中；before 仍逐字等于批 B 锚点，证明用的
    是同一语料与同查询，下降只能来自过滤规则。
    """
    _, before, after, _ = before_after
    assert [r.retrieved for r in before] == list(EXPECTED_RETRIEVED.values()), "前提失败：before 偏离批 B 锚点"
    by_id = {r.query_id: r for r in before}
    assert by_id["Q6"].shape == "negative_body_mention"
    assert by_id["Q8"].shape == "negative_body_mention"
    assert by_id["Q6"].retrieved == ("user_editor_pref",)
    assert by_id["Q8"].retrieved == ("user_timezone", "user_editor_pref", "project_stage4_memory")

    assert after["Q6"] == (), "Q6 的正文误召回未被过滤消除"
    assert after["Q8"] == (), "Q8 的正文误召回未被过滤消除"


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="批 C ⑤：逐条下降的规则归因未落地")
def test_every_recall_delta_has_a_filter_rule_attribution(before_after):
    """⑤ 前后对照（逐条归因）· R-010 strict xfail / R-009 前提。

    目标语义：允许下降，但每条下降必须能归因到具体规则——被剔的条目在 after
    语料里确实带过期/越界标签；没打标签的条目不得被误剔。前提先把 before
    钉回批 B 的逐条命中顺序，避免「两边同时错成一样」的假绿（R-009）。
    """
    mod, before, after, after_mem = before_after
    assert [r.retrieved for r in before] == list(EXPECTED_RETRIEVED.values()), "前提失败：before 偏离批 B 锚点"
    titles = {entry.id: entry.title for entry in mod.CORPUS_ENTRIES}
    kind = {"expires_at": "expired", "scope": "out_of_scope"}

    for result in before:
        survivors = after[result.query_id]
        dropped = tuple(item for item in result.retrieved if item not in survivors)
        for item in dropped:
            assert item in DELTAS, f"{result.query_id} 的下降 {item} 无过滤标签可归因"
            entry = after_mem.find(titles[item])
            assert entry is not None, f"归因失败：after 语料找不到 {item}"
            if kind[next(iter(DELTAS[item]))] == "expired":
                assert entry.expires_at is not None and entry.expires_at < time.time(), (
                    f"{result.query_id} 的下降 {item} 不是时效过滤造成的"
                )
            else:
                assert entry.scope not in QUERY_SCOPES and entry.scope != "", (
                    f"{result.query_id} 的下降 {item} 不是作用域过滤造成的"
                )
        for item in result.retrieved:
            if item not in DELTAS:
                assert item in survivors, f"{result.query_id} 误剔了没有过滤标签的 {item}"

    # 具体归因样本：Q1 唯一下降走时效，Q3 唯一下降走作用域，Q2/Q4/Q7 零下降。
    assert "user_editor_pref" not in after["Q1"]
    assert "project_stage4_memory" not in after["Q3"]
    for query_id in ("Q2", "Q4", "Q7"):
        assert after[query_id] == EXPECTED_RETRIEVED[query_id], f"{query_id} 的零下降被破坏"
