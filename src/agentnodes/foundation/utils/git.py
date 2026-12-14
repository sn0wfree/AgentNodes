"""Git 操作工具。"""
from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


def git_commit(workspace_path: Path, message: str) -> bool:
    """提交当前更改。"""
    try:
        subprocess.run(
            ["git", "add", "."],
            cwd=str(workspace_path),
            capture_output=True,
            text=True,
            check=True,
        )
        subprocess.run(
            ["git", "commit", "-m", message],
            cwd=str(workspace_path),
            capture_output=True,
            text=True,
            check=True,
        )
        return True
    except subprocess.CalledProcessError:
        return False


def git_reset(workspace_path: Path) -> bool:
    """重置到上一次提交。"""
    try:
        subprocess.run(
            ["git", "reset", "--hard", "HEAD~1"],
            cwd=str(workspace_path),
            capture_output=True,
            text=True,
            check=True,
        )
        return True
    except subprocess.CalledProcessError:
        return False


def git_get_hash(workspace_path: Path, short: bool = True) -> str:
    """获取当前 commit hash。

    **修复（2026-11-17，测试抓到）**：原实现 ``["git", "rev-parse",
    "--short"]`` 漏了 rev 参数——``rev-parse`` 需要 rev，该调用恒失败
    返回 ``""``（short 路径从未能用过）。
    """
    args = ["git", "rev-parse", *(["--short", "HEAD"] if short else ["HEAD"])]
    try:
        result = subprocess.run(
            args,
            cwd=str(workspace_path),
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()
    except subprocess.CalledProcessError:
        return ""


def git_commit_rich(
    workspace_path: Path,
    strategy_name: str,
    run_name: str,
    status: str,
    metrics: dict,
    action: str = "",
    hypothesis: str = "",
) -> bool:
    """提交当前更改 (rich format)。

    Commit message 格式:
    {status}: {strategy_name}/{run_name} | Calmar={X.XX} Sharpe={X.XX} MaxDD={X.XX%} | {action}: {hypothesis}
    """
    calmar = metrics.get("calmar", 0)
    sharpe = metrics.get("sharpe", 0)
    max_dd = metrics.get("max_dd", 0)

    message = f"{status}: {strategy_name}/{run_name} | Calmar={calmar:.2f} Sharpe={sharpe:.2f} MaxDD={max_dd:.1%}"
    if action:
        message += f" | {action}"
    if hypothesis:
        message += f": {hypothesis}"

    return git_commit(workspace_path, message)


# ── worktree 薄封装（阶段 5 批①，2026-12-14）─────────────────────────────
#
# **只新增，不改上面四个函数**：lease 生命周期要的是「建 / 删 / 列 / 清」
# 四个 git 原语，与业务提交原语（git_commit / git_commit_rich）无重叠。
# 三条硬约束（设计 §3.2 / §5.2 批①）：
#
# 1. **不抛**——统一返回 GitResult。lease 的失败语义是 fail-closed 并把原因
#    带回 tool_result；异常漏出去会把「建不出工作树」变成栈回溯。
# 2. **结构化**——returncode / stdout / stderr / worktrees / duration_ms 一次
#    给全。duration_ms 是设计 §7 R2（git worktree add 要复制整棵工作树，
#    Windows 上更慢）唯一的实测口径。
# 3. **不认识目录语义**——本模块只收「仓库路径 + 目标路径」，不拼
#    .agentnodes/worktrees（R-005：目录名只从 PROFILES 取，派生点在 L3
#    kernel/agent/worktree/store.py）。
#
# 为什么 --detach 写死：lease 内不产生任何 ref（规划 §8 第 7 条），也就不需要
# git branch -D 这类破坏性动作来收尾（设计 §3.4）。

#: worktree 系调用的默认超时（秒）。大仓库 add 要复制整棵工作树，给小了会
#: 把「慢」误判成「失败」——设计 §7 R2 要求先测再定上限。
DEFAULT_WORKTREE_TIMEOUT_S = 120.0


@dataclass(frozen=True)
class GitWorktreeEntry:
    """git worktree list --porcelain 的一条记录。"""

    path: str
    head: str = ""
    branch: str = ""
    detached: bool = False
    bare: bool = False
    locked: bool = False
    prunable: bool = False


@dataclass(frozen=True)
class GitResult:
    """一次 git 调用的结构化结果（**永不抛**）。

    ok 为假时 returncode 是进程退出码；git 不可用 / 超时这类「没跑起来」的
    情况统一记 -1，并把原因写进 stderr。
    """

    ok: bool
    returncode: int
    stdout: str = ""
    stderr: str = ""
    worktrees: tuple[GitWorktreeEntry, ...] = ()
    duration_ms: int = 0


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _run_git(args: list[str], cwd: Path | str, timeout_s: float) -> GitResult:
    """跑一次 git（不抛，带超时）。"""
    started = time.monotonic()
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return GitResult(
            ok=False,
            returncode=-1,
            stderr=f"git timed out after {timeout_s}s: git {' '.join(args)}",
            duration_ms=_elapsed_ms(started),
        )
    except OSError as exc:  # git 不在 PATH / cwd 不存在
        return GitResult(
            ok=False,
            returncode=-1,
            stderr=f"git unavailable: {exc}",
            duration_ms=_elapsed_ms(started),
        )
    return GitResult(
        ok=proc.returncode == 0,
        returncode=proc.returncode,
        stdout=proc.stdout or "",
        stderr=(proc.stderr or "").strip(),
        duration_ms=_elapsed_ms(started),
    )


def _parse_worktree_porcelain(text: str) -> tuple[GitWorktreeEntry, ...]:
    """解析 git worktree list --porcelain（空行分段，键值以首个空格切分）。"""
    entries: list[GitWorktreeEntry] = []
    fields: dict[str, object] = {}

    def _flush() -> None:
        if not fields:
            return
        entries.append(
            GitWorktreeEntry(
                path=str(fields.get("path", "")),
                head=str(fields.get("head", "")),
                branch=str(fields.get("branch", "")),
                detached=bool(fields.get("detached", False)),
                bare=bool(fields.get("bare", False)),
                locked=bool(fields.get("locked", False)),
                prunable=bool(fields.get("prunable", False)),
            )
        )
        fields.clear()

    for raw in text.splitlines():
        line = raw.rstrip("\r")
        if not line.strip():
            _flush()
            continue
        key, _, rest = line.partition(" ")
        if key == "worktree":
            fields["path"] = rest
        elif key == "HEAD":
            fields["head"] = rest
        elif key == "branch":
            fields["branch"] = rest.strip()
        elif key in ("detached", "bare", "locked", "prunable"):
            fields[key] = True
    _flush()
    return tuple(entries)


def git_worktree_add(
    workspace_path: Path,
    worktree_path: Path | str,
    commit: str = "HEAD",
    timeout_s: float = DEFAULT_WORKTREE_TIMEOUT_S,
) -> GitResult:
    """建一个 detached HEAD 的 worktree（--detach：lease 内不产生任何 ref）。

    worktree_path 必须尚不存在；父目录由调用方建（本模块不猜目录语义）。
    """
    return _run_git(
        ["worktree", "add", "--detach", str(worktree_path), commit],
        cwd=workspace_path,
        timeout_s=timeout_s,
    )


def git_worktree_remove(
    workspace_path: Path,
    worktree_path: Path | str,
    force: bool = False,
    timeout_s: float = DEFAULT_WORKTREE_TIMEOUT_S,
) -> GitResult:
    """删一个 worktree（force=True 时才允许删有改动/未跟踪文件的树）。"""
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(str(worktree_path))
    return _run_git(args, cwd=workspace_path, timeout_s=timeout_s)


def git_worktree_list(
    workspace_path: Path,
    timeout_s: float = DEFAULT_WORKTREE_TIMEOUT_S,
) -> GitResult:
    """列出本仓库的全部 worktree（解析进 GitResult.worktrees）。"""
    result = _run_git(["worktree", "list", "--porcelain"], cwd=workspace_path,
                      timeout_s=timeout_s)
    if not result.ok:
        return result
    return GitResult(
        ok=True,
        returncode=result.returncode,
        stdout=result.stdout,
        stderr=result.stderr,
        worktrees=_parse_worktree_porcelain(result.stdout),
        duration_ms=result.duration_ms,
    )


def git_worktree_prune(
    workspace_path: Path,
    timeout_s: float = DEFAULT_WORKTREE_TIMEOUT_S,
) -> GitResult:
    """清掉「有 git 管理记录、目录已不在」的残留（设计 §3.3 保险③）。"""
    return _run_git(["worktree", "prune", "--verbose"], cwd=workspace_path,
                    timeout_s=timeout_s)
