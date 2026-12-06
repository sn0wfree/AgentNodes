"""``rsi`` CLI command — RSI 闭环的手动驱动入口（W4 批次 2）。

Usage::

    agentnodes rsi run --seed 0        # 跑一轮（过 halt / 预算 / 证据门）
    agentnodes rsi run --seed 0 --force  # 跳过预算闸（仍过 halt 与证据门）
    agentnodes rsi status              # 打印预算/证据/halt 状态
    agentnodes rsi pending             # 列出待维护者评审的提案（D7）
    agentnodes rsi approve <id> --reviewer <name>
    agentnodes rsi activate <id>
    agentnodes rsi reject <id> --reason "..."

**为什么是薄命令**：真正的驱动逻辑在 ``apps/evolution/cycle_driver.py``
（L2 领域用例，WP-8 批 3b.2 下沉）。这里只做参数解析、打印与**宿主
注入**（halt 护栏 + 闭环装配是 L1 资产，按「halt 以 callable 注入」
契约传给驱动）——命令模块若承担逻辑，就没法被非 CLI 的宿主
（API / 定时任务）复用，而 RSI 的驱动恰恰需要多种宿主。

**退出码约定**：0 = 跑完或正常跳过（跳过是预期行为，不是错误）；
1 = 门挡下的异常态（halt / 装配失败 / 崩溃），便于运维脚本判定。
"""

from __future__ import annotations

import argparse
import json

from agentnodes.interfaces.cli.commands.registry import cli_command


def _print_outcome(outcome) -> int:
    data = outcome.to_dict()
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))
    if outcome.reason == "halted":
        print("\nHALT 生效中：先清除 kill switch（`/resume` 或删除 halt.json）。")
        return 1
    if outcome.reason in ("unknown", "cycle_crashed", "gateway_unavailable",
                          "wiring_skipped"):
        return 1
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from agentnodes.interfaces.rsi_host import build_rsi_host

    outcome = build_rsi_host().run_cycle(
        seed=int(args.seed),
        session_id=getattr(args, "session_id", None) or None,
        force=bool(getattr(args, "force", False)),
    )
    return _print_outcome(outcome)


def _cmd_status(args: argparse.Namespace) -> int:
    from agentnodes.apps.evolution.cycle_driver import (
        daily_limit,
        load_state,
        per_session_limit,
        state_path,
    )

    payload: dict = {
        "state_path": str(state_path()),
        "state": load_state(),
        "limits": {
            "per_session": per_session_limit(),
            "daily": daily_limit(),
        },
    }
    try:
        from agentnodes.interfaces.cli.halt import halt_status

        payload["halt"] = halt_status()
    except Exception:  # noqa: BLE001 —— 状态打印不该因 halt 不可用而失败
        payload["halt"] = {"halted": None}
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    return 0


def _proposal_dict(proposal) -> dict:
    """提案的最小可打印形态（不泄露 carrier 正文）。"""
    status = getattr(getattr(proposal, "status", None), "value", None)
    return {
        "proposal_id": getattr(proposal, "proposal_id", ""),
        "target_component": getattr(proposal, "target_component", ""),
        "status": status,
        "created_at": getattr(proposal, "created_at", ""),
        "validated_at": getattr(proposal, "validated_at", None),
        "validation_summary": getattr(proposal, "validation_summary", None),
        "reviewed_by": getattr(proposal, "reviewed_by", None),
        "approved_at": getattr(proposal, "approved_at", None),
    }


def _proposal_service(args: argparse.Namespace):
    from agentnodes.interfaces.rsi_host import build_proposal_service

    return build_proposal_service(store_path=getattr(args, "store", None))


def _cmd_pending(args: argparse.Namespace) -> int:
    try:
        proposals = _proposal_service(args).list_pending()
    except Exception as exc:  # noqa: BLE001 —— 运维命令要打印原因，不抛栈
        print(f"rsi pending failed: {exc}")
        return 1
    print(json.dumps([_proposal_dict(p) for p in proposals],
                     ensure_ascii=False, indent=2, default=str))
    return 0


def _cmd_approve(args: argparse.Namespace) -> int:
    pid = getattr(args, "proposal_id", None)
    reviewer = (getattr(args, "reviewer", None) or "").strip()
    if not pid or not reviewer:
        print("usage: agentnodes rsi approve <proposal_id> --reviewer <name>")
        return 2
    try:
        proposal = _proposal_service(args).approve_by_id(
            pid, reviewed_by=reviewer,
            evidence=list(getattr(args, "evidence", None) or []),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"rsi approve failed: {exc}")
        return 1
    print(json.dumps(_proposal_dict(proposal),
                     ensure_ascii=False, indent=2, default=str))
    return 0


def _cmd_activate(args: argparse.Namespace) -> int:
    pid = getattr(args, "proposal_id", None)
    if not pid:
        print("usage: agentnodes rsi activate <proposal_id>")
        return 2
    try:
        version = _proposal_service(args).activate_by_id(pid)
    except Exception as exc:  # noqa: BLE001
        print(f"rsi activate failed: {exc}")
        return 1
    print(json.dumps({"proposal_id": pid, "version_id": version},
                     ensure_ascii=False, indent=2))
    return 0


def _cmd_reject(args: argparse.Namespace) -> int:
    pid = getattr(args, "proposal_id", None)
    reason = getattr(args, "reason", None)
    if not pid or not reason:
        print("usage: agentnodes rsi reject <proposal_id> --reason \"...\"")
        return 2
    try:
        proposal = _proposal_service(args).reject_by_id(
            pid, reason=reason,
            reviewed_by=(getattr(args, "reviewer", None) or None),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"rsi reject failed: {exc}")
        return 1
    print(json.dumps(_proposal_dict(proposal),
                     ensure_ascii=False, indent=2, default=str))
    return 0


def _cmd_rollback(args: argparse.Namespace) -> int:
    """登记一个待审批的回滚请求（**不执行**）。

    回滚与批准同级：执行在 ``rollback-approve``，需带 ``--reviewer``。
    目标版本最终必须在链上；批准时由 genome 校验。
    """
    version_id = str(getattr(args, "version_id", None) or "").strip()
    requester = (getattr(args, "requester", None) or "").strip()
    reason = str(getattr(args, "reason", None) or "").strip()
    if not version_id or not requester or not reason:
        print(
            "usage: agentnodes rsi rollback --version-id <version_id> "
            "--requester <name> --reason \"...\""
        )
        return 2
    try:
        rollback_id = _proposal_service(args).request_rollback(
            version_id, requested_by=requester, reason=reason,
        )
    except Exception as exc:  # noqa: BLE001 —— 运维命令要打印原因，不抛栈
        print(f"rsi rollback failed: {exc}")
        return 1
    print(json.dumps({"rollback_id": rollback_id, "version_id": version_id,
                      "status": "pending"},
                     ensure_ascii=False, indent=2))
    return 0


def _cmd_rollback_approve(args: argparse.Namespace) -> int:
    """批准并执行一个待审批的回滚请求。"""
    rollback_id = getattr(args, "rollback_id", None)
    reviewer = (getattr(args, "reviewer", None) or "").strip()
    if not rollback_id or not reviewer:
        print(
            "usage: agentnodes rsi rollback-approve "
            "--rollback-id <rollback_id> --reviewer <name>"
        )
        return 2
    try:
        current = _proposal_service(args).approve_rollback(
            rollback_id, reviewed_by=reviewer,
            evidence=list(getattr(args, "evidence", None) or []),
        )
    except Exception as exc:  # noqa: BLE001
        print(f"rsi rollback-approve failed: {exc}")
        return 1
    print(json.dumps({"rollback_id": rollback_id, "version_id": current},
                     ensure_ascii=False, indent=2))
    return 0


def _dispatch_rsi(args: argparse.Namespace) -> int:
    sub = getattr(args, "rsi_command", None)
    if sub == "run":
        return _cmd_run(args)
    if sub == "status":
        return _cmd_status(args)
    if sub == "pending":
        return _cmd_pending(args)
    if sub == "approve":
        return _cmd_approve(args)
    if sub == "activate":
        return _cmd_activate(args)
    if sub == "reject":
        return _cmd_reject(args)
    if sub == "rollback":
        return _cmd_rollback(args)
    if sub == "rollback-approve":
        return _cmd_rollback_approve(args)
    print(
        "usage: agentnodes rsi "
        "{run,status,pending,approve,activate,reject,rollback,rollback-approve} [options]"
    )
    return 0


@cli_command(
    "rsi",
    help="RSI 闭环驱动（run / status / 审批）",
    description=(
        "手动驱动一次 RSI Tier 1 cycle，或查看预算/证据/halt 状态；\n"
        "D7 审批命令：pending / approve / activate / reject。\n"
        "run 会先过三道门：halt → 预算（每 session 1 次 / 每日 3 次）"
        "→ 证据增量。跳过是正常路径，不是错误。"
    ),
    add=lambda p: (
        p.add_argument(
            "rsi_command", nargs="?",
            choices=(
                "run", "status", "pending", "approve", "activate", "reject",
                "rollback", "rollback-approve",
            ),
            default="status", help="子命令（默认 status）",
        ),
        p.add_argument("proposal_id", nargs="?", default=None,
                       help="提案 id（approve / activate / reject 用）"),
        p.add_argument("--version-id", default=None,
                       help="回滚目标版本 id（rollback 用）"),
        p.add_argument("--rollback-id", default=None,
                       help="回滚请求 id（rollback-approve 用）"),
        p.add_argument("--requester", default=None,
                       help="回滚请求提出人（rollback 必填）"),
        p.add_argument(
            "--seed", type=int, default=0,
            help="holdout / golden eval 抽样种子（附录 C：显式给，禁止隐式随机）",
        ),
        p.add_argument(
            "--session-id", default=None,
            help="预算口径的会话 id（缺省每次调用即新会话）",
        ),
        p.add_argument(
            "--force", action="store_true",
            help="跳过预算闸（不跳 halt 与证据门）",
        ),
        p.add_argument("--reviewer", default=None,
                       help="审批人（approve 必填；reject 可选）"),
        p.add_argument("--evidence", action="append", default=None,
                       help="审批证据引用（可多次；approve 用）"),
        p.add_argument("--reason", default=None,
                       help="拒绝原因（reject 必填）"),
        p.add_argument("--store", default=None,
                       help="提案库路径覆盖（缺省与 genome 同目录）"),
    ),
)
def cmd_rsi(args: argparse.Namespace) -> int:
    """RSI: run a cycle, print status, or review proposals."""
    return _dispatch_rsi(args)


__all__ = ["cmd_rsi"]
