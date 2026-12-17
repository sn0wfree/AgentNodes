# -*- coding: utf-8 -*-
"""D1 审计：router 的两处 DEPRECATED 区块已删除，且全树无残留依赖。

R-015 第 4 项要求「审计能独立发现依赖」：本文件不依赖人工记忆，
用 AST 扫描 src/ 全树，任何模块再引用被删名字（属性访问 / import / 裸名）都会失败。

D1 删掉的是 router 的 ``_install_answer_persister`` 与
``_install_chat_event_bridge``（生产零调用，已下沉为
apps/chat/send_turn.py 的 ``_install_answer_persister`` / ``_event_bridge``）。
"""
from __future__ import annotations

import ast
from pathlib import Path

SRC_ROOT = Path(__file__).resolve().parent.parent / "src" / "agentnodes"

#: D1 删除的两个名字（router 上的 DEPRECATED 兼容面）。
DELETED_NAMES = ("_install_chat_event_bridge", "_install_answer_persister")

#: 活实现所在模块：它自身定义并调用同名函数，不算残留依赖。
LIVE_MODULE = "apps/chat/send_turn.py"


def test_router_no_longer_exposes_deprecated_seams():
    """router 模块上不得再有这两个属性。"""
    from agentnodes.interfaces.api.routers import chat as chat_router

    for name in DELETED_NAMES:
        assert not hasattr(chat_router, name), f"router 仍暴露已删除的 {name}"


def test_live_seams_still_exist():
    """下沉后的真实实现仍在（删除没有把活代码一起删掉）。"""
    from agentnodes.apps.chat import send_turn

    assert hasattr(send_turn, "_event_bridge")
    assert hasattr(send_turn, "_install_answer_persister")


def _scan_residual_references() -> list[str]:
    hits: list[str] = []
    for path in sorted(SRC_ROOT.rglob("*.py")):
        rel = path.relative_to(SRC_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in DELETED_NAMES:
                hits.append(f"{rel}:{node.lineno} 属性访问 {node.attr}")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name in DELETED_NAMES:
                        hits.append(f"{rel}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.Name) and node.id in DELETED_NAMES:
                if rel != LIVE_MODULE:
                    hits.append(f"{rel}:{node.lineno} 名称引用 {node.id}")
    return hits


def test_no_src_module_references_deleted_names():
    """任何 src 模块再引用被删名字都会失败。"""
    hits = _scan_residual_references()
    assert not hits, "D1 删除后仍有残留依赖：\n" + "\n".join(hits)
