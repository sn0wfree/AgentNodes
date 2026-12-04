"""ZCode Stop hook: conditionally run scripts/batch_gate.cmd when src/ or tests/ changed.

Exit codes (ZCode hook protocol):
  0 -> pass (no src/tests changes, or batch_gate passed, or another gate
       run is already in progress on the same tree)
  2 -> block (batch_gate failed; details written to stderr)

Concurrency: batch_gate.cmd redirects step 1 through a FIXED log path
(%TEMP%\\batch_gate_collect.log), so two concurrent instances collide
(sharing violation -> false FAIL, seen 2026-12-04). A lock file in tmp/
serializes hook-triggered runs; a fresh lock (<30 min) means skip, an
older one is treated as stale and overwritten (worst case: duplicate
gate run, never a skipped gate).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

LOCK_TTL_SECONDS = 1800


def _repo_root() -> Path:
    env_dir = os.environ.get("ZCODE_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return Path(__file__).resolve().parent.parent


def _acquire_lock(root: Path) -> bool:
    """Create the run lock; False if a fresh lock already exists."""
    lock = root / "tmp" / "batch_gate_hook.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    if lock.exists():
        age = time.time() - lock.stat().st_mtime
        if age < LOCK_TTL_SECONDS:
            return False
    lock.write_text(str(os.getpid()), encoding="utf-8")
    return True


def _release_lock(root: Path) -> None:
    lock = root / "tmp" / "batch_gate_hook.lock"
    try:
        lock.unlink()
    except OSError:
        pass


def _has_code_changes(root: Path) -> bool:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return False
    for line in proc.stdout.splitlines():
        if len(line) < 4:
            continue
        path_part = line[3:].strip().strip('"').replace("\\", "/")
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1].strip('"')
        if path_part.startswith(("src/", "tests/")):
            return True
    return False


def main() -> int:
    root = _repo_root()
    if not _has_code_changes(root):
        return 0

    gate_cmd = root / "scripts" / "batch_gate.cmd"
    if not gate_cmd.exists():
        return 0

    if not _acquire_lock(root):
        sys.stderr.write(
            "batch_gate hook: another hook-triggered gate run is in progress, skipping\n"
        )
        return 0

    try:
        proc = subprocess.run(
            ["cmd.exe", "/c", str(gate_cmd)],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    finally:
        _release_lock(root)

    if proc.returncode == 0:
        return 0

    tail_lines = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-40:]
    sys.stderr.write("batch_gate.cmd FAILED (blocking Stop):\n")
    sys.stderr.write("\n".join(tail_lines) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

