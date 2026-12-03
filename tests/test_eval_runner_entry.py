"""评测运行器入口门禁（P2-2 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P2。

**为什么盯这个文件**：``evals/run_evals_llm.py`` 是**所有「成功率」结论
的来源**——它跑真 LLM、产出 scorecard、打印 mean / pass@0.7。审计记它
40.7%，未覆盖的是两处**纯逻辑**（不需要真 LLM 也能钉）：

- ``_elapsed_ms``：延迟口径的 **passthrough**（不是二次计时）——
  ``elapsed_s`` 优先、``elapsed_ms`` 兜底、缺失 → 0（表示「无样本」而不是
  「0 毫秒」）、非法值 → 0。改错会让评测记录里的延迟失真（一次 LLM 请求
  ~300ms，误算成 0 会让延迟维度失去意义）。
- ``main``：命令行契约——``--only`` 过滤、``--json`` 机器可读输出、
  人类可读输出、退出码。改错会让「跑出来的分数是哪几条任务的」说不清。

本文件把 ``_run_one`` 换成**假件**（不跑真 LLM、不花钱、不联网），
因此可以在 CI 里稳定跑。真正的在线路径（真 LLM 跑真任务）不在此范围。

诚实边界：**不验证 LLM 真的能跑出高分**（那是 eval 的业务问题）——
本文件只验证「记录的形状与口径」不被改坏。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentnodes.evals import run_evals_llm as runner
from agentnodes.evals.scorecard import RunRecord


class TestElapsedMs:
    """延迟口径：passthrough，不二次计时。"""

    def test_elapsed_s_is_preferred(self):
        assert runner._elapsed_ms({"elapsed_s": 1.5}) == 1500

    def test_elapsed_ms_is_fallback(self):
        assert runner._elapsed_ms({"elapsed_ms": 250}) == 250

    def test_elapsed_s_wins_over_elapsed_ms(self):
        assert runner._elapsed_ms({"elapsed_s": 2.0, "elapsed_ms": 999}) == 2000

    def test_missing_metrics_mean_no_sample(self):
        """缺失 → 0（「没有样本」而不是「0 毫秒」）。"""
        assert runner._elapsed_ms({}) == 0
        assert runner._elapsed_ms({"elapsed_s": None}) == 0

    def test_invalid_value_is_zero(self):
        assert runner._elapsed_ms({"elapsed_s": "abc"}) == 0
        assert runner._elapsed_ms({"elapsed_s": object()}) == 0

    def test_float_seconds_round(self):
        assert runner._elapsed_ms({"elapsed_s": 0.1234}) == 123


def _write_tasks(path: Path, ids: list[str]) -> Path:
    path.write_text(
        "".join(
            json.dumps({"id": i, "prompt": f"做 {i}"}, ensure_ascii=False) + "\n"
            for i in ids
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def stub_run(monkeypatch):
    """把 ``_run_one`` 换成假件：记录被调用的 task，返回固定记录。"""
    calls: list[tuple[str, int]] = []

    def _fake(task, *, workspace, max_iterations=6):  # noqa: ANN001, ANN202
        calls.append((task.id, max_iterations))
        return RunRecord(
            task_id=task.id,
            tools_used=["read_file"],
            tokens_used=100,
            finished_reason="stop",
            answer=f"完成 {task.id}",
            success=True,
            iterations=1,
            tool_calls_made=1,
            tool_sequence=["read_file"],
            duration_ms=42,
        )

    monkeypatch.setattr(runner, "_run_one", _fake)
    return calls


class TestRunnerMain:
    def test_runs_all_tasks_and_reports(self, tmp_path, stub_run, capsys):
        tasks = _write_tasks(tmp_path / "tasks.jsonl", ["a", "b"])
        rc = runner.main([
            "--tasks", str(tasks),
            "--workspace", str(tmp_path / "ws"),
        ])
        assert rc == 0
        assert [c[0] for c in stub_run] == ["a", "b"]
        out = capsys.readouterr().out
        assert "mean=" in out
        assert "pass@0.7=" in out
        assert "n=2" in out
        # 人类可读输出逐任务一行
        assert "a: " in out and "b: " in out

    def test_only_filters_tasks(self, tmp_path, stub_run, capsys):
        tasks = _write_tasks(tmp_path / "tasks.jsonl", ["a", "b", "c"])
        rc = runner.main([
            "--tasks", str(tasks),
            "--workspace", str(tmp_path / "ws"),
            "--only", "a, c",
        ])
        assert rc == 0
        assert [c[0] for c in stub_run] == ["a", "c"]

    def test_max_iterations_is_passed_through(self, tmp_path, stub_run):
        tasks = _write_tasks(tmp_path / "tasks.jsonl", ["a"])
        runner.main([
            "--tasks", str(tasks),
            "--workspace", str(tmp_path / "ws"),
            "--max-iterations", "3",
        ])
        assert stub_run[0][1] == 3

    def test_json_output_is_machine_readable(self, tmp_path, stub_run, capsys):
        tasks = _write_tasks(tmp_path / "tasks.jsonl", ["a"])
        rc = runner.main([
            "--tasks", str(tasks),
            "--workspace", str(tmp_path / "ws"),
            "--json",
        ])
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["n"] == 1
        assert payload["mean"] == 1.0
        assert payload["pass_rate@0.7"] == 1.0
        assert payload["tasks"][0]["id"] == "a"
        # 延迟口径随记录透传
        assert payload["tasks"][0]["duration_ms"] == 42

    def test_workspace_is_created(self, tmp_path, stub_run):
        tasks = _write_tasks(tmp_path / "tasks.jsonl", ["a"])
        ws = tmp_path / "nested" / "ws"
        runner.main([
            "--tasks", str(tasks),
            "--workspace", str(ws),
        ])
        assert ws.is_dir()

    def test_error_is_reported_but_run_continues(
        self, tmp_path, monkeypatch, capsys,
    ):
        """单条任务报错 → 记录到 stderr 并继续跑后面的任务（不中断整批）。"""
        tasks = _write_tasks(tmp_path / "tasks.jsonl", ["a", "b"])

        def _fake(task, *, workspace, max_iterations=6):  # noqa: ANN001, ANN202
            if task.id == "a":
                return RunRecord(
                    task_id="a", finished_reason="error", success=False,
                    error="RuntimeError: boom",
                )
            return RunRecord(task_id="b", answer="ok", success=True)

        monkeypatch.setattr(runner, "_run_one", _fake)
        rc = runner.main([
            "--tasks", str(tasks),
            "--workspace", str(tmp_path / "ws"),
        ])
        assert rc == 0
        err = capsys.readouterr().err
        assert "error=RuntimeError: boom" in err
        assert "reason=error" in err


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
