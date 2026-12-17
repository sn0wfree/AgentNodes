"""Regression guards for the 2026-11-27 P0 defect batch (backend).

锁住三件已修事实，防止回退：

1. ``/api/goal/workflow/start`` 必须带 owner 标记且**不再 NameError**
   （见 ``tests/test_workflow_start_owner.py`` 的端到端用例；此处补一条
   **源码级**断言，锁住「owner 取法与同文件其余端点一致」这条约定）。
2. ``kernel/agent/telemetry/trace.py`` 的三个阈值必须经 ``settings`` 读取
   ——裸读 env 会同时违反 R-002 并穿透两道门禁（见
   ``tests/test_trace_env_registration.py``；此处补一条「源码里不再有
   裸读且已登记」的双向断言）。
3. ``kernel/session/__init__.py`` 不再导出零消费的私有垫片名字
   （2026-11-28 清理批次删除的 11 个），而 ``kernel/swarm`` 的公开懒导出
   面必须保持不变（CLI/MCP/测试经包路径消费）。
"""
from __future__ import annotations

import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "agentnodes"

WORKFLOW_ROUTER = SRC / "interfaces" / "api" / "routers" / "workflow.py"
TRACE_MODULE = SRC / "kernel" / "agent" / "telemetry" / "trace.py"
SESSION_INIT = SRC / "kernel" / "session" / "__init__.py"
SWARM_INIT = SRC / "kernel" / "swarm" / "__init__.py"

#: 2026-11-28 清理批次从 kernel/session/__init__.py 删除的零消费私有名。
_REMOVED_SESSION_SHIMS = (
    "_PLAN_READONLY_TOOLS",
    "_bootstrap_workspace",
    "_build_attempt_metrics",
    "_LoopEventForwarder",
    "_plan_mode_allowed_tools",
    "_resolve_loop_prompt",
    "_thinking_instructions",
    "_CHAT_ATTEMPT_TIMEOUT",
    "_QUEUE_LIMIT",
    "_friendly_error_text",
    "_row_to_attempt",
)


def test_workflow_start_stamps_owner_with_request_identity():
    """/start 的 owner 取法必须与其余端点一致（getattr(request.state, ...)）。"""
    source = WORKFLOW_ROUTER.read_text(encoding="utf-8")
    tree = ast.parse(source)
    func = next(
        n for n in tree.body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "workflow_start"
    )
    assigns = [
        n for n in ast.walk(func)
        if isinstance(n, ast.Assign)
        and any(
            isinstance(t, ast.Name) and t.id == "user_id" for t in n.targets
        )
    ]
    assert assigns, "workflow_start 内没有 user_id 赋值（owner 标记会 NameError）"
    # 取法必须是 getattr(request.state, "user_id", None) or "anonymous"
    assert "getattr(request.state" in ast.unparse(assigns[0]), (
        "user_id 取法与同文件其余端点不一致：" + ast.unparse(assigns[0])
    )


def test_trace_module_reads_thresholds_through_settings():
    """trace 的三个阈值必须经 EnvConfig.current().get_int 读取（字面量名）。"""
    source = TRACE_MODULE.read_text(encoding="utf-8")
    assert "import os" not in source, (
        "trace.py 不应再 import os（阈值读取已改走 settings）"
    )
    for name in (
        "AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT",
        "AGENTNODES_TRACE_TEXT_INLINE_LIMIT",
        "AGENTNODES_TRACE_PREVIEW_CHARS",
    ):
        assert re.search(
            rf'EnvConfig\.current\(\)\.get_int\(\s*"{name}"', source
        ), f"{name} 未经 EnvConfig.current().get_int 读取"
        assert not re.search(
            rf'(?:os\.environ\.get|os\.getenv)\([^)]*{name}', source
        ), f"{name} 仍在裸读 env"


def test_trace_env_vars_are_declared_in_settings():
    """三个阈值必须在 ENV_TABLE 登记（否则违反 R-002 的「声明-读取对齐」）。"""
    from agentnodes.foundation.config.settings import EnvConfig

    for name in (
        "AGENTNODES_TRACE_TOOL_RESULT_INLINE_LIMIT",
        "AGENTNODES_TRACE_TEXT_INLINE_LIMIT",
        "AGENTNODES_TRACE_PREVIEW_CHARS",
    ):
        assert name in EnvConfig.ENV_TABLE, f"{name} 未登记进 ENV_TABLE"


def test_session_package_no_longer_reexports_dead_shims():
    """清理批次删除的 11 个私有名不得回到 kernel/session 的导出面。"""
    source = SESSION_INIT.read_text(encoding="utf-8")
    for name in _REMOVED_SESSION_SHIMS:
        assert name not in source, (
            f"{name} 是零消费的私有垫片，不应重新导出"
        )
        assert f'"{name}"' not in source, f"{name} 不应出现在 __all__"


def test_swarm_public_lazy_surface_unchanged():
    """kernel/swarm 的公开懒导出面必须保持（CLI/MCP/测试经包路径消费）。"""
    source = SWARM_INIT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    all_names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "__all__":
                    all_names = {
                        e.value for e in node.value.elts
                        if isinstance(e, ast.Constant)
                    }
    assert all_names == {"SwarmRuntime", "find_preset", "list_presets", "load_preset"}, (
        f"swarm 的公开导出面被改动：{sorted(all_names)}"
    )
