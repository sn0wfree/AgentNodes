"""Extracted from cli.py — session management commands.

Contains:
- cmd_session_list
- cmd_session_show
- cmd_session_search
- cmd_session_delete
- cmd_session_fork

B4 D3: ``cmd_session_stats`` was retired with the legacy
``core.session.db`` metrics logger. ``EventStore.health_report()`` is the
current source of write-path/backend health; run
``pytest tests/test_event_store_comprehensive.py -k health`` or call it from
Python.
"""

from __future__ import annotations


def cmd_session_fork(args) -> int:
    """分叉会话：复制事件前缀到新会话（2026-11-28 分叉实施 B3）。

    语义见 GLOSSARY「分叉」。两种定位（二选一）：
    - ``--at-message <id>``（可加 ``--boundary before|after``，默认 before）；
    - ``--at-seq <n>``（事件序号直通内核，跳过消息解析）。
    内核单点 ``SessionService.fork_session``（与 Web 端点同一条路径）。
    """
    from agentnodes.apps.chat.session_views import session_detail
    from agentnodes.kernel.session.service import SessionService
    from agentnodes.kernel.session.state.event_store import EventStore
    from agentnodes.kernel.session.state.memory_manager import resolve_db_path
    from agentnodes.kernel.session.store import SessionStore

    if not session_detail(args.session_id):
        print(f"会话 {args.session_id} 不存在")
        return 1
    if (args.at_message is None) == (args.at_seq is None):
        print("必须且只能指定 --at-message 或 --at-seq 之一")
        return 2

    # 与 EventStore 同一统一库路径解析（chat.py:90 注释的单源约定），
    # 否则 event_log 写进 A 库、messages 物化读 B 库。
    db_path = resolve_db_path(None)
    store = SessionStore(db_path)
    event_bus = EventStore(db_path=db_path)
    service = SessionService(store=store, event_bus=event_bus)
    try:
        result = service.fork_session(
            args.session_id,
            at_message_id=args.at_message,
            boundary=args.boundary,
            at_seq=args.at_seq,
        )
    except LookupError as exc:
        print(f"分叉失败：{exc}")
        return 1
    except RuntimeError as exc:
        print(f"分叉失败（存储降级，无法分叉）：{exc}")
        return 1
    except ValueError as exc:
        print(f"分叉失败：{exc}")
        return 2
    finally:
        # 批量异步持久化（2026-12-24）：fork_session 末段 emit 的 fork.created
        # 还在待写队列里；CLI 一次性进程退出前必须 close()（flush 待写事件）。
        event_bus.close()
        store.close()

    print(f"已分叉 {args.session_id} -> {result['new_session_id']}")
    print(f"  标题:      {result['title']}")
    print(f"  边界:      at_seq={result['at_seq']} boundary={args.boundary}")
    print(f"  复制事件:  {result['copied_events']}")
    print(f"  消息条数:  {result['message_count']}")
    return 0


def cmd_session_list(args) -> int:
    """列出会话（统一库，B4 D5）。

    走 ``apps.chat.session_views``（M3：L1 前端拿 L2 领域行数据，不再
    直调 L3 reader）。
    """
    from agentnodes.apps.chat.session_views import list_recent_sessions

    sessions = list_recent_sessions(limit=args.limit)

    if not sessions:
        print("暂无会话")
        return 0

    from datetime import datetime

    print(f"=== 会话列表 (共 {len(sessions)} 个) ===")
    for s in sessions:
        created = datetime.fromtimestamp(s["updated_at"]).strftime("%Y-%m-%d %H:%M")
        title = s.get("title") or "(untitled)"
        print(f"  {s['id'][:16]:16s}  {created}  {title}")

    return 0


def cmd_session_show(args) -> int:
    """显示会话详情（统一库，B4 Step 3）。

    原实现读 ``core.session.db.SessionDB`` 的 ``session.metadata_json`` /
    ``msg.timestamp``——旧 dataclass 根本没有这两个字段，所以它一直是坏的
    （AttributeError）。统一库的列名是 ``created_at`` / ``metadata_json``。
    """
    from agentnodes.apps.chat.session_views import session_detail, session_messages

    session = session_detail(args.session_id)
    if not session:
        print(f"会话 {args.session_id} 不存在")
        return 1

    from datetime import datetime
    created = datetime.fromtimestamp(session["created_at"]).strftime("%Y-%m-%d %H:%M:%S")
    updated = datetime.fromtimestamp(session["updated_at"]).strftime("%Y-%m-%d %H:%M:%S")

    print("=== 会话详情 ===")
    print(f"  ID:        {session['id']}")
    print(f"  标题:      {session.get('title') or '(untitled)'}")
    print(f"  创建时间:  {created}")
    print(f"  更新时间:  {updated}")

    messages = session_messages(args.session_id, limit=50)
    if messages:
        print(f"\n=== 消息 (共 {len(messages)} 条) ===")
        for msg in messages:
            ts = datetime.fromtimestamp(msg["created_at"]).strftime("%H:%M:%S")
            content = (msg["content"] or "")[:120]
            print(f"  [{ts}] {msg['role']}: {content}")
    else:
        print("\n(无消息)")

    return 0


def cmd_session_search(args) -> int:
    """搜索消息（统一库 LIKE，B4 Step 3）。

    旧实现走 ``SessionDB`` 的 FTS5 索引；当前 Web 搜索端点已经改用 LIKE
    （trigram 分词器行为问题），这里跟随线上语义，不重新引入第二套索引。
    """
    from agentnodes.apps.chat.session_views import search_session_messages

    results = search_session_messages(args.query, limit=args.limit)

    if not results:
        print(f"未找到匹配 '{args.query}' 的消息")
        return 0

    print(f"=== 搜索结果 (共 {len(results)} 条, 关键词: {args.query}) ===")
    for r in results:
        session_id = (r.get("session_id") or "?")[:12]
        role = r.get("role", "?")
        content = (r.get("content", "") or "")[:120]
        print(f"  [{session_id}] {role}: {content}")

    return 0


def cmd_session_delete(args) -> int:
    """删除会话（E1 起软删，与 web 一致：archived=1，消息与 event_log 保留）。

    删除的完整生命周期（归档 + 投影缓存失效）归
    ``composition.delete_session_lifecycle``（第三轮复审候选 S2）——
    Web 与 CLI 共用同一操作。
    """
    from agentnodes.apps.chat.session_views import session_detail
    from agentnodes.interfaces.api.composition import delete_session_lifecycle

    if not session_detail(args.session_id):
        print(f"会话 {args.session_id} 不存在")
        return 1

    ok = delete_session_lifecycle(args.session_id)
    if ok:
        print(f"已删除会话 {args.session_id}（软删：数据保留，列表/搜索不再显示）")
    else:
        print(f"删除会话 {args.session_id} 失败")
        return 1

    return 0
