"""eval 通道的**契约门**：golden tasks 的 toolset / 期望工具必须与工具面对得上。

阶段 3 批 1′ 的「报错门」。**为什么需要这道门**（2026-12-04 实测）：

- golden tasks 的 ``toolset`` 字段用的是**插件 id 命名空间**
  （``factor_analyst`` / ``strategist`` / …），不是 ``TOOLSETS`` 的键
  ⇒ 12 个名字里 **9 个解析失败**；
- ``resolve_toolset`` 对未知名按既有约定 **fail-safe 到 minimal**（3 个工具）
  ⇒ **29 / 47** 条任务静默降级，评分与「工具面」无关；
- 另有 11 条任务期望的工具（``compute_factor`` / ``factor_analysis`` / …）
  **不在 21 工具注册面内** ⇒ ``tool_recall`` 恒为 0。

上面三条合起来 ⇒ 阶段 3 的判据 2「成功率不下降」**测不出任何东西**，
而且是**静默**的：跑一遍 eval 看着正常，数字却是废的。

**这道门不修问题**（修法见
``docs/design/agent-stage3-tool-surface-plan-20261204.md`` §9.3 批 1′，
其中两项需要用户裁决）。它只保证**问题不会继续长大**——方向性基线，
与仓库既有的 ``complexity_anchor.json`` / ``collect_anchor.json`` 同形：

- 出现**锚里没有**的未解析 toolset 名 ⇒ 红（新增失配）；
- 任一计数**超过**锚 ⇒ 红（失配变大）；
- 计数**低于**锚 ⇒ 绿，并提示「可以把锚下调」。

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
    """期望工具在注册面内不存在的名字 → 出现次数。"""
    counts: Counter[str] = Counter()
    for t in tasks:
        for tool in t.expected_tools:
            if tool not in registry_tools:
                counts[tool] += 1
    return dict(counts)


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
