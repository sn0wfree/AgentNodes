"""隔离 worker 协议门禁（P1-4 补测批 · 2026-12-03）。

依据：``docs/design/test-coverage-audit-and-plan-20261203.md`` §5-P1。

**关键发现（改写了这个补测项的定性）**：审计把
``kernel/agent/tools/_isolation_worker.py`` 记成「11.9%，几乎裸奔」——
但**那是测量假象**：worker 是**独立子进程**执行的
（``python -m agentnodes.kernel.agent.tools._isolation_worker --worker``），
coverage 只统计父进程，子进程的代码行**永远进不了报告**。事实上
``tests/test_isolation_channel.py`` 已经端到端跑过它（真 spawn、真审批
往返、真工具执行）。

所以这个补测项的价值**不是**「补覆盖率」，而是：

1. 让 worker 的代码行**在进程内可见**（把 ``_worker_loop`` 用 stdin/stdout
   重定向驱动一遍）→ 覆盖率数字从此**有意义**，后续改动掉行会立刻显形；
2. 把**协议契约**钉死：任务信封版本、call_id 回显、白名单外 ctx 键拒绝、
   未知工具、审批往返、解码失败不毒化 worker。

**为什么值得单独一批**：worker 是安全边界（子进程 + ctx 白名单），
它的行为错误不会在父进程里显形（父进程只看到「结果行缺失」）。

诚实边界：本文件**不替代**真 spawn 的端到端验证（那部分在
``test_isolation_channel.py``，win32 gate）；这里验证的是 worker 内部的
协议与分支，进程隔离本身由那份用例负责。
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from agentnodes.kernel.agent.tools import _isolation_worker as worker_mod

#: 隔离上下文的 workspace 必须**绝对路径**且不含 '..'（跨平台）——
#: Windows 要盘符，POSIX 以 / 开头。硬编码 'D:/probe-ws' 在 POSIX 上会被判非法
#: （实测：CI 的 ubuntu unit 车道因此红，而本机 Windows 全绿）。
_PROBE_WS = "C:/probe-ws" if sys.platform == "win32" else "/probe-ws"
#: 普通工作区路径（同样必须绝对、跨平台）。
_WS = "C:/ws" if sys.platform == "win32" else "/ws"

# ── 驱动夹具 ─────────────────────────────────────────────────────────


def _task(
    tool: str,
    args: dict | None = None,
    *,
    call_id: str = "c-1",
    v: int = worker_mod.TASK_V,
    ctx: dict | None = None,
) -> dict:
    """一条任务行（与 isolation.py 的 channel.send 形状一致）。"""
    return {
        "v": v,
        "call_id": call_id,
        "tool": tool,
        "args": args or {},
        "ctx": {"ctx_v": 1} if ctx is None else ctx,
    }


def _run_worker(
    monkeypatch: pytest.MonkeyPatch,
    lines: list[str],
) -> tuple[list[dict], int]:
    """在**进程内**跑一轮 worker loop。

    - stdin 喂协议行、stdout 收协议帧（worker 的 stdout guard 会把
      ``sys.stdout`` 换成 stderr，协议帧走启动时保存的原始 stdout）；
    - 关掉 ``configure_logging``——它会改**全局** root logger handler，
      污染同进程后续用例的日志捕获（模块内不得自行装 handler 的纪律
      在这里表现为测试不接管全局装配）。
    """
    monkeypatch.setattr(worker_mod, "_PROTOCOL_OUT", None)
    monkeypatch.setattr(
        "agentnodes.foundation.observability.logging_setup.configure_logging",
        lambda *a, **k: None,
    )
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(lines)))
    monkeypatch.setattr(sys, "stdout", out)
    rc = worker_mod._worker_loop()
    frames = [
        json.loads(line)
        for line in out.getvalue().splitlines()
        if line.strip()
    ]
    return frames, rc


def _feed(monkeypatch: pytest.MonkeyPatch, *tasks: dict) -> tuple[list[dict], int]:
    return _run_worker(
        monkeypatch, [json.dumps(t, ensure_ascii=False) + "\n" for t in tasks],
    )


def _results(frames: list[dict]) -> list[dict]:
    return [f["result"] for f in frames if "result" in f]


# ── 1. 基本往返 ─────────────────────────────────────────────────────


class TestWorkerProtocol:
    def test_probe_context_roundtrip(self, monkeypatch):
        frames, rc = _feed(
            monkeypatch,
            _task("probe_context", {"payload": "hello"}),
        )
        assert rc == 0, "stdin EOF → worker 正常退出"
        results = _results(frames)
        assert results[-1]["status"] == "ok"
        assert results[-1]["echo"] == "hello"

    def test_call_id_is_echoed_on_every_frame(self, monkeypatch):
        """每条回传行都回显 call_id（父侧按 id 过滤迟到结果）。"""
        frames, _ = _feed(
            monkeypatch,
            _task("probe_context", {"payload": "x"}, call_id="call-42"),
        )
        assert frames, "worker 必须回传至少一帧"
        assert all(f["call_id"] == "call-42" for f in frames)

    def test_progress_event_precedes_result(self, monkeypatch):
        """probe_context 先发 progress 再发 result（父侧按序渲染）。"""
        frames, _ = _feed(
            monkeypatch,
            _task(
                "probe_context", {"payload": "x"},
                ctx={"ctx_v": 1, "workspace": _PROBE_WS, "session_id": "s-1"},
            ),
        )
        kinds = [f.get("ev") or "result" for f in frames]
        assert kinds == ["progress", "result"]
        progress = frames[0]
        # worker 侧 workspace 是 Path → str 后的平台原生形式
        assert progress["ctx_workspace"] == str(Path(_PROBE_WS))
        assert progress["ctx_session"] == "s-1"

    def test_blank_lines_are_skipped(self, monkeypatch):
        """空行跳过，不当作任务处理。"""
        frames, rc = _run_worker(
            monkeypatch,
            ["\n", json.dumps(_task("probe_context", {"payload": "x"})) + "\n"],
        )
        assert rc == 0
        assert _results(frames)[-1]["status"] == "ok"


# ── 2. 任务信封校验 ─────────────────────────────────────────────────


class TestEnvelopeValidation:
    def test_version_mismatch_is_rejected(self, monkeypatch):
        """信封版本不兼容 → 结构化错误行，worker 继续健康。"""
        frames, _ = _feed(
            monkeypatch,
            _task("probe_context", {"payload": "x"}, v=999),
            _task("probe_context", {"payload": "after"}),
        )
        results = _results(frames)
        assert results[0]["status"] == "error"
        assert "incompatible" in results[0]["error"]
        # 解码失败不毒化 worker：下一条任务照常
        assert results[-1]["status"] == "ok"
        assert results[-1]["echo"] == "after"

    def test_missing_call_id_is_rejected(self, monkeypatch):
        frames, _ = _feed(monkeypatch, _task("probe_context", {}, call_id=""))
        results = _results(frames)
        assert results[0]["status"] == "error"
        assert "call_id" in results[0]["error"]

    def test_permission_response_line_is_ignored(self, monkeypatch):
        """父进程的审批响应行不是任务（op=permission_response → 跳过）。"""
        resp = {
            "v": worker_mod.TASK_V, "call_id": "c-1",
            "op": "permission_response", "id": "p-1", "action": "allow",
        }
        frames, rc = _run_worker(
            monkeypatch,
            [json.dumps(resp) + "\n", json.dumps(_task("probe_context", {"payload": "x"})) + "\n"],
        )
        assert rc == 0
        assert _results(frames)[-1]["status"] == "ok"


# ── 2b. 非法 JSON 任务行（父 → worker 方向）─────────────────────────


class TestMalformedTaskLine:
    """父进程发来非法 JSON —— worker 必须活着（缺陷收尾项 2）。

    **缺陷**：``_worker_loop`` 里 ``task = json.loads(line)`` 没有 try，
    父侧发来一行非法 JSON 就让 worker 进程抛异常退出——常驻 worker 被
    毒化，后续任务全灭。父侧读 stdout 时对脏行是容忍的（跳过 ValueError），
    两侧不对称。

    修复：解析失败回一条结构化错误行并继续服务下一条任务。
    """

    def test_invalid_json_does_not_kill_worker(self, monkeypatch):
        """非法 JSON → 错误行 + worker 继续服务下一条任务。"""
        frames, rc = _run_worker(
            monkeypatch,
            [
                "{not json\n",
                json.dumps(_task("probe_context", {"payload": "after"})) + "\n",
            ],
        )
        assert rc == 0, "非法 JSON 不得让 worker 进程退出"
        results = _results(frames)
        assert results[0]["status"] == "error"
        assert "invalid task JSON" in results[0]["error"]
        assert results[-1]["status"] == "ok"
        assert results[-1]["echo"] == "after"

    def test_non_object_task_line_is_rejected(self, monkeypatch):
        """非对象 JSON（[1,2]）→ 错误行（修复前 task.get 抛 AttributeError）。"""
        frames, rc = _run_worker(
            monkeypatch,
            [
                "[1, 2]\n",
                json.dumps(_task("probe_context", {"payload": "after"})) + "\n",
            ],
        )
        assert rc == 0
        results = _results(frames)
        assert results[0]["status"] == "error"
        assert "not a JSON object" in results[0]["error"]
        assert results[-1]["status"] == "ok"
        assert results[-1]["echo"] == "after"

    def test_invalid_permission_response_does_not_kill_worker(self, monkeypatch):
        """父侧审批响应行也是 JSON —— 非法时同样不能带崩 worker。"""
        frames, rc = _run_worker(
            monkeypatch,
            [
                json.dumps(
                    _task("probe_permission", {"id": "p-1", "tool": "write"})
                ) + "\n",
                "}{oops\n",
                json.dumps(_task("probe_context", {"payload": "after"})) + "\n",
            ],
        )
        assert rc == 0
        results = _results(frames)
        errors = [r for r in results if r.get("status") == "error"]
        assert errors, "非法审批响应必须回结构化错误行"
        assert "invalid task JSON" in errors[0]["error"]
        assert results[-1]["status"] == "ok"
        assert results[-1]["echo"] == "after"


# ── 3. ctx 解码（白名单边界）────────────────────────────────────────


class TestCtxDecoding:
    def test_unknown_wire_key_is_rejected(self, monkeypatch):
        """白名单外键（回调暗道）→ 结构化错误行，worker 不毒化。"""
        frames, _ = _feed(
            monkeypatch,
            _task("probe_context", {"payload": "x"},
                  ctx={"ctx_v": 1, "permission_gateway": "leak"}),
            _task("probe_context", {"payload": "after"}),
        )
        results = _results(frames)
        assert results[0]["status"] == "error"
        assert "wire ctx" in results[0]["error"]
        assert results[-1]["status"] == "ok"

    def test_incompatible_ctx_version_is_rejected(self, monkeypatch):
        frames, _ = _feed(
            monkeypatch,
            _task("probe_context", {"payload": "x"}, ctx={"ctx_v": 999}),
        )
        results = _results(frames)
        assert results[0]["status"] == "error"
        assert "ctx_v" in results[0]["error"]

    def test_probe_ctx_echo_reports_wire_keys(self, monkeypatch):
        frames, _ = _feed(
            monkeypatch,
            _task(
                "probe_ctx_echo", {},
                ctx={"ctx_v": 1, "workspace": _WS, "session_id": "s-1"},
            ),
        )
        result = _results(frames)[-1]
        assert result["status"] == "ok"
        assert result["ctx_v"] == 1
        assert set(result["wire_keys"]) == {"ctx_v", "workspace", "session_id"}


# ── 4. 工具执行路径 ─────────────────────────────────────────────────


class TestToolExecution:
    @staticmethod
    def _require_write_tool() -> None:
        """write 工具可能未注册（按能力装配）——与既有隔离用例同一守卫。"""
        from agentnodes.kernel.agent.builtin_tools import build_default_registry

        names = {t.name for t in build_default_registry().all_tools()}
        if "write" not in names:
            pytest.skip("write 工具未注册")

    def test_unknown_tool_returns_structured_error(self, monkeypatch):
        frames, _ = _feed(
            monkeypatch, _task("no_such_tool", {"a": 1}),
        )
        result = _results(frames)[-1]
        assert result["status"] == "error"
        assert "unknown tool" in result["error"]

    def test_real_tool_executes_in_worker(self, monkeypatch, tmp_path):
        """真实工具（write）在 worker 内执行：写根保护生效。"""
        self._require_write_tool()
        frames, _ = _feed(
            monkeypatch,
            _task(
                "write", {"path": "rel.txt", "content": "iso"},
                ctx={"ctx_v": 1, "workspace": str(tmp_path)},
            ),
        )
        result = _results(frames)[-1]
        assert result["status"] == "ok", result
        assert (tmp_path / "rel.txt").read_text(encoding="utf-8") == "iso"

    def test_absolute_path_is_denied_by_tool_guard(self, monkeypatch, tmp_path):
        """绝对路径 → 工具的写根保护拒绝（证明 ctx 真的跨界了）。"""
        self._require_write_tool()
        frames, _ = _feed(
            monkeypatch,
            _task(
                "write", {"path": str(tmp_path / "abs.txt"), "content": "x"},
                ctx={"ctx_v": 1, "workspace": str(tmp_path)},
            ),
        )
        result = _results(frames)[-1]
        assert result["status"] == "ok"  # worker 执行成功
        assert "absolute paths are not allowed" in str(result.get("output"))
        assert not (tmp_path / "abs.txt").exists()

    def test_tool_exception_is_reported_as_error(self, monkeypatch):
        """工具本体抛异常 → worker 回结构化错误行（**不崩 worker**）。"""
        import agentnodes.kernel.agent.builtin_tools as bt

        class _Boom:
            name = "boom"

            def invoke(self, kwargs):  # noqa: ANN001, ANN202
                raise RuntimeError("tool exploded")

        class _Reg:
            def get(self, name):  # noqa: ANN001, ANN202
                return _Boom() if name == "boom" else None

        # 替身要跟真实签名一致：worker 用 include_mcp=False 建表（不在隔离
        # 子进程里再拉起外部 MCP server），所以替身接受任意关键字参数。
        monkeypatch.setattr(bt, "build_default_registry", lambda *a, **k: _Reg())
        frames, _ = _feed(monkeypatch, _task("boom", {}))
        result = _results(frames)[-1]
        assert result["status"] == "error"
        assert "tool exploded" in result["error"]

    def test_probe_slow_write_runs_real_tool_after_delay(self, monkeypatch, tmp_path):
        """probe_slow_write：先 sleep 再走**真实工具路径**（不是纯 sleep 冒充）。"""
        self._require_write_tool()
        frames, _ = _feed(
            monkeypatch,
            _task(
                "probe_slow_write",
                {"seconds": 0.01, "path": "slow.txt", "content": "slow"},
                ctx={"ctx_v": 1, "workspace": str(tmp_path)},
            ),
        )
        result = _results(frames)[-1]
        assert result["status"] == "ok", result
        assert (tmp_path / "slow.txt").read_text(encoding="utf-8") == "slow"


# ── 5. 审批往返 ─────────────────────────────────────────────────────


class TestPermissionRoundtrip:
    @pytest.mark.parametrize("action,expected", [
        ("allow", True), ("deny", False),
    ])
    def test_permission_response_roundtrip(
        self, monkeypatch, action: str, expected: bool,
    ):
        frames, rc = _run_worker(
            monkeypatch,
            [
                json.dumps(_task("probe_permission", {"id": "p-1", "tool": "risky"})) + "\n",
                json.dumps({
                    "v": worker_mod.TASK_V, "call_id": "c-1",
                    "op": "permission_response", "id": "p-1", "action": action,
                }) + "\n",
            ],
        )
        assert rc == 0
        reqs = [f for f in frames if f.get("ev") == "permission_request"]
        assert reqs, "worker 必须发审批请求"
        assert reqs[0]["id"] == "p-1"
        assert reqs[0]["tool"] == "risky"
        result = _results(frames)[-1]
        assert result["status"] == ("ok" if expected else "denied")
        assert result["approved"] is expected

    def test_permission_without_response_exits(self, monkeypatch):
        """审批请求后父进程关闭（无响应行）→ worker 退出，不挂死。"""
        frames, rc = _run_worker(
            monkeypatch,
            [json.dumps(_task("probe_permission", {"id": "p-1"})) + "\n"],
        )
        assert rc == 0
        assert [f for f in frames if f.get("ev") == "permission_request"]


# ── 6. 探针与入口 ───────────────────────────────────────────────────


class TestProbesAndEntry:
    def test_probe_sleep_returns_after_sleep(self, monkeypatch):
        frames, _ = _feed(monkeypatch, _task("probe_sleep", {"seconds": 0.01}))
        result = _results(frames)[-1]
        assert result["status"] == "ok"
        assert result["slept"] == 0.01

    def test_main_without_worker_flag_reports_usage(self, monkeypatch, capsys):
        monkeypatch.setattr(sys, "argv", ["_isolation_worker"])
        rc = worker_mod.main()
        assert rc == 2
        assert "usage:" in capsys.readouterr().err

    def test_stdout_guard_is_idempotent(self, monkeypatch):
        """stdout guard 二次调用不得改写已保存的协议通道。"""
        out_a = io.StringIO()
        out_b = io.StringIO()
        monkeypatch.setattr(worker_mod, "_PROTOCOL_OUT", None)
        monkeypatch.setattr(sys, "stdout", out_a)
        worker_mod._install_stdout_guard()
        first_channel = worker_mod._PROTOCOL_OUT
        monkeypatch.setattr(sys, "stdout", out_b)
        worker_mod._install_stdout_guard()
        assert worker_mod._PROTOCOL_OUT is first_channel, "协议通道不得被二次改写"

    def test_ctx_decode_unexpected_error_is_reported(self, monkeypatch):
        """解码器抛非预期异常 → 结构化错误行（worker 不崩）。"""
        import agentnodes.kernel.agent.tools._isolation_context as ctx_mod

        def _boom(obj):  # noqa: ANN001, ANN202
            raise TypeError("ctx decode exploded")

        monkeypatch.setattr(ctx_mod, "from_wire", _boom)
        frames, _ = _feed(monkeypatch, _task("probe_context", {"payload": "x"}))
        result = _results(frames)[-1]
        assert result["status"] == "error"
        assert "ctx decode failed" in result["error"]
        assert "TypeError" in result["error"]

    def test_main_with_worker_flag_runs_loop(self, monkeypatch):
        monkeypatch.setattr(sys, "argv", ["_isolation_worker", "--worker"])
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        monkeypatch.setattr(worker_mod, "_PROTOCOL_OUT", None)
        monkeypatch.setattr(
            "agentnodes.foundation.observability.logging_setup.configure_logging",
            lambda *a, **k: None,
        )
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out)
        assert worker_mod.main() == 0


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
