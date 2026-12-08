"""Export the FastAPI OpenAPI schema to a JSON file, or check it for drift.

Usage:
    python scripts/export_openapi.py [output_path]        # write the snapshot
    python scripts/export_openapi.py --check [snapshot]   # read-only drift check

Default output: ``webui/frontend/openapi.json`` — committed so the
frontend's ``gen:types`` step can regenerate ``types.gen.ts`` without a
running server.

``--check`` is the read-only half of this script: it re-exports the schema
in memory and compares it with the committed snapshot.  It never writes
the snapshot; on drift it prints the differing paths and exits non-zero.
The CI ``architecture-gates`` job runs it, so a stale snapshot turns the
job red instead of surviving until someone notices.

The export does not start the app or its background tasks (only builds
the schema object), so it is safe to run offline.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SNAPSHOT = REPO_ROOT / "webui" / "frontend" / "openapi.json"

# Ensure we can import the package when run from the repo root
# (same approach as the other scripts/ helpers).
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))


def build_openapi() -> dict:
    from agentnodes.interfaces.api.app import create_app

    app = create_app()
    schema = app.openapi()
    return schema


def diff_schema(fresh: dict, committed: dict) -> list[str]:
    """Return human-readable differences between two OpenAPI documents.

    Comparison is structural (parsed JSON), not byte-wise: the snapshot is
    checked out with LF on CI and CRLF on Windows, so raw bytes differ
    across platforms while the schema is identical.
    """
    lines: list[str] = []

    fresh_paths = fresh.get("paths", {})
    committed_paths = committed.get("paths", {})
    for path in sorted(set(committed_paths) - set(fresh_paths)):
        lines.append(f"  - removed path: {path}")
    for path in sorted(set(fresh_paths) - set(committed_paths)):
        lines.append(f"  + added path:   {path}")
    for path in sorted(set(fresh_paths) & set(committed_paths)):
        if fresh_paths[path] != committed_paths[path]:
            lines.append(f"  ~ changed path: {path}")

    fresh_schemas = fresh.get("components", {}).get("schemas", {})
    committed_schemas = committed.get("components", {}).get("schemas", {})
    for name in sorted(set(committed_schemas) - set(fresh_schemas)):
        lines.append(f"  - removed schema: {name}")
    for name in sorted(set(fresh_schemas) - set(committed_schemas)):
        lines.append(f"  + added schema:   {name}")
    for name in sorted(set(fresh_schemas) & set(committed_schemas)):
        if fresh_schemas[name] != committed_schemas[name]:
            lines.append(f"  ~ changed schema: {name}")

    for key in sorted((set(fresh) | set(committed)) - {"paths", "components"}):
        if fresh.get(key) != committed.get(key):
            lines.append(f"  ~ changed top-level key: {key}")

    return lines


def check_snapshot(snapshot_path: Path) -> int:
    """Read-only drift check. Returns 0 when in sync, 1 on drift, 2 on error."""
    if not snapshot_path.exists():
        print(
            f"ERROR: snapshot not found: {snapshot_path}\n"
            "       run: python scripts/export_openapi.py",
            file=sys.stderr,
        )
        return 2

    try:
        committed = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read snapshot {snapshot_path}: {exc}", file=sys.stderr)
        return 2

    fresh = build_openapi()
    lines = diff_schema(fresh, committed)

    if not lines:
        print(
            f"OK: openapi snapshot is in sync ({len(fresh.get('paths', {}))} paths) "
            f"→ {snapshot_path}"
        )
        return 0

    fresh_count = len(fresh.get("paths", {}))
    committed_count = len(committed.get("paths", {}))
    print(
        f"STALE: openapi snapshot drifted from the live API surface "
        f"({committed_count} committed paths vs {fresh_count} exported paths)",
        file=sys.stderr,
    )
    for line in lines:
        print(line, file=sys.stderr)
    print(
        "\nfix: python scripts/export_openapi.py\n"
        "     (cd webui/frontend && npm run gen:types)",
        file=sys.stderr,
    )
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export the OpenAPI schema, or check the committed snapshot for drift.",
    )
    parser.add_argument(
        "output_path",
        nargs="?",
        default=None,
        help="snapshot path to write (or to check, with --check)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="read-only: compare the committed snapshot with a fresh export; "
        "exit non-zero on drift, never write",
    )
    args = parser.parse_args()

    if args.check:
        target = Path(args.output_path) if args.output_path else DEFAULT_SNAPSHOT
        return check_snapshot(target)

    out = Path(args.output_path) if args.output_path else DEFAULT_SNAPSHOT
    schema = build_openapi()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(schema, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"wrote openapi schema ({len(schema.get('paths', {}))} paths) → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
