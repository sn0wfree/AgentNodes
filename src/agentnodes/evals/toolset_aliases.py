"""**插件 id → 工具集** 的映射（阶段 3 批 1′ 裁决「甲」）。

**为什么住在 eval 层，不在 kernel**：``kernel/`` 有一道**业务名词清零门禁**
（``scripts/arch/check_kernel_nouns.py``：kernel 里出现 factor / backtest /
sharpe 这类量化词即红，处置是「迁到 apps/，不要加豁免」）。
本表的内容**整体是量化业务语义**（插件 id 就是 ``apps/agent_plugins/quant.py``
里的那些 id），放在 kernel 会被那道门禁判为业务泄漏。

而它又不能放到 ``apps/``：eval 通道在 L3，``apps/`` 在 L2，
**L3 反向 import L2 是上行违规**（层归属检查会拦）。

⇒ 结论：**映射表属于 eval 通道自己的资产**——它服务的对象就是
``golden_tasks.jsonl`` 里那 47 条任务的 ``toolset`` 字段。
放在 ``evals/`` 既不污染 kernel、也不产生上行依赖。

**它解决什么问题**：``apps/agent_plugins/quant.py`` 的插件 id 与
``kernel/agent/tools/toolsets.py`` 的 ``TOOLSETS`` 键**不是同一套命名空间**
⇒ 插件 id 在 ``TOOLSETS`` 里没有对应项 ⇒ 按插件 id 解析只会
**fail-safe 到 minimal**（3 个工具），而且**静默**：调用方拿到的是一个
「能跑但没工具」的集合。这张表把「插件 id 想要的工具面」显式写下来。

**⚠️ 刻意不进 ``resolve_toolset`` 的默认路径**：
``kernel/agent/factory/role_factory.py::_get_tool_whitelist`` 直接调它；
若这里被默认采纳，``researcher`` / ``evaluator`` / ``study_*`` 4 个角色的
工具面会**连带改变**——而「这 4 个角色要不要补齐工具集」是**未裁决**项
（见 ``docs/design/agent-stage3-tool-surface-plan-20261204.md`` §9.4-3）。
⇒ 本表**只**在 eval 侧生效，其余调用面行为**零变化**。

**取值口径**：每个值都必须是 ``TOOLSETS`` 的键；元组而非单值——
同一插件 id 下个别任务的 ``expected_tools`` / ``forbidden_tools`` 可能互斥
（例：``strategist`` 组里「要 write」与「禁 write」并存）⇒ 允许备选集，
**第一个元素是默认/推荐值**。
"""
from __future__ import annotations

from agentnodes.kernel.agent.tools.toolsets import TOOLSETS

#: 插件 id → 可用的 ``TOOLSETS`` 键（第一个是默认）。
PLUGIN_TOOLSET_ALIASES: dict[str, tuple[str, ...]] = {
    # 研究类：只读 + 历史 + 检索（量化因子/IC/回撤诊断都属「读数据看结论」）。
    "factor_analyst": ("explorer",),
    "data_quality": ("explorer",),
    "attribution_analyst": ("explorer",),
    "backtest_diagnostics": ("explorer",),
    # 评审类：读 + 历史 + diff（风控/评估/反过拟合都属「审已有产出」）。
    "risk_controller": ("critic",),
    "evaluator": ("critic",),
    "anti_overfit_analyst": ("critic",),
    # 策略类：默认 ``coder``（要 write + git_diff）；
    # ``critic`` 是**备选**——``git-diff-only`` 那条禁 write ⇒ 不能用含 write 的集。
    # 注：**每个含 write 的集都同时含 ``run_bg_command``** ⇒「要 write 且禁
    # run_bg_command」在当前工具集表上无解，该暴露已登记在
    # ``tests/baselines/eval_golden_anchor.json`` 的 ``forbidden_exposure`` 里。
    "strategist": ("coder", "critic"),
    # 采集类：需要历史 + 读。
    "study_collector": ("explorer",),
}


def resolve_plugin_toolset(name: str | None) -> str | None:
    """**eval 侧专用**：把插件 id 解析成 ``TOOLSETS`` 的键。

    与 ``toolsets.resolve_toolset`` 的区别（**刻意不同**）：

    - 本函数**只**认「``TOOLSETS`` 的键」或「:data:`PLUGIN_TOOLSET_ALIASES`
      里的插件 id」；其余名字返回 ``None``（**不** fail-safe 到 minimal——
      调用方要能区分「解析到了」与「没解析到」，否则失配会重新变成静默的）。
    - 插件 id 取其**默认集**（元组第一个）；要选备选集时由调用方按任务约束自选。
    - 本函数**不**被 ``resolve_toolset`` 调用 ⇒ ``role_factory`` 等默认调用面
      的行为**零变化**（§9.4-3 未裁决）。
    """
    if not name:
        return None
    key = name.strip().lower()
    if key in TOOLSETS:
        return key
    alias = PLUGIN_TOOLSET_ALIASES.get(key)
    return alias[0] if alias else None


__all__ = ["PLUGIN_TOOLSET_ALIASES", "resolve_plugin_toolset"]
