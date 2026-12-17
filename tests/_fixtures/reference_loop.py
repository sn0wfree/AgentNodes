"""参照实现（reference loop）——「最朴素的 agent」语义的可执行说明书。

**M3 阶段 1 B2**（docs/design/agent-stage1-bare-loop-plan-20261202.md §3 B2）：
约百行、零外部机制（无事件总线 / DB / gateway / 权限 / 网络 / 重试），
输入场景 → 输出与 ``LoopResult`` 同形的结果 + messages 投影。
文档与它不一致时以它为准（并回头改文档）。

**工具语义单源**：参照实现**直接调用生产 registry 的真实工具对象**，
并复用生产管线的两个纯函数（``classify_tool_output`` /
``render_history_output``，``kernel/agent/runtime/tool_exec.py``）——
工具结果 → tool 消息 content 的转换与生产逐字节一致。因此参照实现
只承载**循环骨架语义**（消息序列 / 终止原因 / 迭代计数），工具语义
不产生第二事实源。

**与生产的有意语义差异**（登记于
``test_bare_loop_differential.py::ALLOWED_DIFFS``）：
- 无预算（预算判定是 bare/参照显式关闭的外围机制）；
- 无工具重试（生产对 transient 异常重试 2 次——差分场景 5 刻意用
  非 transient 异常避开该差异）。
"""

from __future__ import annotations

import json
from typing import Any

from agentnodes.kernel.agent.runtime.tool_exec import render_history_output

#: 与 ``kernel/agent/loop/tools.py:25`` 的 ``_TOOL_RESULT_HISTORY_MAX``
#: 同源（30000）——tool 消息 content 的截断口径必须一致。
_TOOL_RESULT_HISTORY_MAX = 30_000


def _execute_tool(registry: Any, tc: Any, workspace: Any = None) -> str:
    """执行一个 tool_call → 生产同形的 tool 消息 content。

    **走生产的公开入口 ``tool.invoke(kwargs)``**（``tools/core.py:606``）：
    参数规整（``_coerce_params``）+ 签名分派（``_dispatch``：v2 工具吃
    ctx、legacy 吃 **kwargs）+ 结构化错误 JSON——全部与生产**同一代码**，
    工具语义严格单源（这是参照实现"零第二事实源"的关键）。

    kwargs 构建复用 ``runtime/tool_exec.build_tool_kwargs``（workspace/
    ctx 注入；ctx 只带 workspace——差分场景的工具只读 workspace）。
    """
    from agentnodes.kernel.agent.runtime.tool_exec import build_tool_kwargs
    from agentnodes.kernel.agent.tools.core import ToolContext

    tool = registry.get(tc.name)
    if tool is None:
        return json.dumps(
            {"status": "error", "error": f"tool {tc.name} not found"},
            ensure_ascii=False,
        )
    ctx = ToolContext(workspace=workspace) if workspace is not None else None
    kwargs = build_tool_kwargs(tc.arguments or {}, workspace=workspace, ctx=ctx)
    output = tool.invoke(kwargs)
    # 与生产 loop/tools.py:328 同位：invoke 返回值 → LLM 视图渲染
    return render_history_output(output, max_chars=_TOOL_RESULT_HISTORY_MAX)


def project_messages(messages: list[dict[str, Any]]) -> list[tuple]:
    """messages → 可比较投影（assistant 展开其 tool_call id 集合）。

    **跳过 ``system``**：system prompt 是"环境"（同一 registry → 同一
    prompt，三侧同源），不是循环骨架语义的一部分；且 bare/生产 的
    messages 带 system 而参照实现不带——投影统一丢弃以对齐。
    """
    out: list[tuple] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "assistant":
            tcs = m.get("tool_calls") or []
            ids = tuple(
                tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None)
                for tc in tcs
            )
            out.append(("assistant", m.get("content") or "", ids))
        else:
            out.append((role, m.get("content") or ""))
    return out


def reference_run(
    task: str,
    responses: list[Any],
    registry: Any,
    *,
    max_iterations: int = 5,
    workspace: Any = None,
) -> dict[str, Any]:
    """跑参照循环：假模型按序取响应，真工具执行，纯内存。

    语义（=「最朴素的 agent」契约，见
    ``agent-stage1-bare-loop-plan-20261202.md`` §2）：
    - 每轮：append assistant（含 tool_calls）→ 无 tool_calls 即文本终答
      （``stop``）→ 有则逐个执行工具、append tool 消息、进下一轮；
    - 轮次耗尽（``max_iter``）→ answer 填兜底文案（与生产
      ``endings.handle_max_iter`` 同文案）；**调用方须让
      ``max_iterations`` 同时等于生产的构造参数**——生产兜底文案读
      ``loop.max_iterations``（构造参数）而非 effective 值（既有
      文案缺陷，见方案 §9.2），参照实现按传入值填充，两边对齐即一致；
    - ``success`` = ``finished_reason in ("stop", "max_iter") and answer``
      （与 ``LoopResult.success`` 同式）。
    """
    messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
    iterations = 0
    tool_calls_made = 0
    finished = "max_iter"
    answer = ""
    for idx, resp in enumerate(responses[:max_iterations], start=1):
        iterations = idx
        tc_dicts = [tc.to_dict() for tc in resp.tool_calls]
        messages.append({
            "role": "assistant", "content": resp.content,
            "tool_calls": tc_dicts,
        })
        if not resp.tool_calls:
            answer = resp.content
            finished = "stop"
            break
        for tc in resp.tool_calls:
            tool_calls_made += 1
            messages.append({
                "role": "tool", "tool_call_id": tc.id,
                "content": _execute_tool(registry, tc, workspace),
            })
    if finished == "max_iter":
        answer = f"Reached max_iterations={max_iterations} without a final answer."
    success = finished in ("stop", "max_iter") and bool(answer)
    return {
        "answer": answer,
        "finished_reason": finished,
        "iterations": iterations,
        "tool_calls_made": tool_calls_made,
        "success": success,
        "messages": project_messages(messages),
    }


__all__ = ["project_messages", "reference_run"]
