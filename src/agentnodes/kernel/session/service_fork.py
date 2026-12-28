"""SessionService 分叉主题 mixin（从 service.py 拆出，W-split）。

事件级分叉边界解析（resolve_fork_boundary）、会话前缀复制（fork_session）、
两段式 pending 残留自愈（recover_stale_forks）。公开门面仍是 service.py 的 SessionService。
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any, Callable, Optional

# 日志通道名保持原 service.py 的 logger 名（caplog / 日志过滤契约）
logger = logging.getLogger("agentnodes.kernel.session.service")


class SessionForkMixin:
    """Host surface：由 SessionService 提供。"""

    store: Any
    event_bus: Any

    #: 参与回合边界解析的事件类型。message_received = 用户回合起点；
    #: assistant_message = 助手消息终点（一回合可多次——ReAct 迭代）。
    _FORK_BOUNDARY_TYPES = ("message_received", "assistant_message")

    def resolve_fork_boundary(
        self,
        session_id: str,
        message_id: str,
        boundary: str,
    ) -> int:
        """把「消息 id + 边界」解析为 fork 的 ``at_seq``（事件级）。

        注意：``messages.seq`` 是投影局部计数（``len(state.messages)+1``，
        projection_handlers.py:105），不是事件 seq——边界解析必须走
        event_log（2026-11-28 实读修正规划 D2 的实现路径）。

        - ``before``：复制前缀**不含**该消息。用户消息 →
          ``message_received.seq - 1``；助手消息 → 该回合用户消息的
          ``message_received.seq - 1``（经 attempt_id 回溯，退化为
          就近前一个 message_received）。
        - ``after``：复制前缀**含**该消息及其回合 → 下一个回合起点的
          ``message_received.seq - 1``；已是最后一回合 → ``last_seq``。
        """
        if boundary not in ("before", "after"):
            raise ValueError(f"boundary must be 'before' or 'after', got {boundary!r}")
        boundaries = self.event_bus.replay(
            session_id, from_seq=0, types=self._FORK_BOUNDARY_TYPES,
        )
        if not boundaries:
            raise LookupError(f"session {session_id!r} has no boundary events")
        target = next(
            (
                ev for ev in boundaries
                if message_id in (ev.data.get("message_id"), ev.data.get("user_message_id"))
            ),
            None,
        )
        if target is None:
            # N7（2026-11-29 真机 F8 联测）：失败回合的助手消息（如 429
            # 中途失败）只有流式事件、没有 assistant_message 边界——但它在
            # 投影里是一等消息行，UI 照样提供「从此分叉」。回退：取全事件
            # 流里**最后一个**携带该 message_id 的事件充当隐式助手边界
            # （该消息的终点），解析语义与正常助手消息一致。
            stream = self.event_bus.replay(session_id, from_seq=0)
            hits = [
                ev for ev in stream
                if ev.data.get("message_id") == message_id
            ]
            if not hits:
                raise LookupError(
                    f"message {message_id!r} not found in session {session_id!r} "
                    "(no message_received/assistant_message boundary event)"
                )
            last = hits[-1]
            target = SimpleNamespace(
                type="assistant_message", seq=last.seq, data=last.data,
            )
        user_starts = [
            ev for ev in boundaries if ev.type == "message_received"
        ]
        if boundary == "before":
            anchor = target
            if target.type == "assistant_message":
                # 回合锚点：同 attempt 的用户消息。真实会话 message_received
                # 双发（queued + processing 均带 attempt_id，2026-11-29 F8
                # 真机 N8）——必须取**首次 emission**（min seq，回合真正
                # 起点）；取 processing 副本会让 at_seq 落在本回合用户消息
                # 之后，重试分叉把用户消息复制进去造成重复（fork17 实测）。
                attempt_id = target.data.get("attempt_id")
                preceding = [ev for ev in user_starts if ev.seq < target.seq]
                anchor = None
                if attempt_id is not None:
                    matches = [
                        ev for ev in preceding
                        if ev.data.get("attempt_id") == attempt_id
                    ]
                    if matches:
                        anchor = matches[0]  # ascending replay → 首次 emission
                if anchor is None and preceding:
                    # legacy 回退（attempt 缺失/不匹配）：最近回合的首次
                    # emission——按 message_id 去重后取最后一个回合起点。
                    seen: set[str] = set()
                    turn_starts = [
                        ev for ev in preceding
                        if ev.data.get("message_id") not in seen
                        and not seen.add(ev.data.get("message_id"))
                    ]
                    anchor = turn_starts[-1] if turn_starts else None
                if anchor is None:
                    raise ValueError(
                        f"assistant message {message_id!r} has no preceding user turn"
                    )
            at_seq = anchor.seq - 1
            if at_seq < 1:
                raise ValueError("nothing to fork before the first user message")
            return at_seq
        # boundary == "after"：下一回合起点之前 = 本回合（含后续助手
        # 事件）全部包含。
        next_turn = next(
            (ev for ev in user_starts if ev.seq > target.seq),
            None,
        )
        if next_turn is not None:
            return next_turn.seq - 1
        return self.event_bus.last_seq(session_id)

    def fork_session(
        self,
        session_id: str,
        *,
        at_message_id: str | None = None,
        boundary: str = "before",
        at_seq: int | None = None,
        new_session_id: str | None = None,
        busy_check: Optional[Callable[[], None]] = None,
    ) -> dict[str, Any]:
        """分叉会话：复制事件前缀到新会话，源会话保持完整不动。

        两种定位方式（二选一）：
        - ``at_message_id`` + ``boundary``（"before"/"after"）：经
          :meth:`resolve_fork_boundary` 解析（Web 前端路径）；
        - ``at_seq``：直通事件序号（CLI ``session fork --at-seq`` 路径）。

        步骤（方案 B 两段式，见 docs/design/fork-atomicity-plan-b-20261129.md）：
        解析边界 → [B1] ``busy_check()`` 忙碌检查（注入 callable，L1 构造，
        kernel 不 import apps）→ ``EventStore.fork``（锁内快照）→ seq 映射
        构建与 compact marker 重映射（仅源 seq 有缺口时，offset≠0）→ 新会话
        行（血缘 + 标题 ``原标题 · 分叉N`` + owner 继承 + ``stage=pending``）
        → 投影物化（fork 只复制 event_log，messages 物化表需一次重建）→
        回填计数并移除 stage（同一事务成功点）→ 源会话 emit ``fork.created``。
        返回新会话元数据 dict。

        两段式语义：④ 建行到 ⑥ 成功点之间崩溃 → 残留 ``stage=pending`` 行，
        由 :meth:`recover_stale_forks` 惰性自愈（物化幂等，重跑无害）；成功点
        之后 ⑦ 失败只缺审计事件，新会话已完整可用。

        ``busy_check`` 由 L1（router）用 apps 层的查询用例构造——忙碌检查与
        复制同层执行，消除「router 检查 → service 复制」两步之间的竞态窗口。
        抛 ``RuntimeError`` → router 映射 409。

        错误映射约定（router 翻译）：``ValueError``→400、``LookupError``
        →404、``RuntimeError``（InMemory 后端 / 忙碌）→409。
        """
        import time as _time

        from agentnodes.kernel.session.db import _get_db

        if (at_message_id is None) == (at_seq is None):
            raise ValueError("exactly one of at_message_id / at_seq is required")

        # [B3] 惰性自愈：每次分叉前先清理超时的 pending 残留（幂等、只动
        # stage=pending 的系统行，绝不触碰正常会话）。
        self.recover_stale_forks()

        if at_seq is None:
            assert at_message_id is not None  # narrowing for type checkers
            at_seq = self.resolve_fork_boundary(session_id, at_message_id, boundary)

        # [B1] 忙碌检查：callable 由 L1 注入（原在 router，与复制之间无锁；
        # kernel 不 import apps——层向由调用方保证）。None = 不检查（CLI/
        # 既有测试路径）。
        if busy_check is not None:
            busy_check()

        # 源会话行：owner 继承 + 标题编号基数。会话不存在 → LookupError。
        with _get_db() as conn:
            src_row = conn.execute(
                "SELECT id, user_id, title FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
            if src_row is None:
                raise LookupError(f"session {session_id!r} not found")
            fork_count = conn.execute(
                # json_extract 而非 LIKE：json_remove 会把 JSON 重排为紧凑格式
                # （冒号后无空格），LIKE 空格模式匹配不到（2026-11-29 实测）。
                "SELECT COUNT(*) AS c FROM sessions "
                "WHERE json_extract(fork_meta_json, '$.forked_from') = ?",
                (session_id,),
            ).fetchone()["c"]

        new_sid, copied = self.event_bus.fork(
            session_id, int(at_seq), new_session_id=new_session_id,
        )
        at_seq = int(at_seq)

        # D4：compact marker 重映射——仅源 seq 空间有缺口（offset≠0）时。
        offset = at_seq - copied
        if offset != 0 and copied > 0:
            prefix = self.event_bus.replay(session_id, from_seq=0, limit=at_seq)
            seq_map = {ev.seq: rank for rank, ev in enumerate(prefix, start=1)}
            self.event_bus.remap_compact_markers(new_sid, seq_map)

        # [F8-P0] 身份重映射——复制事件原样携带源 message 身份（message_id /
        # text_id / call_id 等），而投影物化表以这些 id 为全局主键 UPSERT，
        # 分叉物化会把源会话的投影行改属到分叉名下（真机实测源消息 10→6→2，
        # event_log 完好）。与 D4 同型：只改写分叉副本的事件数据，源零接触。
        if copied > 0:
            self.event_bus.remap_message_identity(new_sid)

        # 新会话行：先建行（messages FK 指向 sessions），物化后回填计数。
        # [B2] stage=pending：④ 到 ⑥ 成功点之间崩溃 → 残留行由
        # recover_stale_forks 自愈（物化幂等）。
        title = f"{src_row['title']} · 分叉{fork_count + 1}"
        fork_meta = {
            "forked_from": session_id,
            "forked_at_seq": at_seq,
            "boundary_message_id": at_message_id,
            "created_at": _time.time(),
            "stage": "pending",
        }
        now = _time.time()
        with _get_db() as conn:
            conn.execute(
                "INSERT INTO sessions (id, user_id, title, created_at, updated_at, "
                "starred, tags_json, message_count, archived, fork_meta_json) "
                "VALUES (?, ?, ?, ?, ?, 0, '[]', 0, 0, ?)",
                (new_sid, src_row["user_id"], title, now, now,
                 json.dumps(fork_meta, ensure_ascii=False)),
            )
            conn.commit()

        message_count = self.store.materialize_projection(new_sid)
        with _get_db() as conn:
            # [B2] 成功点：回填计数 + 移除 stage 在**同一事务**——此后新会话
            # 对用户完全可用，不再有 pending 残留。
            conn.execute(
                "UPDATE sessions SET "
                "message_count = ?, updated_at = ?, "
                "fork_meta_json = json_remove(fork_meta_json, '$.stage') "
                "WHERE id = ?",
                (message_count, _time.time(), new_sid),
            )
            conn.commit()

        self.event_bus.emit(session_id, "fork.created", {
            "new_session_id": new_sid,
            "new_session_title": title,
            "at_seq": at_seq,
            "boundary_message_id": at_message_id,
            "copied_events": copied,
        })
        logger.info(
            "[FORK] %s -> %s at_seq=%d copied=%d title=%r",
            session_id, new_sid, at_seq, copied, title,
        )
        return {
            "new_session_id": new_sid,
            "title": title,
            "at_seq": at_seq,
            "copied_events": copied,
            "forked_from": session_id,
            "message_count": message_count,
        }

    def recover_stale_forks(self, max_age_s: float = 600.0) -> int:
        """惰性清理两段式分叉的 pending 残留（方案 B3）。

        ``fork_meta_json`` 含 ``"stage": "pending"`` 且 ``updated_at`` 距今
        超过 ``max_age_s`` 的会话行：

        - event_log 有该 sid 前缀 → 重跑物化（幂等）+ 回填计数 + 移除 stage；
        - event_log 无该 sid（会话行创建前/后异常的孤儿）→ 删除该行
          （**只删 stage=pending 的系统行**，绝不触碰正常会话——2026-11-29
          讨论稿红线：不自动清理用户数据）。

        返回修复/清理的行数。调用点：:meth:`fork_session` 入口顺手自愈；
        不挂后台任务。
        """
        import time as _time

        from agentnodes.kernel.session.db import _get_db

        now = _time.time()
        with _get_db() as conn:
            # json_extract 匹配 stage（LIKE 空格模式对 json_remove 的紧凑
            # 输出不可靠——见 fork_count 的同类修正）。
            rows = conn.execute(
                "SELECT id, updated_at, fork_meta_json FROM sessions "
                "WHERE json_extract(fork_meta_json, '$.stage') = 'pending' "
                "AND json_extract(fork_meta_json, '$.forked_from') IS NOT NULL",
            ).fetchall()

        fixed = 0
        for row in rows:
            try:
                meta = json.loads(row["fork_meta_json"] or "{}")
            except (json.JSONDecodeError, TypeError):
                continue
            if meta.get("stage") != "pending":
                continue
            try:
                age = now - float(row["updated_at"] or 0)
            except (TypeError, ValueError):
                continue
            if age < max_age_s:
                continue

            sid = row["id"]
            has_events = self.event_bus.last_seq(sid) > 0
            with _get_db() as conn:
                if has_events:
                    # ④ 后崩溃：event_log 已有前缀 → 物化 + 翻正（幂等）。
                    message_count = self.store.materialize_projection(sid)
                    conn.execute(
                        "UPDATE sessions SET "
                        "message_count = ?, updated_at = ?, "
                        "fork_meta_json = json_remove(fork_meta_json, '$.stage') "
                        "WHERE id = ? AND "
                        "json_extract(fork_meta_json, '$.stage') = 'pending'",
                        (message_count, _time.time(), sid),
                    )
                    conn.commit()
                    logger.info("[FORK][RECOVER] %s materialized (count=%d)", sid, message_count)
                else:
                    # ④ 前/异常孤儿：只删 stage=pending 的系统行。
                    conn.execute(
                        "DELETE FROM sessions WHERE id = ? AND "
                        "json_extract(fork_meta_json, '$.stage') = 'pending'",
                        (sid,),
                    )
                    conn.commit()
                    logger.info("[FORK][RECOVER] %s orphan removed", sid)
            fixed += 1
        return fixed
