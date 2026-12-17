"""eval 通道的**契约门**：golden tasks 的 toolset / 期望工具必须与工具面对得上。

阶段 3 批 1′ 的「报错门」。**为什么需要这道门**（2026-12-04 实测，**批 1′ 落地前**的现状）：

- golden tasks 的 ``toolset`` 字段用的是**插件 id 命名空间**
  （``factor_analyst`` / ``strategist`` / …），不是 ``TOOLSETS`` 的键
  ⇒ 12 个名字里 **9 个解析失败**；
- ``resolve_toolset`` 对未知名按既有约定 **fail-safe 到 minimal**（3 个工具）
  ⇒ **29 / 47** 条任务静默降级，评分与「工具面」无关；
- 另有 **8 条任务**（**11 次出现**）期望的工具（``compute_factor`` /
  ``factor_analysis`` / …）**不在 21 工具注册面内** ⇒ ``tool_recall`` 恒为 0。
  （「11」是**出现次数**不是任务条数：``compute_factor``4 + ``factor_analysis``3
  + ``get_market_data``2 + ``list_files``1 + ``run_backtest``1。）

上面三条合起来 ⇒ 阶段 3 的判据 2「成功率不下降」**测不出任何东西**，
而且是**静默**的：跑一遍 eval 看着正常，数字却是废的。

**批 1′ 落地后（2026-12-04）**：47 条任务的 ``toolset`` 已逐条改成 ``TOOLSETS`` 名
（原 plugin id 以 ``plugin:<id>`` 标签留痕），**未解析名归零**；那 **8 条**量化域
任务已显式标注 ``evaluated=false`` 并从**评分分母**排除（分母 47 → **39**）。
本门现在守的是「**别再退化回去**」：

- 出现**锚里没有**的未解析 toolset 名 ⇒ 红（新增失配）；
- 受评任务的期望工具不在注册面内 / 不被其 toolset 覆盖 ⇒ 红（``tool_recall`` 恒 <1）；
- 被排除集与锚不一致 ⇒ 红（防增防减）；
- 登记在案的 forbidden 暴露增长 ⇒ 红（评分噪声）；
- ``resolve_toolset`` 默认路径的 fail-safe 语义变化 ⇒ 红（§9.4-3 未裁决，行为不得变）。

**锚**：`tests/baselines/eval_golden_anchor.json`（纯「名字 → 次数」映射）。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from agentnodes.evals import scorecard as _scorecard_mod
from agentnodes.evals.scorecard import load_golden_tasks
from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.tools.toolsets import TOOLSETS

# 运行时资源目录用**目标模块的 __file__** 定位，不数 parent 层数
# （见 scripts/arch/check_path_literals.py 的修复方向；tests/test_eval_scorecard.py
# 用的是同一惯例）。
GOLDEN = Path(_scorecard_mod.__file__).parent / "golden_tasks.jsonl"
HELDIN = Path(_scorecard_mod.__file__).parent / "golden_tasks_heldin.jsonl"
ANCHOR = Path(__file__).parent / "baselines" / "eval_golden_anchor.json"


@pytest.fixture(scope="module")
def tasks():
    if not GOLDEN.exists():  # pragma: no cover - 资产缺失属安装问题
        pytest.skip(f"golden tasks 资产缺失: {GOLDEN}")
    return load_golden_tasks(GOLDEN)


@pytest.fixture(scope="module")
def anchor():
    if not ANCHOR.exists():  # pragma: no cover - 锚缺失属安装问题
        pytest.fail(
            f"契约基线缺失: {ANCHOR}\n"
            "  它记录的是「当前已知」的失配集合，缺了门禁就无从判断增长。"
        )
    return json.loads(ANCHOR.read_text(encoding="utf-8"))


def _unresolved_toolsets(tasks) -> dict[str, int]:
    """解析失败的 toolset 名 → 受影响任务数。

    判据与 ``toolsets.resolve_toolset`` 的语义**逐条对齐**：
    ``None`` / ``full`` / ``all`` / ``none`` → 不过滤；已定义的键 → 该列表；
    **未知名 → minimal（fail-safe）**。所以「未解析」= 名字不在
    ``TOOLSETS`` 且不是那几个通配名。

    （不能用「解析结果是否等于 minimal」来判——显式写 ``minimal`` 的任务
    解析结果也等于 minimal，但它并没有失配。）
    """
    counts: Counter[str] = Counter()
    for t in tasks:
        name = t.toolset
        if not name:
            continue
        key = name.strip().lower()
        if key in ("", "full", "all", "none"):
            continue
        if key not in TOOLSETS:
            counts[name] += 1
    return dict(counts)


def _missing_expected_tools(tasks, registry_tools: set[str]) -> dict[str, int]:
    """期望工具在注册面内不存在的名字 → 出现次数。

    **只算受评集**（``evaluated=True``）——``evaluated=False`` 的任务
    已显式标注为「量化域任务，本仓不评」，它们的期望工具**理应**不在注册面内
    （那是它们被排除的原因），不该再算成「失配」。
    """
    counts: Counter[str] = Counter()
    for t in tasks:
        if not t.evaluated:
            continue
        for tool in t.expected_tools:
            if tool not in registry_tools:
                counts[tool] += 1
    return dict(counts)


def _not_evaluated(tasks) -> dict[str, str]:
    """被排除的任务 id → 排除原因。"""
    return {t.id: t.not_evaluated_reason for t in tasks if not t.evaluated}


def test_plugin_alias_consistency(tasks):
    """**甲**：每条带 ``plugin:<id>`` 标签的任务，其 ``toolset`` 必须落在
    ``PLUGIN_TOOLSET_ALIASES[<id>]`` 的别名元组内。

    这道断言让「映射表」**不是死数据**：任务集里每条插件 id 都必须能
    在映射表里找到自己的落点 ⇒ 映射表与任务集**同步**，改一边必须改另一边。

    同时钉住「映射**不**进默认路径」：``resolve_toolset`` 对未知名仍
    fail-safe 到 minimal ⇒ ``role_factory`` 的 4 个角色行为**零变化**
    （§9.4-3 未裁决）。
    """
    from agentnodes.evals.toolset_aliases import (
        PLUGIN_TOOLSET_ALIASES,
        resolve_plugin_toolset,
    )
    from agentnodes.kernel.agent.tools.toolsets import resolve_toolset

    for t in tasks:
        for tag in t.tags:
            if not tag.startswith("plugin:"):
                continue
            plugin_id = tag.split(":", 1)[1]
            assert plugin_id in PLUGIN_TOOLSET_ALIASES, (
                f"任务 {t.id} 带 plugin:{plugin_id} 标签，但映射表里没有它 ⇒ "
                "任务集与映射表不同步"
            )
            assert t.toolset in PLUGIN_TOOLSET_ALIASES[plugin_id], (
                f"任务 {t.id} 的 toolset={t.toolset!r} 不在 plugin:{plugin_id} "
                f"的别名集 {PLUGIN_TOOLSET_ALIASES[plugin_id]} 内"
            )

    # 映射的默认落点必须是合法 TOOLSETS 键。
    for plugin_id, aliases in PLUGIN_TOOLSET_ALIASES.items():
        assert aliases, f"plugin:{plugin_id} 的别名集为空"
        for name in aliases:
            assert name in TOOLSETS, (
                f"plugin:{plugin_id} 的别名 {name!r} 不是 TOOLSETS 的键"
            )
        assert resolve_plugin_toolset(plugin_id) == aliases[0], (
            f"resolve_plugin_toolset({plugin_id!r}) 应返回默认别名 {aliases[0]!r}"
        )

    # **默认路径不受映射影响**：未知名仍 fail-safe 到 minimal。
    for unknown in ("researcher", "evaluator", "study_reviewer", "study_collector"):
        assert resolve_toolset(unknown) == TOOLSETS["minimal"], (
            f"未知名 {unknown!r} 仍应 fail-safe 到 minimal —— "
            "role_factory 的 4 个角色行为不得因本批改动而变化（§9.4-3 未裁决）"
        )


def test_not_evaluated_set_does_not_grow(tasks, anchor):
    """**丙**：「本仓不评」的排除集必须与锚一致（既不新增也不减少）。

    排除集被**显式登记**（id → 原因）⇒ 有人想把某条量化域任务悄悄放回
    受评集、或把一条正常任务踢出受评集，门禁都会红。
    """
    current = _not_evaluated(tasks)
    known = anchor["not_evaluated_tasks"]
    assert set(current) == set(known), (
        f"排除集与锚不一致：多出 {sorted(set(current) - set(known))}，"
        f"少了 {sorted(set(known) - set(current))}"
    )
    for task_id, reason in current.items():
        assert reason, f"排除任务 {task_id} 没写排除原因"


def test_evaluated_tasks_expected_tools_are_registered(tasks):
    """受评任务的期望工具**必须**都在注册面内 —— 否则 tool_recall 恒 <1，
    评分与「工具面裁剪」无关（判据 2 的前提）。"""
    registry_tools = {t.name for t in build_default_registry().all_tools()}
    offenders = {
        t.id: sorted({e for e in t.expected_tools if e not in registry_tools})
        for t in tasks
        if t.evaluated
        and any(e not in registry_tools for e in t.expected_tools)
    }
    assert not offenders, (
        f"受评任务的期望工具不在注册面内：{offenders}\n"
        "  这些任务的 tool_recall 恒 <1 ⇒ 判据 2 测不出东西。"
    )


def test_evaluated_tasks_toolset_covers_expected_tools(tasks):
    """受评任务的 ``toolset`` 必须**覆盖**它的期望工具 —— 否则该工具
    在被裁剪的注册面里根本拿不到，tool_recall 恒 0。"""
    offenders = {}
    for t in tasks:
        if not t.evaluated or not t.toolset:
            continue
        allowed = set(TOOLSETS[t.toolset]) if t.toolset in TOOLSETS else set()
        missing = sorted({e for e in t.expected_tools if e not in allowed})
        if missing:
            offenders[t.id] = missing
    assert not offenders, (
        f"受评任务的 toolset 没覆盖它的期望工具：{offenders}"
    )


def test_forbidden_exposure_does_not_grow(tasks, anchor):
    """**登记在案的 forbidden 暴露**不得增长。

    背景：``forbidden_tools`` 罚的是**实际调用**（``violations = used ∩ forbidden``），
    不是「工具集里有没有它」。但若被禁的工具就在工具集里，模型就**可能**误用
    ⇒ 评分噪声上升。所以「哪些任务暴露了被禁工具」要**显式登记**，
    增长即红（新任务不该无意识地新增暴露）。

    已知的 2 条无解暴露（``write-strategy-file`` / ``write-then-diff``）：
    两者都**要** ``write``，而 ``TOOLSETS`` 里**每个含 write 的集都同时含
    ``run_bg_command``**（``chat`` / ``coder`` / ``general``）⇒
    「要 write 且禁 run_bg_command」在当前工具集表上**无解**。
    这两条是任务集自身的取舍，不是映射错误。
    """
    registry_tools = {t.name for t in build_default_registry().all_tools()}
    current: dict[str, list[str]] = {}
    for t in tasks:
        if not t.evaluated or not t.toolset or t.toolset not in TOOLSETS:
            continue
        allowed = set(TOOLSETS[t.toolset])
        exposed = sorted(
            {f for f in t.forbidden_tools if f in registry_tools} & allowed
        )
        if exposed:
            current[t.id] = exposed

    known = anchor.get("forbidden_exposure", {})
    grew = {
        tid: {"current": current[tid], "known": known.get(tid)}
        for tid in current
        if sorted(known.get(tid, [])) != sorted(current[tid])
    }
    assert not grew, (
        f"被禁工具的暴露面变了（当前 vs 锚）：{grew}\n"
        "  新暴露会让评分出现本可避免的违规噪声；确需变更请先更新锚并说明理由。"
    )


def test_unresolved_toolsets_do_not_grow(tasks, anchor):
    """未解析的 toolset 名不得新增，计数不得超过锚。"""
    current = _unresolved_toolsets(tasks)
    known = anchor["unresolved_toolsets"]

    new_names = sorted(set(current) - set(known))
    assert not new_names, (
        f"新增了 {len(new_names)} 个解析失败的 toolset：{new_names}\n"
        "  这些名字会 fail-safe 到 minimal（3 个工具）⇒ 相关任务的评分失真。\n"
        "  修法见 docs/design/agent-stage3-tool-surface-plan-20261204.md §9.3 批 1′。"
    )

    grew = {n: (current[n], known[n]) for n in current if current[n] > known[n]}
    assert not grew, f"未解析 toolset 的影响面变大了（当前 vs 锚）：{grew}"

    total = sum(current.values())
    limit = anchor["unresolved_toolset_tasks_total"]
    assert total <= limit, (
        f"受未解析 toolset 影响的任务数变多了：{total} > 锚 {limit}"
    )
    if total < limit:
        print(
            f"[note] 未解析 toolset 影响的任务数 {total} < 锚 {limit} —— "
            "可以把 tests/baselines/eval_golden_anchor.json 的锚下调"
        )


def test_missing_expected_tools_do_not_grow(tasks, anchor):
    """期望工具在注册面内不存在的情况不得新增或变多。"""
    registry_tools = {t.name for t in build_default_registry().all_tools()}
    current = _missing_expected_tools(tasks, registry_tools)
    known = anchor["missing_expected_tools"]

    new_names = sorted(set(current) - set(known))
    assert not new_names, (
        f"新增了 {len(new_names)} 个注册面内不存在的期望工具：{new_names}\n"
        "  这些任务的 tool_recall 恒为 0 ⇒ 评分不反映工具面裁剪的效果。"
    )

    grew = {n: (current[n], known[n]) for n in current if current[n] > known[n]}
    assert not grew, f"注册面外期望工具的出现次数变多了（当前 vs 锚）：{grew}"

    total = sum(current.values())
    limit = anchor["missing_expected_tool_occurrences_total"]
    assert total <= limit, (
        f"注册面外期望工具的出现次数变多了：{total} > 锚 {limit}"
    )
    if total < limit:
        print(
            f"[note] 注册面外期望工具出现次数 {total} < 锚 {limit} —— "
            "可以把 tests/baselines/eval_golden_anchor.json 的锚下调"
        )


def test_golden_and_heldin_files_are_identical():
    """两份 golden tasks 必须内容一致（否则「用哪份」变成隐式选择）。

    ``golden_tasks.jsonl``（eval 入口默认读它）与 ``golden_tasks_heldin.jsonl``
    是 manifest 里的 held-in 集；实测两者内容完全相同。
    """
    if not HELDIN.exists():  # pragma: no cover - 资产缺失属安装问题
        pytest.skip(f"held-in 资产缺失: {HELDIN}")
    assert GOLDEN.read_text(encoding="utf-8") == HELDIN.read_text(encoding="utf-8"), (
        "golden_tasks.jsonl 与 golden_tasks_heldin.jsonl 内容不一致 —— "
        "eval 入口默认读前者，若两者不同则「跑的是哪一份」成了隐式选择"
    )
