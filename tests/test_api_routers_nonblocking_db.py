"""api routers 的 async 端点不得直调同步 sqlite（2026-12-09）。

**这个缺陷是什么**：FastAPI 的 ``async def`` 端点跑在事件循环上（只有同步
``def`` 端点才被丢进线程池）。``sqlite3.connect`` / ``conn.execute`` 是阻塞调用，
直调会把整个事件循环卡住，同进程内其它并发请求一起延迟。

**仓内已有正解**：``interfaces/api/routers/search.py`` 把同步 urlopen 包进
``asyncio.to_thread``；``apps/goal/workflow.py`` 有 4 处同款。本文件守的就是这条惯例。

**为什么用注入法（R-019）**：门禁的价值 = 注入违规后会不会红，不是「当前 0 违规」。
``test_detector_flags_direct_call_when_injected`` 用合成的 async 函数证明扫描器有效。

**关键约束**：``_get_db()`` 是 per-thread 连接（``_db_thread_local``），sqlite3
又有线程亲和性，所以连接必须在工作线程内取。测试因此断言「取连接与执行都在工作线程」，
而不是「事件循环线程的 conn 被传进线程」。
"""
from __future__ import annotations

import ast
import asyncio
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentnodes.interfaces.api.routers import admin_users as au
from agentnodes.interfaces.api.routers import web_session as ws
from agentnodes.interfaces.api.routers import workflow as wf

ROOT = Path(__file__).resolve().parents[1]
ROUTERS = ROOT / "src" / "agentnodes" / "interfaces" / "api" / "routers"

#: 会阻塞事件循环的 sqlite 方法。只认**方法名** —— 接收者变量名不固定
#: （conn / cur / db / self._conn 都可能），旧的 conn.execute 字面匹配会漏。
SQLITE_METHODS = frozenset({"execute", "executemany", "executescript"})


class _Cursor:
    """最小游标：够 fetchall / fetchone 用。"""

    def __init__(self, rows=None, row=None):
        self._rows = rows or []
        self._row = row

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._row


class _Recorder:
    """假连接：记录每次 execute 落在哪个线程，可选 sleep 模拟阻塞。"""

    def __init__(self, delay=0.0, row=None):
        self.threads = []
        self.delay = delay
        self._row = row

    def execute(self, *args, **kwargs):
        self.threads.append(threading.get_ident())
        if self.delay:
            time.sleep(self.delay)
        return _Cursor(row=self._row)

    def commit(self):
        pass

    def close(self):
        pass


def _req(user_id="u1"):
    return SimpleNamespace(state=SimpleNamespace(user_id=user_id))


def _dotted(node):
    """a.b.c 形式的调用名；取不到返回 None。"""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _sqlite_aliases(tree):
    """本文件里 sqlite3 的本地别名。

    import sqlite3 as s  ->  mods 里有 s
    from sqlite3 import connect as c  ->  funcs 里有 c
    只认字面 sqlite3 会漏掉这两种写法。
    """
    mods, funcs = set(), set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name == "sqlite3":
                    mods.add(a.asname or "sqlite3")
        elif isinstance(n, ast.ImportFrom) and (n.module or "") == "sqlite3":
            for a in n.names:
                funcs.add(a.asname or a.name)
    return mods, funcs


def _blocking_sqlite_call(call, mods, funcs):
    """这次调用是否是一次会阻塞的 sqlite 调用（返回调用名或 None）。"""
    name = _dotted(call.func)
    if not name:
        return None
    head, tail = name.split(".")[0], name.split(".")[-1]
    if head in mods and tail in ("connect", "Connection"):
        return name
    if name in funcs:
        return name
    if "." in name and tail in SQLITE_METHODS:
        return name
    return None


def _offloaded(fn):
    """本 async 函数里交给 to_thread / run_in_executor 的目标名。

    它们的函数体跑在**工作线程**上，其中的 sqlite 调用不算违规。
    """
    out = set()
    for sub in ast.walk(fn):
        if isinstance(sub, ast.Call):
            nm = _dotted(sub.func) or ""
            if nm.endswith("to_thread") or nm.endswith("run_in_executor"):
                for a in sub.args:
                    if isinstance(a, ast.Name):
                        out.add(a.id)
                    elif isinstance(a, ast.Attribute):
                        out.add(a.attr)
    return out


def _walk_loop_scope(node, mods, funcs, offloaded, out):
    """遍历**在事件循环上执行**的作用域。

    遇到嵌套函数：已交给 to_thread 的整块跳过（跑在工作线程）；
    否则下钻——它仍会在循环线程上被调用执行。
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if child.name in offloaded:
                continue
            _walk_loop_scope(child, mods, funcs, offloaded, out)
            continue
        if isinstance(child, ast.Lambda):
            continue
        if isinstance(child, ast.Call):
            hit = _blocking_sqlite_call(child, mods, funcs)
            if hit:
                out.append((child.lineno, hit))
        _walk_loop_scope(child, mods, funcs, offloaded, out)


def _scan(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods, funcs = _sqlite_aliases(tree)
    hits = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        found = []
        _walk_loop_scope(fn, mods, funcs, _offloaded(fn), found)
        for lineno, name in found:
            hits.append((path.name, fn.name, lineno, name))
    return hits


def test_no_direct_sync_sqlite_in_async_endpoints():
    """验收口径：routers/ **整个目录**的 async 端点里直调同步 sqlite 站点数 = 0。

    2026-12-09 起口径从「三个文件」扩到整个目录 —— 新增 router 自动被同一道
    门禁覆盖，不必等有人记得把它加进名单。
    """
    files = sorted(ROUTERS.glob("*.py"))
    assert files, "routers/ 下没有 .py，空集合不得通过（R-009）"
    hits = []
    for path in files:
        hits.extend(_scan(path))
    assert hits == [], (
        "async 端点里仍有直调同步 sqlite（会阻塞事件循环）：" + str(hits)
        + " -> 用 await asyncio.to_thread(...) 包起来"
    )


def test_detector_flags_direct_call_when_injected(tmp_path):
    """注入检验（R-019）：合成一个违规文件，扫描器必须报出来。

    没有这条，上面的零命中可能只是扫描器失效（R-009：禁止空集合通过）。
    注入源用裸标识符当参数——ast.parse 只要求语法合法，不需要真实字面量。
    """
    bad = tmp_path / "bad_router.py"
    bad.write_text(
        "import sqlite3" + chr(10)
        + "async def handler():" + chr(10)
        + "    conn = sqlite3.connect(db_arg)" + chr(10)
        + "    return conn.execute(sql_arg)" + chr(10),
        encoding="utf-8",
    )
    hits = _scan(bad)
    assert len(hits) == 2, hits
    assert {h[3] for h in hits} == {"sqlite3.connect", "conn.execute"}


def test_detector_ignores_calls_inside_to_thread_helper(tmp_path):
    """正向前提：同步 DB 调用若在 to_thread 的 helper 里，不算违规。

    否则修复后的代码会被误判成仍然违规（门禁永远红，没人敢看）。
    """
    good = tmp_path / "good_router.py"
    good.write_text(
        "import asyncio" + chr(10)
        + "import sqlite3" + chr(10)
        + "def _work():" + chr(10)
        + "    return sqlite3.connect(db_arg).execute(sql_arg)" + chr(10)
        + "async def handler():" + chr(10)
        + "    return await asyncio.to_thread(_work)" + chr(10),
        encoding="utf-8",
    )
    assert _scan(good) == []


def test_list_sessions_runs_db_off_event_loop_thread(monkeypatch):
    """list_sessions 取连接与查询都在工作线程（不是事件循环线程）。"""
    fake = _Recorder()
    monkeypatch.setattr(ws, "_get_db", lambda: fake)
    main = threading.get_ident()

    asyncio.run(ws.list_sessions(_req(), limit=10))

    assert fake.threads, "没有记录到任何 DB 调用"
    assert all(t != main for t in fake.threads), (
        "DB 调用仍发生在事件循环线程：" + str(fake.threads)
    )


def test_list_sessions_does_not_block_event_loop(monkeypatch):
    """并发证据：查询阻塞 0.15s 期间，事件循环仍能推进别的协程。

    若端点直调阻塞 DB，ticker 在整段 sleep 内几乎拿不到执行机会。
    """
    fake = _Recorder(delay=0.15)
    monkeypatch.setattr(ws, "_get_db", lambda: fake)
    ticks = {"n": 0}

    async def scenario():
        async def ticker():
            while True:
                ticks["n"] += 1
                await asyncio.sleep(0.01)

        task = asyncio.create_task(ticker())
        try:
            await ws.list_sessions(_req(), limit=10)
        finally:
            task.cancel()

    asyncio.run(scenario())

    assert ticks["n"] >= 5, (
        "事件循环在 DB 调用期间被阻塞（ticker 推进次数不足）：" + str(ticks)
    )


def test_create_session_uses_one_worker_thread_for_check_and_insert(monkeypatch):
    """create_session 的先查后插在同一工作线程完成（upsert 原子性）。"""
    fake = _Recorder(row=None)
    monkeypatch.setattr(ws, "_get_db", lambda: fake)
    main = threading.get_ident()

    body = ws.WebSessionCreate(title="t")
    result = asyncio.run(ws.create_session(body, _req()))

    assert result["title"] == "t"
    assert result["user_id"] == "u1"
    assert result["message_count"] == 0
    assert len(fake.threads) == 2, fake.threads
    assert len(set(fake.threads)) == 1, fake.threads
    assert fake.threads[0] != main


def test_user_data_connects_off_event_loop_thread(monkeypatch):
    """user_data 的两次 connect 与三次聚合查询都不在事件循环线程。"""
    seen = []

    def fake_connect(*args, **kwargs):
        seen.append(threading.get_ident())
        return _Recorder(row=(0,))

    monkeypatch.setattr(au, "_target_user", lambda user_id, acting: {"id": user_id})
    monkeypatch.setattr(sqlite3, "connect", fake_connect)
    main = threading.get_ident()

    data = asyncio.run(au.user_data("u1", admin="__token__"))

    assert data["user_id"] == "u1"
    assert data.get("sessions") is not None
    assert seen, "没有记录到 sqlite3.connect"
    assert all(t != main for t in seen), "connect 仍在事件循环线程：" + str(seen)


def test_user_data_keeps_degrade_to_none_on_error(monkeypatch):
    """行为不变：DB 出错时仍降级成 None，不向外抛。"""

    def boom(*args, **kwargs):
        raise sqlite3.OperationalError("no such table")

    monkeypatch.setattr(au, "_target_user", lambda user_id, acting: {"id": user_id})
    monkeypatch.setattr(sqlite3, "connect", boom)

    data = asyncio.run(au.user_data("u1", admin="__token__"))

    assert data["sessions"] is None
    assert data["tickets"] is None
    assert data["assignments"] is None


def test_draft_put_runs_db_off_event_loop_thread(monkeypatch):
    """draft_put 的 upsert 与 commit 都在工作线程。"""
    fake = _Recorder()
    monkeypatch.setattr(wf, "_draft_db", lambda: fake)
    main = threading.get_ident()

    body = wf.DraftRequest(dag_id="d1", nodes=[], edges=[])
    result = asyncio.run(wf.draft_put(body, _req()))

    assert result == {"status": "ok"}
    assert fake.threads
    assert all(t != main for t in fake.threads)


def test_draft_delete_keeps_404_for_foreign_owner(monkeypatch):
    """行为不变：别人的 draft 仍抛 404（校验与删除同线程，不留窗口）。"""
    fake = _Recorder(row=("someone-else",))
    monkeypatch.setattr(wf, "_draft_db", lambda: fake)

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        asyncio.run(wf.draft_delete("d1", _req("u1")))

    assert exc.value.status_code == 404
