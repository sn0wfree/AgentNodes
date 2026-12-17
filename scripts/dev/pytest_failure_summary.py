#!/usr/bin/env python
"""把 pytest 的 lastfailed 写成 **job summary**（失败用例清单）。

**为什么**：CI 分片失败时，日志尾部只有一行 "N failed"；到底是哪几条用例，
要翻 artifact 里的 lastfailed 才知道 ⇒ 反馈链太长。这里把清单直接落到
job summary（PR 页面上直接可见），并指向 pytest-report artifact 看详情。

用法::

    python scripts/dev/pytest_failure_summary.py >> "$GITHUB_STEP_SUMMARY"
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CACHE = Path(".pytest_cache/v/cache/lastfailed")


def main() -> int:
    if not CACHE.exists():
        print("### 失败用例")
        print("")
        print("（没有 lastfailed 缓存——该分片可能没跑到用例）")
        return 0
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 — 摘要失败不该让 job 变红
        print("### 失败用例")
        print("")
        print(f"（读取 lastfailed 失败：{exc}）")
        return 0
    if not data:
        print("### 失败用例")
        print("")
        print("（本分片无失败用例）")
        return 0
    print("### 失败用例")
    print("")
    for node in sorted(data):
        print(f"- `{node}`")
    print("")
    print(f"共 {len(data)} 条；完整报告见本 job 的 pytest-report artifact。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
