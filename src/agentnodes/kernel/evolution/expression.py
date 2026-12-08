"""ExpressionSnapshot — 一次装配的最小可比较指纹（D8-3）。

**为什么需要它**：D8-1 让评测读取 genome，但“读了”不等于“变了”。
若提案合法却没有改变装配（prompt 角色不匹配、tool_set 相同、skill 名相同），
gate 会以 0 退化通过一个 no-op。ExpressionSnapshot 在跑 LLM 之前比较
“基线 vs 候选”的组件指纹，没有变化就判无效。

**边界**：只存哈希，不存正文；不替代完整 trace snapshot（D8-3 的后续）。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

_EFFECT_COMPONENTS = frozenset({"prompt", "skill", "tool_set", "compaction"})


def _sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha_json(value: Any) -> str:
    return _sha_text(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str))


@dataclass(frozen=True)
class ExpressionSnapshot:
    """某次装配的组件指纹（基线/候选可比）。"""

    role: str
    task_signature: str
    system_prompt_sha256: str
    skill_set_sha256: str
    tool_set_sha256: str
    compact_config_sha256: str

    def digest_for(self, component: str) -> str | None:
        return {
            "prompt": self.system_prompt_sha256,
            "skill": self.skill_set_sha256,
            "tool_set": self.tool_set_sha256,
            "compaction": self.compact_config_sha256,
        }.get(component)

    def changed_from(self, other: "ExpressionSnapshot", component: str) -> bool:
        mine = self.digest_for(component)
        theirs = other.digest_for(component)
        if mine is None or theirs is None:
            return False
        return mine != theirs


def supports_effect_check(component: str) -> bool:
    return component in _EFFECT_COMPONENTS


def snapshot(
    role: str, task_signature: str, *, workspace: Any | None = None
) -> ExpressionSnapshot:
    """按当前 active genome 计算装配指纹。

    prompt 用 ``assemble_loop_parts`` 的真实渲染结果；skill/tool/compaction
    用 ``resolve_harness`` 的生效配置。失败向上抛，由调用方判无效。

    :param workspace: 读哪个 workspace 的生效配置。多 workspace 进程中
        必须传——否则无归属读取是歧义的，基线与候选都会读到空配置，
        效果检查会把所有提案误判为 no-op。
    """
    from agentnodes.kernel.agent.factory.harness_resolver import resolve_harness
    from agentnodes.kernel.agent.loop.assembly import assemble_loop_parts

    assembly = assemble_loop_parts(
        role=role,
        registry=None,
        workspace=workspace,
        task_signature=task_signature,
    )
    # **这里保留 resolve_harness，不改走 assemble()**：本函数算的是「提案效果核验」的
    # **提案侧视角**（基因域原始覆盖字典），而 assemble() 给的是生效后的
    # CompactConfig 实例——两者口径不同（见下方 effective_overrides 的轴过滤）。
    cfg = resolve_harness(task_signature, workspace=workspace)
    skills = None if cfg.skill_set is None else sorted(cfg.skill_set)
    tools = None if cfg.tool_set is None else sorted(cfg.tool_set)
    # compaction 摘要只哈希**实际会生效**的字段（2026-12-07 裁决：按字段分轴）——
    # 消费侧 apply_compaction_overrides 只应用行为轴字段，若这里哈希原始字典，
    # 资源轴差异（磁盘上的旧版本链）会让效果检查误判「有变化」而放行一个
    # 运行期零效果的提案。口径必须与消费侧一致。
    from agentnodes.foundation.compact_config import PROPOSABLE_COMPACTION_FIELDS

    effective_overrides = {
        k: v
        for k, v in dict(cfg.compaction_config or {}).items()
        if k in PROPOSABLE_COMPACTION_FIELDS
    }
    return ExpressionSnapshot(
        role=role,
        task_signature=task_signature,
        system_prompt_sha256=_sha_text(assembly.system_prompt or ""),
        skill_set_sha256=_sha_json(skills),
        tool_set_sha256=_sha_json(tools),
        compact_config_sha256=_sha_json(effective_overrides),
    )


__all__ = [
    "ExpressionSnapshot",
    "snapshot",
    "supports_effect_check",
]
