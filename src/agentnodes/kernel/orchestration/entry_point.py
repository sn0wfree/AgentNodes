"""EntryPoint —— per-session 分桶门面（协议端点的 E1 形态）。

契约文档 §1/§3：协议端点做 契约校验 + 幂等去重 + 惰性建会话 + 转发 mailbox，
全部快同步。E1 的幂等去重是进程内存实现（E5 换持久化存储，接口不变）；
session 解析由注入的 resolver 完成（E1 用内存表，全局登记索引属 0.4/0.5）。
"""
from __future__ import annotations

import threading
import uuid
from typing import Callable, Iterable

from agentnodes.kernel.orchestration.contracts import (
    QueueMode,
    Receipt,
    RejectReason,
    WorkRequest,
    validate_work_request,
)
from agentnodes.kernel.orchestration.mailbox import (
    DEFAULT_AGING_S,
    DEFAULT_CAP,
    DEFAULT_STEER_CAP,
    EventSink,
    Mailbox,
)
from agentnodes.kernel.orchestration.session_keys import (
    physical_session_id,
)


class EntryPoint:
    """门面：session_key → Mailbox 分桶 + 幂等索引 + 惰性会话注册。"""

    def __init__(
        self,
        *,
        cap: int = DEFAULT_CAP,
        steer_cap: int = DEFAULT_STEER_CAP,
        aging_s: float = DEFAULT_AGING_S,
        clock: Callable[[], float] | None = None,
        sink: EventSink | None = None,
        is_session_active: Callable[[str], object] | None = None,
        on_interrupt: Callable[[str], object] | None = None,
    ) -> None:
        import time

        self._clock = clock or time.time
        self._sink = sink
        self._cap = cap
        self._steer_cap = steer_cap
        self._aging_s = aging_s
        # B1：interrupt 工单到达时的取消回调（session_id -> bool）。
        # None = 只插队不取消（旧行为，测试/直构路径）。
        self._on_interrupt = on_interrupt
        # R2.2：steer 路由查询（session_id -> 是否有活跃 run）。生产由
        # Gateway 注入 fence.active_run；None = 全部按「无活跃」处理。
        self._is_active = is_session_active
        self._mailboxes: dict[str, Mailbox] = {}
        self._sessions: dict[str, str] = {}  # session_key -> session_id
        self._idempotency: dict[str, tuple[str, Receipt]] = {}  # key -> (digest, receipt)
        self._lock = threading.RLock()

    # ── 提交（快同步，契约 §5 不变量 8） ─────────────────

    def submit(
        self,
        request: WorkRequest,
        *,
        max_pending: int | None = None,
    ) -> Receipt:
        with self._lock:
            return self._submit_locked(request, max_pending=max_pending)

    def _submit_locked(
        self,
        request: WorkRequest,
        *,
        max_pending: int | None,
    ) -> Receipt:
        reason = validate_work_request(request)
        if reason is not None:
            return Receipt.reject(reason)

        if request.idempotency_key:
            digest = request.payload_digest()
            prior = self._idempotency.get(request.idempotency_key)
            if prior is not None:
                prior_digest, prior_receipt = prior
                if prior_digest != digest:
                    return Receipt.reject(RejectReason.IDEMPOTENCY_CONFLICT)
                return prior_receipt  # 等价重试：原回执原样返回

        mailbox = self._mailbox_for(request.session_key)
        # R2.2/R3：steer 路由——fence 域 = 物理 session id（剥 kind 前缀），
        # chat 与 automation 的活跃 run 由此同域互斥。C6：剥离收
        # ``session_keys.physical_session_id`` 单点。
        physical = physical_session_id(request.session_key)
        if self._is_active is not None:
            active = bool(self._is_active(physical))
        else:
            active = None
        # B1：interrupt 语义——有活跃 run 时先触发取消，再照常入队
        # （定稿：「取消该捕获的活跃 turn，打断输入优先接 next」）。
        if (
            request.queue_mode is QueueMode.INTERRUPT
            and active
            and self._on_interrupt is not None
        ):
            try:
                self._on_interrupt(physical)
            except Exception:  # noqa: BLE001 —— 中断回调失败静默：取消失败不阻断入队
                pass
        receipt = mailbox.submit(
            request,
            resolve_session=self._resolve_session,
            is_session_active=active,
            max_pending=max_pending,
        )

        if request.idempotency_key and receipt.accepted:
            self._idempotency[request.idempotency_key] = (
                request.payload_digest(),
                receipt,
            )
        return receipt

    # ── 观测/消费（A2/E5 接线） ─────────────────────────

    def mailbox_for(self, session_key: str) -> Mailbox | None:
        with self._lock:
            return self._mailboxes.get(session_key)

    def pause_session(self, session_key: str) -> bool:
        """暂停已有会话 mailbox；不会因控制请求而惰性创建 mailbox。"""
        with self._lock:
            mailbox = self._mailboxes.get(session_key)
            return mailbox.pause() if mailbox is not None else False

    def resume_session(self, session_key: str) -> bool:
        """恢复已有会话 mailbox；未暂停或不存在时返回 False。"""
        with self._lock:
            mailbox = self._mailboxes.get(session_key)
            return mailbox.resume() if mailbox is not None else False

    def iter_mailboxes(self) -> Iterable[tuple[str, Mailbox]]:
        """遍历所有已建 mailbox（消费者清空队列用；快照语义）。"""
        with self._lock:
            return tuple(self._mailboxes.items())

    def session_id_for(self, session_key: str) -> str | None:
        with self._lock:
            return self._sessions.get(session_key)

    def restore_session(self, session_key: str, session_id: str) -> None:
        """B2：fold 恢复 session_key → uuid 映射（同 key 落回同一 aggregate）。"""
        with self._lock:
            existing = self._sessions.get(session_key)
            if existing is None:
                self._sessions[session_key] = session_id

    # ── 内部 ─────────────────────────────────────────────

    def _mailbox_for(self, session_key: str) -> Mailbox:
        mailbox = self._mailboxes.get(session_key)
        if mailbox is None:
            mailbox = Mailbox(
                session_key,
                cap=self._cap,
                steer_cap=self._steer_cap,
                aging_s=self._aging_s,
                clock=self._clock,
                sink=self._sink,
            )
            self._mailboxes[session_key] = mailbox
        return mailbox

    def _resolve_session(self, session_key: str) -> str:
        """惰性创建：首次出现分配 uuid 物理会话 id（永不复用，P-4）。"""
        session_id = self._sessions.get(session_key)
        if session_id is None:
            session_id = str(uuid.uuid4())
            self._sessions[session_key] = session_id
        return session_id
