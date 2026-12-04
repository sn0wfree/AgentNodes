"""ZCode Stop hook: conditionally run scripts/batch_gate.cmd when src/ or tests/ changed.

Exit codes (ZCode hook protocol):
  0 -> pass (no src/tests changes, or batch_gate passed)
  2 -> block (batch_gate failed; details written to stderr)
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _repo_root() -> Path:
    env_dir = os.environ.get("ZCODE_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return Path(__file__).resolve().parent.parent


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

    proc = subprocess.run(
        ["cmd.exe", "/c", str(gate_cmd)],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode == 0:
        return 0

    tail_lines = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-40:]
    sys.stderr.write("batch_gate.cmd FAILED (blocking Stop):\n")
    sys.stderr.write("\n".join(tail_lines) + "\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
