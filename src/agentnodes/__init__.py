"""agentnodes — 通用策略自动研究框架。"""

from __future__ import annotations

from pathlib import Path

# 运行时版本号：发布事实源是 pyproject.toml 的 [project].version，
# 由 tests/test_version_single_source.py 强制对齐（改一处必须同步改另一处）。
__version__ = "0.7.0"

# Shipped templates root (strategy.py / prepare.py / .prompts / .skills / …)
_TEMPLATES_DIR = Path(__file__).parent / "templates"
