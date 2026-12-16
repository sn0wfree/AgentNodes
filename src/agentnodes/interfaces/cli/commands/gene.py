"""``gene`` 命名空间 —— 基因组域的命令行入口。

**为什么新开命名空间**：仓内此前无任何 ``gene`` CLI（讨论纪要 §4.7 裁决），
而基因组是独立的域（版本链 / 提案 / 回滚 / 按 workspace 分槽），塞进 ``config``
或 ``compact`` 都会让「这是基因域操作」这件事变得不可见。

当前只有一个子命令：``migrate-compaction``（M2）。
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 审计文件名（落在基因存储根下，与 chain.jsonl 同级）
AUDIT_FILE = "compaction-migration.jsonl"

#: M2 迁移写入基因域版本链时用的**提案标记**（``activate`` 的 proposal id）。
#: 枚举命令按它判定「该 workspace 是否走过行为轴迁移」——常量单一来源，
#: 避免两处字面量各改各的。
MIGRATION_PROPOSAL_ID = "migrate-compaction"


def _now_iso() -> str:
    """UTC ISO-8601（秒精度，Z 结尾）——与基因组版本的 activated_at 同款。"""
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _resolve_workspace(raw: Any) -> Path:
    """把 --workspace 解析成绝对路径；解析失败抛 ValueError。

    **为什么必须绝对路径**：基因组按 workspace 分槽落盘；相对路径会随调用时刻的
    cwd 变化，同一份配置可能被写进两个槽。
    """
    text = str(raw or "").strip() or os.getcwd()
    path = Path(text).expanduser()
    if not path.is_absolute():
        path = Path(os.path.abspath(str(path)))
    if not path.is_absolute():
        raise ValueError("cannot resolve workspace to an absolute path: " + repr(text))
    return path


def _read_compact_section() -> tuple[str, dict[str, Any]]:
    """读生效配置文件的 compact 段，返回 (文件名, 段)。

    **必须与装载层同一个解析入口**：``LLMConfig.resolve_bridge_path`` 会先看
    ``AGENTNODES_LLM_CONFIG`` 单文件覆盖，再走 ``CONFIG_PATHS`` 链。
    若这里直接遍历 ``CONFIG_PATHS``，设了单文件覆盖的用户会「迁移读 A、运行读 B」，
    迁移看着成功却完全不生效。
    """
    from agentnodes.foundation.llm.config import LLMConfig
    from agentnodes.foundation.llm.quantnodes_bridge import (
        load_quantnodes_llm_config,
    )

    path = LLMConfig.resolve_bridge_path(os.environ)
    data = load_quantnodes_llm_config(path, resolve_api_key=False)
    section = data.get("compact")
    name = path.name if path.exists() else "(none)"
    return name, section if isinstance(section, dict) else {}


def _genome_root(workspace: Path) -> Path:
    """基因存储根（与 build_genome_store 的落盘位置同一口径）。"""
    from agentnodes.foundation.config.paths import PathsConfig

    return workspace / PathsConfig.current().active_profile().home_dir_name / "genome"


def _append_audit(root: Path, record: dict[str, Any]) -> None:
    """追加一条迁移审计（JSONL）。失败只告警：审计写不进去不该让迁移回滚。"""
    try:
        root.mkdir(parents=True, exist_ok=True)
        with (root / AUDIT_FILE).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    except Exception as exc:  # noqa: BLE001  迁移审计追加写入失败只 warning：审计是旁路记录，不阻断迁移命令
        logger.warning("compaction migration audit write failed: %s", exc)


def cmd_gene_migrate_compaction(args: Any = None) -> int:
    """agentnodes gene migrate-compaction —— M2 一次性迁移。

    把 llm.json compact 段的**行为轴 4 项**写进当前 workspace 的基因域版本链，
    此后这 4 项的生效值只由基因域给出（M3 已把 llm.json 里的旧键退役：读到即告警、
    此值被忽略；本命令仍读这份原始段 —— 它正是迁移的来源）。

    退出码：0 = 迁移成功 / 已迁移 / 无需迁移 / dry-run；1 = 拒绝执行。
    """
    from agentnodes.foundation.compact_config import PROPOSABLE_COMPACTION_FIELDS

    try:
        workspace = _resolve_workspace(getattr(args, "workspace", None))
    except ValueError as exc:
        print("[X] " + str(exc))
        print("    基因组按 workspace 分槽落盘；无 workspace 时存储退化为纯内存，迁移无落点。")
        return 1

    source_file, section = _read_compact_section()
    migrate = {
        key: value
        for key, value in section.items()
        if key in PROPOSABLE_COMPACTION_FIELDS and value is not None
    }

    print("# workspace: " + str(workspace))
    print("# 来源文件 : " + source_file)

    if not migrate:
        axis = ", ".join(sorted(PROPOSABLE_COMPACTION_FIELDS))
        print("[OK] 无需迁移：配置文件 compact 段里没有行为轴字段（" + axis + "）。")
        return 0

    print("# 待迁移   : " + ", ".join(sorted(migrate)))

    from agentnodes.interfaces.gateway_wiring import build_genome_store

    try:
        store = build_genome_store(str(workspace))
    except Exception as exc:  # noqa: BLE001  建立基因组版本链失败打印原因并返回 1：CLI 命令不抛栈，失败用退出码表达
        print("[X] 无法建立基因组版本链：" + str(exc))
        return 1
    if store is None:
        print("[X] 基因域不可用（build_genome_store 返回 None），迁移中止。")
        return 1

    current = (store.current().tier1_active or {}).get("compaction")
    candidate_text = json.dumps(migrate, ensure_ascii=False, sort_keys=True)
    if current == migrate:
        print("[OK] 已迁移过：当前版本的 compaction 与待迁值一致，未新建版本。")
        print("      M3 起行为轴 4 项在 llm.json 已退役（读到即告警、此值被忽略）；")
        print("      可手动删除 " + source_file + " 的 compact 段里的这些键（系统不会自动改用户文件）。")
        return 0
    if current:
        print("[X] 拒绝覆盖：基因域已有不同的 compaction 值（多半是提案已落地）。")
        print("    M2 是一次性交接，不是「以 llm.json 为准的同步器」——")
        print("    覆盖会把提案改过的值打回旧值。如确需对齐，请走基因域提案。")
        print("    当前基因域值: " + json.dumps(current, ensure_ascii=False, sort_keys=True))
        print("    llm.json 候选: " + candidate_text)
        return 1

    if getattr(args, "dry_run", False):
        print("[dry-run] 将新建一个版本，写入 tier1_active 的 compaction 键：")
        print("    " + candidate_text)
        return 0

    version_id = store.activate(MIGRATION_PROPOSAL_ID, {"compaction": migrate})
    _append_audit(
        root=_genome_root(workspace),
        record={
            "migrated_at": _now_iso(),
            "workspace": str(workspace),
            "source_file": source_file,
            "keys": sorted(migrate),
            "values": migrate,
            "version_id": version_id,
        },
    )

    print("[OK] 已迁移到基因域：" + version_id)
    print("     compaction = " + candidate_text)
    print("     审计：" + str(_genome_root(workspace) / AUDIT_FILE))
    print("")
    print("注意：本次只迁移了**当前** workspace。")
    print("      其余 workspace 需各自显式执行本命令。")
    print("      M3 起行为轴 4 项在 llm.json 已退役（读到即告警、此值被忽略），")
    print("      未迁移的 workspace 会回落到默认行为轴值，而不是继续读 llm.json。")
    print("      清理：可手动删除 " + source_file + " 的 compact 段里的上述键")
    print("      （系统不会自动改用户文件）。")
    return 0


__all__ = [
    "AUDIT_FILE",
    "MIGRATION_PROPOSAL_ID",
    "cmd_gene_migrate_compaction",
]
