"""``agentnodes gene compaction-status`` —— workspace 迁移状态的**只读**枚举（S5）。

**为什么是独立命令**（规划 §6 Q6 已拍板）：M2 ``gene migrate-compaction``
的硬约束是「只迁当前 workspace」。把「集合语义」塞进 M2 会给一次性迁移引入
多 workspace 语义，也会让「枚举不可用」反过来阻塞迁移。所以枚举是独立的
只读命令：**不写配置、不改运行时状态、不落盘**，也不改动 M2 的任何行为。

**集合来源**（规格 §7.2）：调用方显式 ``--an-workspace`` 列表 ∪ 当前
workspace。**零扫盘**——扫盘解决不了「从未建过 genome 的 workspace 不可见」，
那恰是最需要被告知「未迁移」的一类；扫盘给的是虚假的安全感。

**当前 workspace 的口径**：``AGENTNODES_WORKSPACE``（规范名）否则 cwd，与
仓内其它 workspace 解析（gateway / session DB / API）同源。cwd 恒在集合内
——M2 的默认目标就是 cwd（``--workspace`` 默认 ``.``），不列它就看不到
「M2 迁过的那一个」。

**判定口径**（规格 §7.4 要求 M2 定稿后回填，此处已定死）：

    已迁移  ⇔  基因域版本链里存在 ``activated_by_proposal ==
              "migrate-compaction"`` 的版本。

以**版本链**为准、审计文件只作旁证：审计写失败只告警不阻断迁移 ⇒ 审计可能
缺失而迁移确实成功；反过来审计有记录而链上没有对应版本 ⇒ 不判已迁移，并
显式提示两者矛盾。

**只读的实现面**：读原语是 ``foundation/storage/genome_store.py`` 的模块级
纯读函数（``read_chain_versions`` / ``read_active_version_id``）——**不构造
``GenomeStore`` 实例**：它的 ``__init__`` 会 ``mkdir``，给不存在的 workspace
建目录等于写状态。

**退化语义**（规格 §7.5）：枚举不可用（未给 workspace / 读取失败）⇒ 文字
警告并**成功退出**（退出码 0）；绝不把「集合为空」当成「没有未迁移的
workspace」，也不把「读取失败」当成「未迁移」。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agentnodes.foundation.storage.genome_store import (
    read_active_version_id,
    read_chain_versions,
)
from agentnodes.interfaces.cli.commands.gene import (
    AUDIT_FILE,
    MIGRATION_PROPOSAL_ID,
    _genome_root,
    _resolve_workspace,
)

__all__ = [
    "cmd_gene_compaction_status",
    "collect_workspaces",
    "inspect_workspace",
]


def _normalize_explicit(explicit: Any) -> list[str]:
    """把 ``--an-workspace`` 的值规整成字符串列表（None / 单串 / 列表都吃）。"""
    if explicit is None:
        return []
    if isinstance(explicit, str):
        explicit = [explicit]
    out: list[str] = []
    for item in explicit:
        text = str(item or "").strip()
        if text:
            out.append(text)
    return out


def _current_workspace_candidates() -> list[tuple[Path, str]]:
    """当前 workspace 的两种口径：env 覆盖 + cwd。

    **为什么两样都列**：env（``AGENTNODES_WORKSPACE``）是仓内统一的 workspace
    解析口径；cwd 则是 M2 ``gene migrate-compaction`` 的默认迁移目标
    （它的 ``--workspace`` 默认 ``.``）。两者都可能已经被迁过，只列一个会
    漏掉另一个的结论。
    """
    from agentnodes.foundation.config.settings import EnvConfig

    out: list[tuple[Path, str]] = []
    env_ws = (EnvConfig.current().get_str("AGENTNODES_WORKSPACE") or "").strip()
    if env_ws:
        out.append((_resolve_workspace(env_ws), "env"))
    out.append((_resolve_workspace(os.getcwd()), "cwd"))
    return out


def collect_workspaces(explicit: Any = None) -> list[tuple[Path, str]]:
    """枚举集合 = 显式列表 ∪ 当前 workspace。返回 ``(路径, 来源标签)`` 列表。

    **零扫盘**：只认调用方给的路径与当前 workspace，不遍历任何目录。
    同一路径重复出现时合并来源标签（保留首次出现的顺序）。
    """
    order: list[str] = []
    paths: dict[str, Path] = {}
    sources: dict[str, list[str]] = {}

    def _add(path: Path, source: str) -> None:
        key = os.path.normcase(str(path))
        if key not in paths:
            paths[key] = path
            sources[key] = []
            order.append(key)
        if source not in sources[key]:
            sources[key].append(source)

    for raw in _normalize_explicit(explicit):
        _add(_resolve_workspace(raw), "显式")
    for path, source in _current_workspace_candidates():
        _add(path, source)
    return [(paths[key], "+".join(sources[key])) for key in order]


def inspect_workspace(workspace: Path) -> dict[str, Any]:
    """只读判定一个 workspace 的迁移状态。

    **只读**：只读 ``chain.jsonl`` / ``active.json`` / 审计文件，不建目录、
    不写任何文件。损坏的链**显式抛错并在这里转成「读取失败」**——静默跳过
    会让枚举结论「看起来完整」而实际缺段历史。
    """
    root = _genome_root(workspace)
    info: dict[str, Any] = {
        "workspace": workspace,
        "root": root,
        "has_chain": False,
        "chain_versions": 0,
        "active_version": None,
        "migration_versions": [],
        "audit_records": 0,
        "audit_broken": 0,
        "audit_last_at": None,
        "migrated": False,
        "error": None,
    }

    try:
        chain = read_chain_versions(root)
        active = read_active_version_id(root)
    except (OSError, ValueError) as exc:
        info["error"] = str(exc)
        return info

    info["has_chain"] = bool(chain)
    info["chain_versions"] = len(chain)
    info["active_version"] = active
    info["migration_versions"] = [
        str(item.get("version_id") or "?")
        for item in chain
        if item.get("activated_by_proposal") == MIGRATION_PROPOSAL_ID
    ]
    info["migrated"] = bool(info["migration_versions"])

    audit = root / AUDIT_FILE
    if audit.exists():
        records = 0
        broken = 0
        last_at: str | None = None
        try:
            text = audit.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
            broken = 1
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                broken += 1
                continue
            if not isinstance(record, dict):
                broken += 1
                continue
            records += 1
            last_at = str(record.get("migrated_at") or "") or last_at
        info["audit_records"] = records
        info["audit_broken"] = broken
        info["audit_last_at"] = last_at
    return info


def _render(index: int, source: str, info: dict[str, Any]) -> str:
    """一个 workspace 一行（路径 / 有无基因链 / 是否已迁移 / 判定依据）。"""
    workspace = info["workspace"]
    root = info["root"]
    if info["error"]:
        return (
            f"{index}. {workspace}  [来源: {source}]  读取失败: {info['error']}"
            "  |  迁移: 未知  |  依据: 读取失败，不作判定"
            "（读取失败 ≠ 未迁移）"
        )

    if info["has_chain"]:
        chain_field = (
            f"有 {info['chain_versions']} 个版本"
            f"（活动 {info['active_version'] or '-'}）@ {root}"
        )
    else:
        chain_field = f"无（{root} 不存在或为空链）"

    if info["migrated"]:
        basis = (
            "chain.jsonl 存在 activated_by_proposal == "
            f'"{MIGRATION_PROPOSAL_ID}" 的版本'
        )
        verdict = "已迁移"
    elif info["has_chain"]:
        basis = (
            "chain.jsonl 无 activated_by_proposal == "
            f'"{MIGRATION_PROPOSAL_ID}" 的版本'
        )
        verdict = "未迁移"
    else:
        basis = "无基因域存储（该 workspace 从未建过基因域版本链）"
        verdict = "未迁移"

    audit = f"{info['audit_records']} 条"
    if info["audit_last_at"]:
        audit += f"（最近 {info['audit_last_at']}）"
    if info["audit_broken"]:
        audit += f"（另有 {info['audit_broken']} 行无法解析）"

    if info["audit_records"] and not info["migrated"]:
        basis += "；但审计文件有记录 ⇒ 两者矛盾，请人工核对"

    return (
        f"{index}. {workspace}  [来源: {source}]  基因链: {chain_field}"
        f"  |  迁移: {verdict}  |  依据: {basis}  |  审计: {audit}"
    )


def cmd_gene_compaction_status(args: Any = None) -> int:
    """``agentnodes gene compaction-status`` —— 只读枚举各 workspace 的迁移状态。

    退出码：**恒为 0**。本命令是纯报告——退化（未给 workspace / 某个
    workspace 读取失败）以**文字警告**表达，不以失败表达（规格 §7.5）：
    「集合为空」不等于「没有未迁移的 workspace」。
    """
    explicit = _normalize_explicit(getattr(args, "workspace", None))

    print("=== gene compaction-status —— workspace 迁移状态（只读） ===")
    print("# 集合来源 : 显式 --an-workspace 列表 ∪ 当前 workspace"
          "（env AGENTNODES_WORKSPACE，否则 cwd）")
    print('# 判定口径 : 基因域版本链存在 activated_by_proposal == "'
          + MIGRATION_PROPOSAL_ID + '" 的版本 ⇒ 已迁移')
    print("# 基因存储根: <workspace>/<profile.home_dir_name>/genome"
          "（随 AGENTNODES_PROFILE 切换）")
    print("# 本命令**只读**：不写配置、不改运行时状态、不落盘。")
    print()

    entries = collect_workspaces(explicit)
    failed = 0
    for index, (path, source) in enumerate(entries, start=1):
        info = inspect_workspace(path)
        if info["error"]:
            failed += 1
        print(_render(index, source, info))

    print()
    print("# 集合由调用方给定，未列出的 workspace 不在本次判断范围。")
    if not explicit:
        print("[!] 未给 --an-workspace：集合退化为「仅当前 workspace」——"
              "这**不等于**「所有 workspace 都已迁移」。")
    if failed:
        print(f"[!] 有 {failed} 个 workspace 读取失败 —— 迁移状态未知"
              "（不是「未迁移」）。")
    return 0
