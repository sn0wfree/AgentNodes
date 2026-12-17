"""CLI 命令面门禁（P1-3 · 2026-12-04）。

依据：``docs/design/test-round2-execution-plan-20261204.md`` §4 与
[第二轮审计](./test-coverage-audit-and-plan-20261203.md) §11-P1-3。

**为什么补这里**：``interfaces/cli/__init__.py`` 是**单文件最大缺口**
（38.7%，202/378 未覆盖）——CLI 是用户直接接触的入口，改错一条命令
的接线 = 该命令对用户直接消失。argparse 纯逻辑 + monkeypatch 委派目标，
无需真进程 / 真服务器。

钉住的契约：

- **命令面快照**：`_build_parser` 的顶层命令集合与 7 个命名子 parser
  （session/skills/swarm/mcp/api/webui/compact）及其子命令；
- **`_platform_arg` 别名归一**：canonical `--an-*` 与旧名落**同一
  dest**、旧名 hidden（help 不可见但可解析）、**两者都给时 argv 后者
  赢**、旧名命中时 stderr 一次性告警（进程级去重）、不提供时
  canonical 的默认值不被 alias 的 SUPPRESS 冲掉；
- **`main()` 分派表**：11 个命令 → 各 `_dispatch_*` 的委派关系与
  透传返回码、`--llm-list-profiles` 早退、无命令 → 帮助 + 0；
- **swarm run 的 workspace 校验在 dispatch 层**（required=True 会弄坏
  hidden alias——批 C 裁决）：缺参 → stderr 提示 + 退出码 2；
- **遗留 `cmd_status` / `cmd_reproduce`** 的文件协议（tmp_path 工作区）。

诚实边界：`cmd_run_onboarding` 依赖 rich TTY 交互，不在本文件；
`serve`/`api serve`/`webui serve`/`mcp serve` 只钉「派给了谁」，
不真启动服务器。
"""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any

import pytest

import agentnodes.interfaces.cli as cli
from agentnodes.interfaces.cli import (
    _build_parser,
    _dispatch_api,
    _dispatch_compact,
    _dispatch_hangs,
    _dispatch_mcp,
    _dispatch_serve,
    _dispatch_session,
    _dispatch_skills,
    _dispatch_swarm,
    _dispatch_webui,
    _platform_arg,
    cmd_reproduce,
    cmd_status,
    main,
)

# ── 夹具 ─────────────────────────────────────────────────────────────


@pytest.fixture()
def parser_pair():
    return _build_parser()


@pytest.fixture()
def alias_warned_clean(monkeypatch):
    """清空进程级别名告警去重集——让「告警一次」可确定性断言。"""
    monkeypatch.setattr(cli, "_ALIAS_WARNED", set())


def _recorder(code: int = 7, *, name: str = "rec"):
    calls: list[Any] = []

    def _fn(*args: Any) -> int:  # noqa: ANN002, ANN003
        calls.append(args)
        return code

    _fn.calls = calls
    _fn.__name__ = name
    return _fn


def _argv(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr(sys, "argv", ["agentnodes", *args])


# ── 1. 命令面快照 ───────────────────────────────────────────────────


class TestBuildParser:
    def test_named_subparsers_are_returned(self, parser_pair):
        parser, named = parser_pair
        assert parser.prog == "agentnodes"
        assert set(named) == {
            "session", "skills", "swarm", "mcp", "api", "webui", "compact",
            "gene",
        }

    @pytest.mark.parametrize("argv,expected", [
        (["session", "list", "--limit", "5"],
         {"command": "session", "session_command": "list", "limit": 5}),
        (["session", "show", "abc"],
         {"command": "session", "session_command": "show",
          "session_id": "abc"}),
        (["session", "fork", "abc", "--boundary", "after", "--at-seq", "3"],
         {"command": "session", "session_command": "fork",
          "session_id": "abc", "boundary": "after", "at_seq": 3}),
        (["skills", "search", "rl"],
         {"command": "skills", "skills_command": "search", "query": "rl"}),
        (["swarm", "run", "p1", "--task", "t"],
         {"command": "swarm", "swarm_command": "run", "name": "p1",
          "task": "t"}),
        (["mcp", "serve", "--transport", "sse", "--port", "9001"],
         {"command": "mcp", "mcp_command": "serve", "transport": "sse",
          "port": 9001}),
        (["api", "serve", "--port", "8765"],
         {"command": "api", "api_command": "serve", "port": 8765}),
        (["webui", "serve"],
         {"command": "webui", "webui_command": "serve"}),
        (["compact", "show"],
         {"command": "compact", "compact_command": "show"}),
        (["hangs", "--hours", "2", "--limit", "7"],
         {"command": "hangs", "hours": 2.0, "limit": 7}),
        (["serve", "--port", "8800", "--api-only"],
         {"command": "serve", "port": 8800, "api_only": True}),
    ])
    def test_parse_shapes(self, parser_pair, argv: list[str], expected: dict):
        parser, _ = parser_pair
        args = parser.parse_args(argv)
        for key, value in expected.items():
            assert getattr(args, key) == value, f"{key} != {value}"

    def test_hangs_defaults(self, parser_pair):
        parser, _ = parser_pair
        args = parser.parse_args(["hangs"])
        assert args.hours == 24
        assert args.limit == 50

    def test_fork_boundary_choices_enforced(self, parser_pair):
        parser, _ = parser_pair
        with pytest.raises(SystemExit):
            parser.parse_args(["session", "fork", "abc", "--boundary", "x"])

    def test_registered_core_commands_present(self, parser_pair):
        """init/status/reproduce 走 @cli_command 注册面（Phase 2.2）。

        命令集合随「做减法」批次演进（run/evaluate 等已移除）——只钉
        仍存在的注册命令的存在性，不锁全集。
        """
        parser, _ = parser_pair
        choices: set = set()
        for a in parser._actions:  # noqa: SLF001 — 内省子命令名
            choices |= set(getattr(a, "choices", {}) or {})
        assert {"init", "status", "reproduce"} <= choices


# ── 2. _platform_arg 别名归一 ───────────────────────────────────────


class TestPlatformArg:
    def _parser_with_alias(self) -> Any:
        import argparse

        p = argparse.ArgumentParser()
        _platform_arg(p, "--an-workspace", "--workspace", dest="workspace",
                      short="-w", default=".", help_text="工作区路径")
        return p

    def test_canonical_and_alias_share_dest(self, parser_pair):
        parser, _ = parser_pair
        serve = parser.parse_args(["serve", "--an-workspace", "/a"])
        assert serve.workspace == "/a"

    def test_alias_still_works(self, parser_pair):
        serve = parser_pair[0].parse_args(["serve", "--workspace", "/b"])
        assert serve.workspace == "/b"

    def test_alias_short_form_works(self, parser_pair):
        serve = parser_pair[0].parse_args(["serve", "-w", "/c"])
        assert serve.workspace == "/c"

    def test_last_occurrence_wins(self, parser_pair):
        """canonical 与旧名都给 → argv 里后出现者赢。"""
        serve = parser_pair[0].parse_args(
            ["serve", "--an-workspace", "/first", "--workspace", "/second"],
        )
        assert serve.workspace == "/second"

    def test_default_survives_when_neither_given(self, parser_pair):
        """alias 的 default=SUPPRESS 不得冲掉 canonical 的默认值。"""
        serve = parser_pair[0].parse_args(["serve"])
        assert serve.workspace == "."

    def test_alias_warns_once_on_stderr(self, alias_warned_clean, capsys):
        """旧名命中 → stderr 一次性告警（继续工作但明确喊出来）。"""
        parser_pair2 = _build_parser()
        out = parser_pair2[0].parse_args(["serve", "--workspace", "/x"])
        err = capsys.readouterr().err
        assert "deprecated" in err
        assert "--workspace" in err
        assert out.workspace == "/x"

    def test_alias_warning_is_deduped(self, alias_warned_clean, capsys):
        p1 = _build_parser()
        p1[0].parse_args(["serve", "--workspace", "/x"])
        capsys.readouterr()
        p2 = _build_parser()
        p2[0].parse_args(["serve", "--workspace", "/y"])
        assert capsys.readouterr().err == "", "同一 flag 只告警一次"


# ── 3. main() 分派表 ────────────────────────────────────────────────


class TestMainDispatch:
    @pytest.mark.parametrize("argv,key", [
        (["session", "list"], "session"),
        (["hangs"], "hangs"),
        (["skills", "list"], "skills"),
        (["swarm", "list"], "swarm"),
        (["mcp", "list-tools"], "mcp"),
        (["schedule", "list"], "schedule"),
        (["api", "serve"], "api"),
        (["webui", "serve"], "webui"),
        (["compact", "show"], "compact"),
        (["serve"], "serve"),
    ])
    def test_dispatch_table_wiring(self, monkeypatch, argv: list[str],
                                   key: str):
        """main 把每个命令派给对应的 _dispatch_*，返回码透传。"""
        rec = _recorder(code=9, name=f"dispatch_{key}")
        monkeypatch.setattr(cli, f"_dispatch_{key}", rec)
        _argv(monkeypatch, *argv)
        assert main() == 9
        assert rec.calls, f"{key} 未被派发"
        args, parsers = rec.calls[0]
        assert getattr(args, "command") == key
        assert isinstance(parsers, dict)

    def test_llm_list_profiles_early_exit(self, monkeypatch):
        rec = _recorder(code=5, name="llm_list_profiles")
        monkeypatch.setattr(cli, "_cmd_llm_list_profiles", rec)
        _argv(monkeypatch, "--llm-list-profiles")
        assert main() == 5

    def test_no_command_prints_help_and_returns_zero(
        self, monkeypatch, capsys,
    ):
        _argv(monkeypatch)
        assert main() == 0
        assert "usage" in capsys.readouterr().out.lower()

    def test_unknown_command_exits_with_usage_error(self, monkeypatch):
        _argv(monkeypatch, "no-such-command")
        with pytest.raises(SystemExit) as ei:
            main()
        assert ei.value.code == 2

    def test_registered_handler_path(self, monkeypatch):
        """Phase 2.2：带 handler 的注册命令直接调 handler，不走分派表。"""
        rec = _recorder(code=11, name="handler")
        monkeypatch.setattr(
            cli, "_build_parser",
            lambda: _build_parser_with_handler(rec),
        )
        _argv(monkeypatch, "status")
        assert main() == 11
        assert rec.calls and rec.calls[0][0].command == "status"


def _build_parser_with_handler(handler_fn: Any):
    """构造一个最小 parser：status 子命令带 set_defaults(handler=...)。

    模拟 @cli_command 注册面给 args.handler 的路径（不动真注册表）。
    """
    import argparse

    parser = argparse.ArgumentParser(prog="agentnodes")
    sub = parser.add_subparsers(dest="command")
    sp = sub.add_parser("status")
    sp.set_defaults(handler=handler_fn)
    return parser, {}


# ── 4. 各 _dispatch_* 的子命令路由 ──────────────────────────────────


def _parsers() -> dict:
    return _build_parser()[1]


class TestDispatchSession:
    def test_stats_is_retired(self, capsys):
        args = SimpleNamespace(session_command="stats")
        assert _dispatch_session(args, _parsers()) == 0
        assert "已退役" in capsys.readouterr().out

    @pytest.mark.parametrize("sub,fn_name", [
        ("list", "cmd_session_list"),
        ("show", "cmd_session_show"),
        ("search", "cmd_session_search"),
        ("delete", "cmd_session_delete"),
        ("fork", "cmd_session_fork"),
    ])
    def test_subcommand_routing(self, monkeypatch, sub: str, fn_name: str):
        rec = _recorder(code=3, name=fn_name)
        monkeypatch.setattr(cli, fn_name, rec)
        args = SimpleNamespace(session_command=sub)
        assert _dispatch_session(args, _parsers()) == 3
        assert rec.calls and rec.calls[0][0] is args

    def test_fallback_prints_subparser_help(self, capsys):
        args = SimpleNamespace(session_command=None)
        assert _dispatch_session(args, _parsers()) == 0
        assert "session" in capsys.readouterr().out


class TestDispatchSkills:
    @pytest.mark.parametrize("sub,fn_name", [
        ("list", "cmd_skills_list"),
        ("show", "cmd_skills_show"),
        ("search", "cmd_skills_search"),
    ])
    def test_subcommand_routing(self, monkeypatch, sub: str, fn_name: str):
        rec = _recorder(code=4, name=fn_name)
        monkeypatch.setattr(cli, fn_name, rec)
        args = SimpleNamespace(skills_command=sub)
        assert _dispatch_skills(args, _parsers()) == 4

    def test_fallback(self, capsys):
        assert _dispatch_skills(
            SimpleNamespace(skills_command=None), _parsers(),
        ) == 0


class TestDispatchSwarm:
    def test_run_without_workspace_is_usage_error(self, capsys):
        """批 C：workspace 必需性在 dispatch 层校验（退出码 2 = 用法错误）。

        required=True 会弄坏 hidden alias（argparse 的 required 按 action
        是否被"见过"计，只给旧名会误报缺参）。
        """
        args = SimpleNamespace(swarm_command="run", workspace=None)
        assert _dispatch_swarm(args, _parsers()) == 2
        err = capsys.readouterr().err
        assert "--an-workspace" in err
        assert "--workspace" in err, "旧名迁移提示必须保留"

    def test_run_with_workspace_delegates(self, monkeypatch):
        rec = _recorder(code=6, name="cmd_swarm_run")
        monkeypatch.setattr(cli, "cmd_swarm_run", rec)
        args = SimpleNamespace(swarm_command="run", workspace="/ws")
        assert _dispatch_swarm(args, _parsers()) == 6
        assert rec.calls and rec.calls[0][0] is args

    @pytest.mark.parametrize("sub,fn_name", [
        ("list", "cmd_swarm_list"),
        ("inspect", "cmd_swarm_inspect"),
        ("cancel", "cmd_swarm_cancel"),
    ])
    def test_subcommand_routing(self, monkeypatch, sub: str, fn_name: str):
        rec = _recorder(code=8, name=fn_name)
        monkeypatch.setattr(cli, fn_name, rec)
        args = SimpleNamespace(swarm_command=sub)
        assert _dispatch_swarm(args, _parsers()) == 8

    def test_fallback(self):
        assert _dispatch_swarm(
            SimpleNamespace(swarm_command=None), _parsers(),
        ) == 0


class TestDispatchMcpApiWebuiCompactServe:
    def test_mcp_routing(self, monkeypatch):
        serve = _recorder(code=1, name="cmd_mcp_serve")
        tools = _recorder(code=2, name="cmd_mcp_list_tools")
        monkeypatch.setattr(cli, "cmd_mcp_serve", serve)
        monkeypatch.setattr(cli, "cmd_mcp_list_tools", tools)
        assert _dispatch_mcp(
            SimpleNamespace(mcp_command="serve"), _parsers(),
        ) == 1
        assert _dispatch_mcp(
            SimpleNamespace(mcp_command="list-tools"), _parsers(),
        ) == 2

    def test_mcp_fallback(self, capsys):
        assert _dispatch_mcp(
            SimpleNamespace(mcp_command=None), _parsers(),
        ) == 0
        assert "mcp" in capsys.readouterr().out

    def test_api_routing_and_fallback(self, monkeypatch, capsys):
        rec = _recorder(code=5, name="cmd_api_serve")
        monkeypatch.setattr(cli, "cmd_api_serve", rec)
        assert _dispatch_api(
            SimpleNamespace(api_command="serve"), _parsers(),
        ) == 5
        assert _dispatch_api(
            SimpleNamespace(api_command=None), _parsers(),
        ) == 0
        assert "api" in capsys.readouterr().out

    def test_webui_routing_and_fallback(self, monkeypatch, capsys):
        rec = _recorder(code=6, name="cmd_webui_serve")
        monkeypatch.setattr(cli, "cmd_webui_serve", rec)
        assert _dispatch_webui(
            SimpleNamespace(webui_command="serve"), _parsers(),
        ) == 6
        assert _dispatch_webui(
            SimpleNamespace(webui_command=None), _parsers(),
        ) == 0
        assert "webui" in capsys.readouterr().out

    def test_compact_show_routing(self, monkeypatch):
        import agentnodes.interfaces.cli.commands.compact_show as compact_show

        rec = _recorder(code=7, name="cmd_compact_show")
        monkeypatch.setattr(compact_show, "cmd_compact_show", rec)
        args = SimpleNamespace(compact_command="show")
        assert _dispatch_compact(args, _parsers()) == 7
        assert rec.calls and rec.calls[0][0] is args

    def test_compact_fallback(self, capsys):
        assert _dispatch_compact(
            SimpleNamespace(compact_command=None), _parsers(),
        ) == 0
        assert "compact" in capsys.readouterr().out

    def test_serve_delegates_to_merged(self, monkeypatch):
        import agentnodes.interfaces.cli.commands.merged as merged

        rec = _recorder(code=12, name="dispatch_serve")
        monkeypatch.setattr(merged, "dispatch_serve", rec)
        args = SimpleNamespace(command="serve")
        assert _dispatch_serve(args, _parsers()) == 12
        assert rec.calls and rec.calls[0][0] is args


class TestDispatchSchedule:
    @pytest.mark.parametrize("sub,fn_name", [
        ("create", "cmd_schedule_create"),
        ("list", "cmd_schedule_list"),
        ("show", "cmd_schedule_show"),
        ("cancel", "cmd_schedule_cancel"),
        ("delete", "cmd_schedule_delete"),
        ("run", "cmd_schedule_run"),
        ("start", "cmd_schedule_start"),
    ])
    def test_subcommand_routing(self, monkeypatch, sub: str, fn_name: str):
        import agentnodes.apps.scheduled_research.cli as sched_cli

        rec = _recorder(code=10, name=fn_name)
        monkeypatch.setattr(sched_cli, fn_name, rec)
        args = SimpleNamespace(schedule_command=sub)
        assert cli._dispatch_schedule(args, _parsers()) == 10

    def test_fallback_returns_zero(self):
        assert cli._dispatch_schedule(
            SimpleNamespace(schedule_command=None), _parsers(),
        ) == 0


class TestDispatchHangs:
    def test_report_is_printed(self, monkeypatch, capsys):
        """卡死防护事件报告的打印面（store 用假件，不碰真 DB）。"""
        class _FakeStore:
            def __init__(self) -> None:
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def report(self, hours: float, limit: int) -> dict:
                assert hours == 24 and limit == 50
                return {
                    "total_events": 2,
                    "by_type": {"stall": 1, "deadline": 1},
                    "by_study": [{"study_id": "s-1", "count": 2}],
                    "recent": [{
                        "created_at_iso": "2026-12-04T10:00:00",
                        "event_type": "stall",
                        "study_id": "s-1",
                    }],
                }

        import agentnodes.foundation.observability.hanging_events as he

        monkeypatch.setattr(he, "HangingEventsStore", _FakeStore)
        args = SimpleNamespace(hours=24, limit=50)
        assert _dispatch_hangs(args, _parsers()) == 0
        out = capsys.readouterr().out
        assert "卡死防护事件报告" in out
        assert "stall" in out
        assert "s-1" in out


# ── 5. 遗留 cmd_status / cmd_reproduce（文件协议）──────────────────


def _make_workspace(tmp_path, *, name: str = "ws1",
                    strategies: list | None = None) -> Any:
    root = tmp_path / "ws"
    root.mkdir()
    import yaml

    (root / "config.yaml").write_text(yaml.safe_dump({
        "workspace": {"name": name, "default_strategy": None},
        "strategies": strategies or [],
    }), encoding="utf-8")
    return root


class TestCmdStatus:
    def test_invalid_workspace_returns_one(self, tmp_path, capsys):
        empty = tmp_path / "empty"
        empty.mkdir()
        assert cmd_status(SimpleNamespace(path=str(empty))) == 1
        assert "不是有效的工作区" in capsys.readouterr().out

    def test_valid_workspace_lists_strategies(self, tmp_path, capsys):
        ws = _make_workspace(tmp_path, name="动量研究", strategies=[
            {"name": "mom", "type": "ts", "goal_metric": "calmar"},
        ])
        assert cmd_status(SimpleNamespace(path=str(ws))) == 0
        out = capsys.readouterr().out
        assert "动量研究" in out
        assert "mom" in out
        assert "无 runs 目录" in out

    def test_results_tsv_counts(self, tmp_path, capsys):
        ws = _make_workspace(tmp_path, strategies=[{"name": "mom"}])
        runs = ws / "strategies" / "mom" / "runs"
        runs.mkdir(parents=True)
        (runs / "run_0001").mkdir()
        header = "run\tdate\tstatus\tcalmar\tnote\n"
        rows = (
            "run_0001\t2026-01-01\tkeep\t1.5\tok\n"
            "run_0002\t2026-01-02\tdiscard\t0.1\tbad\n"
            "run_0003\t2026-01-03\tkeep\t2.0\tgood\n"
        )
        (runs / "results.tsv").write_text(header + rows, encoding="utf-8")
        assert cmd_status(SimpleNamespace(path=str(ws))) == 0
        out = capsys.readouterr().out
        assert "3 轮 (keep: 2, discard: 1)" in out
        assert "run_0003" in out

    def test_runs_without_results_tsv(self, tmp_path, capsys):
        ws = _make_workspace(tmp_path, strategies=[{"name": "mom"}])
        runs = ws / "strategies" / "mom" / "runs"
        runs.mkdir(parents=True)
        (runs / "run_0001").mkdir()
        assert cmd_status(SimpleNamespace(path=str(ws))) == 0
        assert "1 个目录" in capsys.readouterr().out

    def test_duckdb_absent_is_reported(self, tmp_path, capsys):
        ws = _make_workspace(tmp_path)
        assert cmd_status(SimpleNamespace(path=str(ws))) == 0
        assert "不存在" in capsys.readouterr().out


class TestCmdReproduce:
    def _strategy_with_run(self, tmp_path, *, with_snapshot: bool = True,
                           with_current: bool = False,
                           with_metrics: bool = False) -> Any:
        ws = _make_workspace(tmp_path, strategies=[{"name": "mom"}])
        run_dir = ws / "strategies" / "mom" / "runs" / "run_0001"
        run_dir.mkdir(parents=True)
        if with_snapshot:
            (run_dir / "strategy.py").write_text("# snapshot", encoding="utf-8")
        strategy_dir = ws / "strategies" / "mom"
        if with_current:
            (strategy_dir / "strategy.py").write_text(
                "# current", encoding="utf-8",
            )
        if with_metrics:
            import json

            (run_dir / "metrics.json").write_text(json.dumps({
                "run": "run_0001", "commit": "abc", "timestamp": "t",
                "calmar": 1.7, "sharpe": 0.9,
            }), encoding="utf-8")
        return ws

    def test_invalid_workspace_returns_one(self, tmp_path):
        empty = tmp_path / "empty"
        empty.mkdir()
        args = SimpleNamespace(path=str(empty), strategy=None, run=None)
        assert cmd_reproduce(args) == 1

    def test_missing_run_name_returns_one(self, tmp_path, capsys):
        ws = self._strategy_with_run(tmp_path)
        args = SimpleNamespace(path=str(ws), strategy=None, run=None)
        assert cmd_reproduce(args) == 1
        assert "--strategy" in capsys.readouterr().out or "策略名称" in (
            capsys.readouterr().out
        )

    def test_missing_run_arg_returns_one(self, tmp_path):
        ws = self._strategy_with_run(tmp_path)
        args = SimpleNamespace(path=str(ws), strategy="mom", run=None)
        assert cmd_reproduce(args) == 1

    def test_missing_run_dir_returns_one(self, tmp_path, capsys):
        ws = self._strategy_with_run(tmp_path, with_snapshot=False)
        args = SimpleNamespace(path=str(ws), strategy="mom", run="run_9999")
        assert cmd_reproduce(args) == 1
        assert "Run 目录不存在" in capsys.readouterr().out

    def test_missing_snapshot_returns_one(self, tmp_path, capsys):
        ws = self._strategy_with_run(tmp_path, with_snapshot=False)
        args = SimpleNamespace(path=str(ws), strategy="mom", run="run_0001")
        assert cmd_reproduce(args) == 1
        assert "快照文件不存在" in capsys.readouterr().out

    def test_happy_path_restores_snapshot_with_backup(
        self, tmp_path, capsys,
    ):
        ws = self._strategy_with_run(
            tmp_path, with_current=True, with_metrics=True,
        )
        args = SimpleNamespace(path=str(ws), strategy="mom", run="run_0001")
        assert cmd_reproduce(args) == 0
        strategy_dir = ws / "strategies" / "mom"
        assert (strategy_dir / "strategy.py").read_text(
            encoding="utf-8") == "# snapshot"
        assert (strategy_dir / "strategy.py.bak").read_text(
            encoding="utf-8") == "# current"
        out = capsys.readouterr().out
        assert "备份当前配置" in out
        assert "calmar" in out, "metrics.json 的指标必须被展示"

    def test_restore_without_existing_current(self, tmp_path, capsys):
        ws = self._strategy_with_run(tmp_path, with_current=False)
        args = SimpleNamespace(path=str(ws), strategy="mom", run="run_0001")
        assert cmd_reproduce(args) == 0
        out = capsys.readouterr().out
        assert "备份当前配置" not in out, "无现策略时不得谎报备份"
        assert (ws / "strategies" / "mom" / "strategy.py").exists()


# ── 6. _wipe_existing_env ───────────────────────────────────────────


class TestWipeExistingEnv:
    def test_removes_legacy_dir(self, tmp_path, monkeypatch):
        import agentnodes.interfaces.cli.onboard as onboard

        llm_json = tmp_path / "llm.json"
        monkeypatch.setattr(onboard, "_QUANTNODES_LLM_JSON_PATH", llm_json)
        legacy = tmp_path / "agentnodes"
        legacy.mkdir()
        (legacy / "junk.txt").write_text("x", encoding="utf-8")
        cli._wipe_existing_env()
        assert not legacy.exists()

    def test_absent_legacy_dir_is_noop(self, tmp_path, monkeypatch):
        import agentnodes.interfaces.cli.onboard as onboard

        monkeypatch.setattr(
            onboard, "_QUANTNODES_LLM_JSON_PATH", tmp_path / "llm.json",
        )
        cli._wipe_existing_env()  # 不抛即通过


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
