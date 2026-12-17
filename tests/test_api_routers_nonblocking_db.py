"""api routers 的 async 端点不得直调同步 sqlite（2026-12-09）。

**这个缺陷是什么**：FastAPI 的 ``async def`` 端点跑在事件循环上（只有同步
``def`` 端点才被丢进线程池）。``sqlite3.connect`` / ``conn.execute`` 是阻塞调用，
直调会把整个事件循环卡住，同进程内其它并发请求一起延迟。

**仓内已有正解**：``interfaces/api/routers/search.py`` 把同步 urlopen 包进
``asyncio.to_thread``；``apps/goal/workflow.py`` 有 4 处同款。本文件守的就是这条惯例。

**两类形态**：① async 循环作用域里直调 ``sqlite3.connect`` / ``*.execute``；
② async 循环作用域里**按名直调已知阻塞 helper**（``BLOCKING_HELPERS``，见下）。
形态 ② 是 2026-12-09 第二批的缺口：上一批只修了 18 处直调 sqlite，
``enforce_session_owned``（web_session 5 端点）与 ``_target_user``（admin_users
5 端点）这条**间接路径**仍在事件循环上跑阻塞 SELECT。

**全仓只用一种修法**：helper 保持**同步 def**（签名 / 返回类型 / 401-403-404 语义
不变），调用点写 ``await asyncio.to_thread(helper, ...)``。不另加 ``async` 版
helper——两种形态并存，门禁就无法用单一形态判定。把 helper 作为**实参**传给
``to_thread`` 时它是 ``ast.Name`` 而不是 ``ast.Call``，扫描器自然不会误报。

**为什么用注入法（R-019）**：门禁的价值 = 注入违规后会不会红，不是「当前 0 违规」。
两个 ``test_detector_flags_*`` 用合成的 async 函数证明两类形态都能报出来，
``test_detector_ignores_*`` 证明修复后的形态不会被误判。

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

#: 形态 2：**已知阻塞 helper**（普通 def，体内取 per-thread 连接做同步 sqlite）。
#: 名单随实现形态走：全仓只保留同步版，调用点写
#: ``await asyncio.to_thread(helper, ...)``（不要另加 async 版 helper，否则门禁
#: 无法用单一形态判定）。
BLOCKING_HELPERS = frozenset({
    "enforce_session_owned",
    "_fetch_session_owned",
    "_get_db",
    "_target_user",
    "delete_session_lifecycle",
})

#: 已迁移完的 router：上面两个形态都必须为 0。
MIGRATED = ("admin_users.py", "web_session.py")

#: 范围外 router 的已登记残留（棘轮：只许减少，不许为通过而调大）。
KNOWN_UNMIGRATED_HELPERS = {
    # send_async / cancel_attempt / queue_resume / fork_session / send_sync /
    # chat_events×2 / list_active_attempts / chat_available_actions /
    # chat_export / get_session_trace
    "chat.py": 11,
    # permission_history / respond_permission
    "permission.py": 2,
    # _require_run_access / workflow_start / start_definition
    "workflow.py": 3,
}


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


def _session_row(**over):
    """``_row_to_session`` 需要的行形状（dict 同时支持 [] 与 .keys()）。"""
    row = {
        "id": "s1",
        "user_id": "u1",
        "title": "t",
        "created_at": 1.0,
        "updated_at": 2.0,
        "starred": 0,
        "tags_json": "[]",
        "message_count": 0,
        "archived": 0,
    }
    row.update(over)
    return row


def _thread_recorder(sink, result=None):
    """替身 helper：把调用落在哪个线程记进 ``sink``。"""

    def _record(*args, **kwargs):
        sink.append(threading.get_ident())
        return result

    return _record


class _FakeUserDB:
    """假 UserDB：只实现被测端点用到的方法，并记录线程与调用参数。"""

    def __init__(self, user=None):
        self.user = user or {
            "id": "u2",
            "username": "bob",
            "display_name": "Bob",
            "role": "user",
            "is_active": 1,
        }
        self.threads = []
        self.calls = []

    def update_user(self, *args, **kwargs):
        self.threads.append(threading.get_ident())
        self.calls.append((args, kwargs))
        return self.user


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


def _blocking_helper_call(call):
    """这次调用是否按名直调**已知阻塞 helper**（形态 2；返回名字或 None）。

    这些 helper 体内就是阻塞 sqlite（``_get_db()`` 取 per-thread 连接 + SELECT），
    但调用名不是 ``conn.execute``，形态 1 的扫描抓不到——上一批（e81ef834）只
    修了 18 处直调 sqlite，``enforce_session_owned`` / ``_target_user`` 这条间接
    路径整批漏掉。

    修复形态 ``await asyncio.to_thread(helper, ...)`` 里 helper 是实参
    （ast.Name）而不是被调用的函数，故不报——这就是「全仓只用一种修法」的
    可判定基础。名单随实现变：改成 async 版 helper 就要同步改 BLOCKING_HELPERS。
    """
    if isinstance(call.func, ast.Name) and call.func.id in BLOCKING_HELPERS:
        return call.func.id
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


def _walk_loop_scope(node, classify, offloaded, out):
    """遍历**在事件循环上执行**的作用域。

    ``classify(call)`` 给出该调用的违规名（None = 合规），形态由调用方选：
    形态 1 = ``_blocking_sqlite_call``，形态 2 = ``_blocking_helper_call``。

    遇到嵌套函数：已交给 to_thread 的整块跳过（跑在工作线程）；
    否则下钻——它仍会在循环线程上被调用执行。
    """
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if child.name in offloaded:
                continue
            _walk_loop_scope(child, classify, offloaded, out)
            continue
        if isinstance(child, ast.Lambda):
            continue
        if isinstance(child, ast.Call):
            hit = classify(child)
            if hit:
                out.append((child.lineno, hit))
        _walk_loop_scope(child, classify, offloaded, out)


def _collect(tree, classify, path):
    """按 ``classify`` 收集一个文件里 async 循环作用域上的违规调用。"""
    hits = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue
        found = []
        _walk_loop_scope(fn, classify, _offloaded(fn), found)
        for lineno, name in found:
            hits.append((path.name, fn.name, lineno, name))
    return hits


def _scan(path):
    """形态 1：async 循环作用域里的同步 sqlite 直调。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods, funcs = _sqlite_aliases(tree)
    return _collect(tree, lambda call: _blocking_sqlite_call(call, mods, funcs), path)


def _scan_helpers(path):
    """形态 2：async 循环作用域里按名直调已知阻塞 helper（间接路径）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return _collect(tree, _blocking_helper_call, path)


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


def test_no_direct_blocking_helper_in_migrated_routers():
    """本批迁移的 router：两个形态都必须为 0（含经 helper 的间接路径）。"""
    hits = []
    for name in MIGRATED:
        path = ROUTERS / name
        assert path.is_file(), "目标文件不存在：" + str(path)
        hits.extend(_scan_helpers(path))
    assert hits == [], (
        "async 端点里仍有直调阻塞 helper（体内跑同步 sqlite）：" + str(hits)
        + " -> 写成 await asyncio.to_thread(helper, ...)"
    )


def test_known_unmigrated_helper_calls_do_not_grow():
    """棘轮：范围外 router 的残留只许减少，不许新增。

    ``KNOWN_UNMIGRATED_HELPERS`` 是 2026-12-09 的实测基线。迁移掉一处就把对应
    数字调小；**不许为了让新违规通过而调大**（R-019：门禁不许靠放宽口径变绿）。
    """
    grew = {}
    for path in sorted(ROUTERS.glob("*.py")):
        count = len(_scan_helpers(path))
        budget = KNOWN_UNMIGRATED_HELPERS.get(path.name, 0)
        if count > budget:
            grew[path.name] = (count, budget)
    assert grew == {}, (
        "async 体内直调阻塞 helper 的站点数超过已登记残留（实况, 基线）：" + str(grew)
        + " -> 把该处改成 await asyncio.to_thread(helper, ...)"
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


def test_detector_flags_blocking_helper_call_when_injected(tmp_path):
    """注入检验（R-019）：形态 2（间接路径）也必须报出来。

    只测形态 1 会给出「0 违规」的假安全感——上一批正是这样漏掉 helper 的。
    """
    bad = tmp_path / "bad_helper_router.py"
    bad.write_text(
        "async def handler():" + chr(10)
        + "    enforce_session_owned(req_arg, sid_arg)" + chr(10)
        + "    step = _target_user(uid_arg, acting_arg)" + chr(10),
        encoding="utf-8",
    )
    hits = _scan_helpers(bad)
    assert len(hits) == 2, hits
    assert {h[3] for h in hits} == {"enforce_session_owned", "_target_user"}


def test_detector_ignores_helper_passed_to_to_thread(tmp_path):
    """正向前提：``to_thread(helper, ...)`` 是修复形态，不得误报。

    helper 在这里是 ast.Name（实参）而不是 ast.Call——「全仓只用一种修法」的
    可判定基础。若误报，迁移后的代码会被判红，门禁就没人敢看。
    """
    good = tmp_path / "good_helper_router.py"
    good.write_text(
        "import asyncio" + chr(10)
        + "async def handler():" + chr(10)
        + "    return await asyncio.to_thread(enforce_session_owned, req_arg, sid_arg)" + chr(10),
        encoding="utf-8",
    )
    assert _scan_helpers(good) == []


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


def test_get_session_runs_ownership_check_off_event_loop_thread(monkeypatch):
    """get_session 的归属校验（含 _get_db 首调）在工作线程。"""
    seen = []
    monkeypatch.setattr(
        ws, "enforce_session_owned", _thread_recorder(seen, _session_row())
    )
    main = threading.get_ident()

    result = asyncio.run(ws.get_session("s1", _req()))

    assert result["id"] == "s1"
    assert seen, "归属校验没有被调用"
    assert all(t != main for t in seen), "归属校验仍在事件循环线程：" + str(seen)


def test_get_session_state_runs_ownership_check_off_event_loop_thread(monkeypatch):
    """get_session_state 同理（此前它还多跑一次事件循环线程上的 _get_db()）。"""
    seen = []
    monkeypatch.setattr(ws, "enforce_session_owned", _thread_recorder(seen))
    main = threading.get_ident()

    result = asyncio.run(ws.get_session_state("s1", _req()))

    assert result == {"goal": None, "workflow": None, "agents": []}
    assert seen
    assert all(t != main for t in seen), str(seen)


def test_update_session_runs_ownership_check_off_event_loop_thread(monkeypatch):
    """update_session：归属校验与写库两段都在工作线程。"""
    seen = []
    monkeypatch.setattr(ws, "enforce_session_owned", _thread_recorder(seen))
    fake = _Recorder(row=_session_row(title="new"))
    monkeypatch.setattr(ws, "_get_db", lambda: fake)
    main = threading.get_ident()

    result = asyncio.run(
        ws.update_session("s1", ws.WebSessionUpdate(title="new"), _req())
    )

    assert result["title"] == "new"
    assert seen and all(t != main for t in seen), str(seen)
    assert fake.threads and all(t != main for t in fake.threads), str(fake.threads)


def test_delete_session_runs_lifecycle_off_event_loop_thread(monkeypatch):
    """delete_session：归属校验与归档生命周期（同步 sqlite）都在工作线程。"""
    owned, lifecycle = [], []
    monkeypatch.setattr(ws, "enforce_session_owned", _thread_recorder(owned))
    monkeypatch.setattr(
        ws, "delete_session_lifecycle", _thread_recorder(lifecycle, True)
    )
    main = threading.get_ident()

    result = asyncio.run(ws.delete_session("s1", _req()))

    assert result == {"status": "ok", "deleted_id": "s1"}
    assert owned and lifecycle
    assert all(t != main for t in owned + lifecycle), str(owned + lifecycle)


def test_list_messages_runs_ownership_check_off_event_loop_thread(monkeypatch):
    """list_messages（高频翻页路径）：归属校验离开事件循环，查询仍不在主线程。"""
    seen = []
    monkeypatch.setattr(ws, "enforce_session_owned", _thread_recorder(seen))
    fake = _Recorder(row={"c": 0})
    monkeypatch.setattr(ws, "_get_db", lambda: fake)
    main = threading.get_ident()

    result = asyncio.run(ws.list_messages("s1", _req(), limit=10))

    assert result == {"messages": [], "has_more": False, "total": 0}
    assert seen and all(t != main for t in seen), str(seen)
    assert fake.threads and all(t != main for t in fake.threads), str(fake.threads)


def test_user_data_runs_target_lookup_off_event_loop_thread(monkeypatch):
    """user_data 的 _target_user 也在工作线程（上一批漏掉的间接路径）。"""
    seen = []
    monkeypatch.setattr(au, "_target_user", _thread_recorder(seen, {"id": "u1"}))
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: _Recorder(row=(0,)))
    main = threading.get_ident()

    asyncio.run(au.user_data("u1", admin="__token__"))

    assert seen and all(t != main for t in seen), str(seen)


def test_update_user_runs_lookup_and_write_off_event_loop_thread(monkeypatch):
    """update_user：_target_user 与 update_user 两次 sqlite 都在工作线程。"""
    seen = []
    fake_db = _FakeUserDB()
    monkeypatch.setattr(au, "_target_user", _thread_recorder(seen, {"id": "u2"}))
    monkeypatch.setattr(au, "_get_user_db", lambda: fake_db)
    monkeypatch.setattr(au, "_record_audit", lambda *a, **k: None)
    main = threading.get_ident()

    result = asyncio.run(
        au.update_user(
            "u2", au.AdminUpdateUser(display_name="B2"), _req(), admin="__token__"
        )
    )

    assert result["id"] == "u2"
    assert seen and all(t != main for t in seen), str(seen)
    assert fake_db.threads and all(t != main for t in fake_db.threads), str(fake_db.threads)
    assert fake_db.calls[0][1] == {"role": None, "display_name": "B2", "is_active": None}


def test_update_user_keeps_self_protection_400(monkeypatch):
    """行为不变：自降权/自禁用仍 400，且在写库之前抛出。"""
    fake_db = _FakeUserDB()
    monkeypatch.setattr(au, "_target_user", lambda uid, acting: {"id": uid})
    monkeypatch.setattr(au, "_get_user_db", lambda: fake_db)
    monkeypatch.setattr(au, "_record_audit", lambda *a, **k: None)

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc:
        asyncio.run(
            au.update_user(
                "admin-1",
                au.AdminUpdateUser(role="user"),
                _req("admin-1"),
                admin="admin-1",
            )
        )

    assert exc.value.status_code == 400
    assert fake_db.calls == []


def test_disable_user_keeps_404_for_missing_user(monkeypatch):
    """行为不变：目标用户不存在仍 404，且不写库。"""
    fake_db = _FakeUserDB()
    monkeypatch.setattr(au, "_get_user_db", lambda: fake_db)
    monkeypatch.setattr(au, "_record_audit", lambda *a, **k: None)

    from fastapi import HTTPException

    def _missing(user_id, acting):
        raise HTTPException(status_code=404, detail="User not found")

    monkeypatch.setattr(au, "_target_user", _missing)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(au.disable_user("ghost", admin="__token__"))

    assert exc.value.status_code == 404
    assert fake_db.calls == []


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
