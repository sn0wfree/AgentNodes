"""M2-A 快修包回归（2026-11-30）。

方案：docs/design/m2a-quickfix-plan-20261130.md。
锁定契约：
- A3-G1 recover_unfinished_attempts：pending/running → failed(error=interrupted
  by restart, completed_at 填值)，completed/failed 零触碰，幂等；
- A3-G2 create_app 默认不起 consumer；env opt-in / 显式参数在 lifespan 启动
  （本文件只验默认不启动与 env 开关读法，真实启动由 CLI 测试覆盖）；
- G2 goal kill-switch 只认 canonical 变量，legacy 旁路失效；
- G11 schedule workspace 必须位于配置的 workspace 根内（含 executor 复检）；
- G9 plan 模式请求级工具集剔除 shell/run_bg_command；
- A3-G8 EventType.TOOL_DENIED 存在且 SSE emit 走既有 fanout。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentnodes.kernel.session import db as kdb


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    path = tmp_path / "m2a.db"
    monkeypatch.setattr(kdb, "_get_db_path", lambda: path)
    conn = kdb._get_db_at(path)
    return conn


class TestRecoverUnfinishedAttempts:
    """A3-G1 僵尸行收敛（startup sweep，幂等，复用 failed 枚举）。"""

    def _insert_attempt(self, conn, aid, status):
        conn.execute(
            "INSERT INTO attempts (attempt_id, session_id, status, prompt, "
            "created_at) VALUES (?, ?, ?, 'q', '2026-01-01T00:00:00+00:00')",
            (aid, "s1", status),
        )
        conn.commit()

    def test_pending_and_running_become_failed(self, tmp_db):
        self._insert_attempt(tmp_db, "a1", "pending")
        self._insert_attempt(tmp_db, "a2", "running")
        n = kdb.recover_unfinished_attempts(tmp_db)
        assert n == 2
        rows = tmp_db.execute(
            "SELECT attempt_id, status, error, completed_at FROM attempts"
        ).fetchall()
        by_id = {r["attempt_id"]: r for r in rows}
        for aid in ("a1", "a2"):
            assert by_id[aid]["status"] == "failed"
            assert by_id[aid]["error"] == "interrupted by restart"
            assert by_id[aid]["completed_at"]

    def test_terminal_rows_untouched(self, tmp_db):
        self._insert_attempt(tmp_db, "a3", "completed")
        self._insert_attempt(tmp_db, "a4", "failed")
        self._insert_attempt(tmp_db, "a5", "cancelled")
        n = kdb.recover_unfinished_attempts(tmp_db)
        assert n == 0
        statuses = {
            r["status"] for r in tmp_db.execute("SELECT status FROM attempts")
        }
        assert statuses == {"completed", "failed", "cancelled"}

    def test_idempotent(self, tmp_db):
        self._insert_attempt(tmp_db, "a1", "running")
        assert kdb.recover_unfinished_attempts(tmp_db) == 1
        assert kdb.recover_unfinished_attempts(tmp_db) == 0

    def test_default_conn_resolves_patched_path(self, tmp_db):
        """不传 conn 时走 _get_db()——tests patch 的模块全局路径必须生效。"""
        self._insert_attempt(tmp_db, "a1", "pending")
        n = kdb.recover_unfinished_attempts()  # 默认 conn
        assert n == 1


class TestCreateAppConsumerOptIn:
    """A3-G2 显式 opt-in（不探测 pytest，默认 False 不起线程）。"""

    def test_create_app_signature_has_explicit_flag(self):
        import inspect

        from agentnodes.interfaces.api.app import create_app

        params = inspect.signature(create_app).parameters
        assert "start_gateway_consumer" in params
        assert params["start_gateway_consumer"].default is False

    def test_lifespan_uses_explicit_opt_in_only(self):
        """判据只有显式参数——不读 env，避免 CLI 测试遗留 env 污染。"""
        src = Path("src/agentnodes/interfaces/api/app.py").read_text(
            encoding="utf-8"
        )
        assert "AGENTNODES_START_GATEWAY_CONSUMER" not in src
        assert "def _startup_gateway_consumer" in src
        assert "opt_in=start_gateway_consumer" in src

    def test_cli_both_branches_pass_explicit_flag(self):
        src = Path(
            "src/agentnodes/interfaces/cli/commands/server.py"
        ).read_text(encoding="utf-8")
        assert src.count("start_gateway_consumer=True") == 4  # web/api × reload/普通
        assert src.count("partial(create_app, start_gateway_consumer=True)") == 2
        # 旧的两处直接启动调用已删除
        assert "gw = _start_gateway_consumer()" not in src
        assert "AGENTNODES_START_GATEWAY_CONSUMER" not in src


class TestGoalKillSwitchCanonicalOnly:
    """G2 只认 canonical 变量，legacy 旁路删除。"""

    def test_legacy_names_not_read_at_runtime(self):
        src = Path("src/agentnodes/interfaces/api/routers/goal.py").read_text(
            encoding="utf-8"
        )
        # 只检查「实际读取调用」，docstring 里提及旧名（说明其已删除）无妨
        assert 'EnvConfig.current().get_str("AGENTNODES_ENFORCE_STUDY_IDOR")' in src
        assert 'EnvConfig.current().get_str("AGENTNODES_ENFORCE_STUDY_IDOR_LEGACY")' not in src
        assert 'EnvConfig.current().get_legacy("SR_ENFORCE_STUDY_IDOR"' not in src

    def test_canonical_zero_still_bypasses(self, monkeypatch):
        from agentnodes.interfaces.api.routers import goal

        monkeypatch.setenv("AGENTNODES_ENFORCE_STUDY_IDOR", "0")
        # 旁路时函数直接 return（不抛错）——用假 request 验证不调用 enforce
        goal._session_owned(object(), "sid")  # 不应抛 HTTPException


class TestWorkspaceScope:
    """G11 schedule workspace 必须位于配置根内。"""

    def test_resolve_workspace_accepts_valid_directory(self, tmp_path):
        from agentnodes.foundation.utils import path_scope

        child = tmp_path / "project"
        child.mkdir()
        assert path_scope.resolve_workspace(child) == child

    def test_resolve_workspace_rejects_home_root(self):
        from agentnodes.foundation.utils import path_scope

        with pytest.raises(ValueError, match="must not be a volume/home root"):
            path_scope.resolve_workspace(Path.home())

    def test_resolve_workspace_rejects_non_directory(self, tmp_path):
        from agentnodes.foundation.utils import path_scope

        f = tmp_path / "file.txt"
        f.write_text("x")
        with pytest.raises(ValueError, match="not a directory"):
            path_scope.resolve_workspace(f)

    def test_resolve_workspace_rejects_volume_root(self):
        from agentnodes.foundation.utils import path_scope

        root = Path(Path.cwd().anchor)
        with pytest.raises(ValueError, match="must not be a volume/home root"):
            path_scope.resolve_workspace(root)

    def test_executor_rechecks_workspace(self):
        src = Path(
            "src/agentnodes/apps/scheduled_research/executor.py"
        ).read_text(encoding="utf-8")
        assert src.count("resolve_workspace(job.workspace)") == 2  # async + sync


class TestPlanShellRestriction:
    """G9 gateway plan 模式请求级禁 shell。"""

    def test_plan_mode_converges_allowed_tools(self):
        src = Path(
            "src/agentnodes/kernel/gateway/session_controller.py"
        ).read_text(encoding="utf-8")
        assert '"plan"' in src
        assert "_PLAN_READONLY_TOOLS" in src
        assert "kernel.session.loop_events" in src


class TestToolDeniedEvent:
    """A3-G8 tool.denied 事件注册表 + 工具侧 emit。"""

    def test_event_type_registered(self):
        from agentnodes.kernel.events.event_v2 import EventType

        assert EventType.TOOL_DENIED == "tool.denied"

    def test_tool_core_emits_denied(self):
        src = Path("src/agentnodes/kernel/agent/tools/core.py").read_text(
            encoding="utf-8"
        )
        assert src.count('"tool.denied"') == 2  # 同步 + 异步路径

    def test_emit_uses_ctx_event_channel(self):
        """复用既有 ctx.emit_event，不引入新的跨层依赖。"""
        src = Path("src/agentnodes/kernel/agent/tools/core.py").read_text(
            encoding="utf-8"
        )
        assert 'getattr(ctx, "emit_event", None) is not None' in src
