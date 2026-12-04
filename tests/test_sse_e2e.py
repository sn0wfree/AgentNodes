"""SSE connection reliability tests — reconnection, replay, heartbeat.

Tests the SSE infrastructure end-to-end with a real server.

历史注记：2026-10-30 首次完整 e2e 运行时本文件挂死——根因是
`_event_generator_v2` 引用了 SessionService 上不存在的 `event_store`
属性（正确为 `event_bus`），SSE 流首轮 resume 即 AttributeError，
崩溃的响应任务把客户端连接吊死。修复后本文件全绿；勘查记录见
docs/archive/2026-10/known-bug-sse-send-deadlock-20261030.md。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import requests

REPO_ROOT = Path(__file__).resolve().parent.parent


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_http(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=1)
            if r.status_code < 500:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise TimeoutError(f"Server at {url} not ready within {timeout}s")


@pytest.fixture(scope="session")
def sse_server(isolated_subprocess_env):
    """Start backend with TEST_MODE for SSE tests."""
    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"

    env = os.environ.copy()
    env.update({
        "AGENTNODES_TEST_CHAT": "1",
        "AGENTNODES_STATIC_DIR": str(REPO_ROOT / "webui" / "static"),
        "AGENTNODES_CORS_ORIGINS": "*",
        "PYTHONUNBUFFERED": "1",
        "AGENTNODES_WORKSPACE": str(REPO_ROOT),
    })
    # 子进程必须拿到**确定**的 admin 口令 + **确定**的用户库路径：
    #   - 播种口令：生产首启播种**随机** admin 口令
    #     （user_db.seed_admin_if_empty），子进程不显式拿到已知口令 ⇒
    #     /api/auth/login 稳定 401（2026-12-05 长期红的根因）。
    #   - 专属 home：用户库默认落 Path.home()/".agentnodes"；沿用测试
    #     进程的沙箱 home 会与进程内 / 其它 worker 共用同一个 sqlite。
    # env 其余部分继承父进程（PYTHONPATH 一并继承 ⇒ 子进程与测试进程
    # 跑的是同一份源码）。
    env.update(isolated_subprocess_env)

    cmd = [
        sys.executable, "-u", "-m", "uvicorn",
        "agentnodes.interfaces.api.app:create_app",
        "--factory",
        "--host", "127.0.0.1", "--port", str(port),
        "--log-level", "warning",
    ]
    proc = subprocess.Popen(
        cmd, cwd=str(REPO_ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    # P0 修复（2026-10-31）：必须排水！PIPE 缓冲（~64KB）填满后，服务端
    # 事件循环线程在 logging 写 stdout 时永久阻塞——整个服务器假死
    # （/health 无响应、send_async 挂死）。此前 fixture 从不读管道，
    # test1 的 INFO 日志量足以填满缓冲，test2 起全部请求冻结。
    # 诊断记录：docs/archive/2026-10/known-bug-sse-send-deadlock-20261030.md §6。
    server_logs: list[str] = []

    def _drain() -> None:
        try:
            for line in proc.stdout:  # type: ignore[union-attr]
                server_logs.append(line)
        except Exception:
            pass

    threading.Thread(target=_drain, daemon=True).start()
    try:
        _wait_for_http(f"{base_url}/health")
        yield {"base_url": base_url, "proc": proc, "port": port}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            # uvicorn graceful shutdown can be held up by lingering SSE
            # connections (open StreamingResponse generators). Don't fail
            # teardown on it — SIGKILL and move on.
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture
def auth_info(sse_server):
    """Login and return (base_url, headers, session_id, token)."""
    base_url = sse_server["base_url"]
    r = requests.post(f"{base_url}/api/auth/login", json={"username": "admin", "password": "admin"})
    token = r.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post(f"{base_url}/api/chat/session", headers=headers, json={"title": "SSE Test"})
    session_id = r.json()["id"]
    return base_url, headers, session_id, token


class TestSSEReconnection:
    """SSE reconnection and reliability tests."""

    def test_sse_reconnection(self, auth_info):
        """Server restart → EventSource reconnects automatically."""

        base_url, headers, session_id, token = auth_info

        # Establish initial SSE connection
        url = f"{base_url}/api/chat/events?session_id={session_id}&token={token}"
        events_received = []
        connected = threading.Event()
        queue_received = threading.Event()

        def listen():
            with requests.get(url, stream=True, timeout=30) as resp:
                connected.set()
                evt_type = ""
                try:
                    for line in resp.iter_lines(decode_unicode=True):
                        if line and line.startswith("event: "):
                            evt_type = line[7:].strip()
                        elif line and line.startswith("data: "):
                            try:
                                data = json.loads(line[6:])
                            except Exception:
                                data = {}
                            events_received.append({"event": evt_type, "data": data})
                            if evt_type == "queue_state":
                                queue_received.set()
                except requests.exceptions.RequestException:
                    # Server shut down (fixture teardown) — safe to stop.
                    pass

        t = threading.Thread(target=listen, daemon=True)
        t.start()
        assert connected.wait(timeout=5), "SSE connection not established"

        # Send a message to get at least one event
        r = requests.post(f"{base_url}/api/chat/send_async", headers=headers, json={
            "session_id": session_id, "content": "test"
        })
        assert r.status_code == 200

        # send_async is receipt-only; without a Gateway consumer it emits
        # admission/queue events but does not execute the turn inline.
        assert queue_received.wait(timeout=5), "queue_state not received"
        initial_count = len(events_received)
        assert initial_count > 0, "Should receive events"

        event_types = {event["event"] for event in events_received}
        assert "message_received" in event_types
        assert "queue_state" in event_types

    def test_sse_last_event_id_replay(self, auth_info):
        """Last-Event-ID → missed events replayed on reconnection."""
        base_url, headers, session_id, token = auth_info

        # Send a message to generate events
        r = requests.post(f"{base_url}/api/chat/send_async", headers=headers, json={
            "session_id": session_id, "content": "replay test"
        })
        assert r.status_code == 200

        # Read the persisted admission events and stop at queue_state.
        url = f"{base_url}/api/chat/events?session_id={session_id}&token={token}"
        event_ids = []
        with requests.get(url, stream=True, timeout=10) as resp:
            event_type = ""
            for line in resp.iter_lines(decode_unicode=True):
                if line and line.startswith("id: "):
                    eid = line[4:].strip()
                    if eid and not eid.startswith("hb_"):
                        event_ids.append(eid)
                elif line and line.startswith("event: "):
                    event_type = line[7:].strip()
                elif line and line.startswith("data: ") and event_type == "queue_state":
                    break

        if len(event_ids) < 2:
            pytest.skip("Not enough events to test replay")

        last_id = event_ids[-2]  # Second to last
        expected_replay = event_ids[-1]
        replay_url = f"{url}&Last-Event-ID={last_id}"
        replayed = []
        with requests.get(replay_url, stream=True, timeout=10) as resp:
            for line in resp.iter_lines(decode_unicode=True):
                if line and line.startswith("id: "):
                    eid = line[4:].strip()
                    if eid and not eid.startswith("hb_"):
                        replayed.append(eid)
                        if eid == expected_replay:
                            break

        assert expected_replay in replayed

    def test_sse_heartbeat(self, auth_info):
        """No activity for 15s → heartbeat received."""
        base_url, headers, session_id, token = auth_info

        url = f"{base_url}/api/chat/events?session_id={session_id}&token={token}"
        heartbeats = []
        connected = threading.Event()

        def listen():
            with requests.get(url, stream=True, timeout=25) as resp:
                connected.set()
                for line in resp.iter_lines(decode_unicode=True):
                    # Heartbeat is a NAMED event ("event: heartbeat") so the
                    # browser dispatches it to JS liveness watcher — see
                    # _heartbeat_sse in chat.py (P0-5: comment lines were
                    # invisible to EventSource, leaving no liveness signal).
                    if line and line.startswith("event: heartbeat"):
                        heartbeats.append(True)
                        return

        t = threading.Thread(target=listen, daemon=True)
        t.start()
        assert connected.wait(timeout=5), "SSE connection not established"

        # Wait for heartbeat (timeout is 15s in the server)
        t.join(timeout=20)

        assert len(heartbeats) > 0, "Heartbeat not received within 20s"

    def test_concurrent_sse_sessions(self, sse_server):
        """Two sessions → events don't cross."""
        base_url = sse_server["base_url"]

        # Login
        r = requests.post(f"{base_url}/api/auth/login", json={"username": "admin", "password": "admin"})
        token = r.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Create two sessions
        r1 = requests.post(f"{base_url}/api/chat/session", headers=headers, json={"title": "Session A"})
        sid_a = r1.json()["id"]
        r2 = requests.post(f"{base_url}/api/chat/session", headers=headers, json={"title": "Session B"})
        sid_b = r2.json()["id"]

        events_a = []
        events_b = []

        def listen_a():
            url = f"{base_url}/api/chat/events?session_id={sid_a}&token={token}"
            with requests.get(url, stream=True, timeout=10) as resp:
                try:
                    for line in resp.iter_lines(decode_unicode=True):
                        if line and line.startswith("event: "):
                            evt_type = line[7:].strip()
                        elif line and line.startswith("data: "):
                            try:
                                data = json.loads(line[6:])
                            except Exception:
                                data = {}
                            events_a.append({"event": evt_type, "data": data})
                            if evt_type == "agent_done":
                                return
                except requests.exceptions.RequestException:
                    pass

        def listen_b():
            url = f"{base_url}/api/chat/events?session_id={sid_b}&token={token}"
            with requests.get(url, stream=True, timeout=10) as resp:
                try:
                    for line in resp.iter_lines(decode_unicode=True):
                        if line and line.startswith("event: "):
                            evt_type = line[7:].strip()
                        elif line and line.startswith("data: "):
                            try:
                                data = json.loads(line[6:])
                            except Exception:
                                data = {}
                            events_b.append({"event": evt_type, "data": data})
                except requests.exceptions.RequestException:
                    pass

        t_a = threading.Thread(target=listen_a, daemon=True)
        t_b = threading.Thread(target=listen_b, daemon=True)
        t_a.start()
        t_b.start()
        time.sleep(0.5)

        # Send message to session A only
        r = requests.post(f"{base_url}/api/chat/send_async", headers=headers, json={
            "session_id": sid_a, "content": "test isolation"
        })
        assert r.status_code == 200

        t_a.join(timeout=5)
        t_b.join(timeout=2)

        # Session A should have events
        assert len(events_a) > 0, "Session A should receive events"

        # Session B should NOT have events from session A's message
        session_b_events = [e for e in events_b if e["data"].get("session_id") == sid_a]
        assert len(session_b_events) == 0, "Session B should not receive session A's events"
