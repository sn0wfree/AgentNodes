"""基因组版本链的持久化（L4 存储原语）。

**为什么必须在 L4**：``GenomeVersionStore`` 在 kernel（L3），它要落盘就得
依赖存储层——L3 → L4 是下行，合法。反过来让 foundation import kernel 才是
上行违规。所以这里只做**纯 dict 读写**，不认识 ``GenomeVersion`` 类型；
类型还原由 kernel 侧完成（与 ``foundation/storage/holdout/store.py`` 同一
分工）。

**为什么需要持久化**：当前 ``GenomeVersionStore`` 的链全部在内存里。
进程一重启，所有经 ``ValidationGate`` 验证通过的进化结果归零——回到
``gv-0``。一个自我进化系统若基因组活不过进程，等于没有进化。

**存储形态**：单文件 JSONL（append-only）+ 活动版本指针。

- ``chain.jsonl``：每行一个版本的 dict，只追加，不改写（历史的不可变性
  与内存链一致——回退是移动指针，不是改历史）
- ``active.json``：**当前版本的 ``version_id``**（权威指针）
- ``cursor.json``：历史整数游标，只用于确认单记录旧库

**为什么权威指针必须是 ``version_id`` 而不是整数索引**（2026-12-06 修复）：
内存实现里 ``activate()`` 会丢弃游标之后的分支（线性化版本链），而落盘时这些行
按 append-only 保留。于是整数索引在磁盘链上的含义与内存链**不再一致**：
`A → B → rollback(A) → C` 之后，内存游标指向 C（磁盘第 4 行），而磁盘游标仍是 2，
重启后按整数索引取到的却是 B。实测确认（见 ``test_genome_persistence.py``）。
⇒ 指针按 ``version_id`` 查找当前版本，父版本关系决定历史和回滚目标。

**迁移与失败语义**（不再静默兜底）：

- 旧库只有 ``cursor.json``：仅单记录时能安全迁移，多记录时拒绝猜测。
- ``active.json`` 指向的 ``version_id`` 在链上不存在：显式失败并保留磁盘内容，不静默改指。
- 链里有损坏或半写行：显式失败，保留原始文件供修复。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

logger = logging.getLogger(__name__)

DEFAULT_SUBDIR = "genome"
_CHAIN_FILE = "chain.jsonl"
_CURSOR_FILE = "cursor.json"
_ACTIVE_FILE = "active.json"


class GenomeStore:
    """基因组版本链的纯 dict 持久化。

    :param root: 存储根目录（通常是 ``<workspace>/.quantnodes/genome``）
    """

    def __init__(self, root: str | Path) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._chain_path = self._root / _CHAIN_FILE
        self._cursor_path = self._root / _CURSOR_FILE
        self._active_path = self._root / _ACTIVE_FILE
        self._lock_path = self._root / "genome.lock"
        self._lock = threading.RLock()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Serialize read-modify-write operations across processes."""
        with self._lock:
            with self._lock_path.open("a+b") as lock_file:
                lock_file.seek(0)
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    if os.name == "nt":
                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    # ── 写 ──────────────────────────────────────────────────────────

    def append(self, version: dict[str, Any]) -> None:
        """追加一个版本快照（append-only，不改写既有行）。"""
        line = json.dumps(
            version, ensure_ascii=False, sort_keys=True, default=str
        )
        with self._lock:
            with self._chain_path.open("a+b") as f:
                f.seek(0, os.SEEK_END)
                if f.tell():
                    f.seek(-1, os.SEEK_END)
                    if f.read(1) != b"\n":
                        raise ValueError("genome chain has an incomplete trailing record")
                f.write((line + "\n").encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())

    def set_cursor(self, index: int) -> None:
        """记录当前游标（原子替换，避免半写）。

        **历史格式**：整数索引。权威指针是 ``set_active`` 写的 ``version_id``；
        本方法保留只为迁移旧库与诊断，不再是恢复的判据。
        """
        payload = json.dumps({"cursor": int(index)}, ensure_ascii=False)
        tmp = self._cursor_path.with_suffix(".tmp")
        with self._lock:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self._cursor_path)

    def set_active(self, version_id: str) -> str:
        """记录**当前生效版本**的 ``version_id``（权威指针，原子替换）。

        为什么不用整数游标：``activate()`` 会线性化内存链（丢弃游标之后的分支），
        而磁盘链是 append-only、保留被弃分支。整数索引在两条链上含义不同，
        重启后按索引取到的可能是另一个版本（``A → B → rollback(A) → C`` 恢复出 B）。
        按 ``version_id`` 查找则与内存链语义一致，且免疫行号漂移。
        """
        revision = uuid.uuid4().hex
        payload = json.dumps(
            {"active": str(version_id), "revision": revision}, ensure_ascii=False
        )
        tmp = self._active_path.with_suffix(".tmp")
        with self._lock:
            with tmp.open("w", encoding="utf-8") as file:
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            os.replace(tmp, self._active_path)
        return revision

    # ── 读 ──────────────────────────────────────────────────────────

    def load_chain(self) -> list[dict[str, Any]]:
        """读回全部版本（保持写入顺序）。文件不存在时返回空列表。"""
        if not self._chain_path.exists():
            return []
        out: list[dict[str, Any]] = []
        with self._lock:
            for number, line in enumerate(
                self._chain_path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"genome chain has corrupt line {number}") from exc
                if not isinstance(record, dict):
                    raise ValueError(f"genome chain has invalid line {number}")
                out.append(record)
        return out

    def load_cursor(self) -> int:
        """读回游标（历史格式）。文件不存在时返回 0；**损坏时抛错**。

        损坏即抛错而非静默退回 0：静默退回 0 会让恢复指向链上另一个版本，
        与「恢复错版」是同一类问题——恢复必须指向**确切**的那一版。
        """
        if not self._cursor_path.exists():
            return 0
        try:
            data = json.loads(self._cursor_path.read_text(encoding="utf-8"))
            return max(0, int(data.get("cursor", 0)))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"genome cursor unreadable: {exc}") from exc

    def load_active(self) -> str | None:
        """读回**当前生效版本的 ``version_id``**（权威指针）。

        返回 None = 从未写过（全新库，或旧库待迁移）。文件损坏则抛错——
        指针损坏时静默当成「未写过」会让恢复落到链上另一版。
        """
        return self.load_active_state()[0]

    def load_active_state(self) -> tuple[str | None, str | None]:
        """Return the active version and its revision for stale-writer detection."""
        if not self._active_path.exists():
            return None, None
        try:
            data = json.loads(self._active_path.read_text(encoding="utf-8"))
            active = str(data.get("active") or "").strip()
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"genome active pointer unreadable: {exc}") from exc
        if not active:
            raise ValueError("genome active pointer is empty")
        revision = data.get("revision")
        if revision is not None and (not isinstance(revision, str) or not revision):
            raise ValueError("genome active pointer revision is invalid")
        return active, revision

    # ── 维护 ────────────────────────────────────────────────────────

    def exists(self) -> bool:
        return self._chain_path.exists() and self._chain_path.stat().st_size > 0

    def clear(self) -> None:
        """清空存储（测试用）。"""
        with self._lock:
            for p in (self._chain_path, self._cursor_path):
                if p.exists():
                    p.unlink()


# ── 只读枚举原语（S5）───────────────────────────────────────────────────
#
# **为什么不复用 ``GenomeStore`` 实例**：``GenomeStore.__init__`` 会
# ``mkdir(parents=True, exist_ok=True)`` ⇒ 构造实例等于**给不存在的
# workspace 建目录**。枚举是只读操作（不得给任何状态），所以这里提供
# 模块级纯读函数：**先判存在，再读文件**——绝不 mkdir、绝不写。
#
# **集合来源不在这层**：枚举哪些 workspace 由调用方给定（零扫盘），
# 判定与展示在 ``interfaces/cli/commands/gene_status.py``（L1）。
#
# **语义与实例方法同款但刻意不共用代码**：实例路径带写锁与事务，读路径
# 不需要；两者解析规则必须一致，故这里逐条对齐（损坏行 ⇒ 显式抛错，
# 绝不静默跳过——静默跳过会让枚举结论"看起来完整"而实际缺段历史）。

def read_chain_versions(root: str | Path) -> list[dict[str, Any]]:
    """纯只读读回 ``<root>/chain.jsonl`` 的全部版本记录。

    - 文件不存在 ⇒ 空列表（**不建目录**）；
    - 损坏行 / 非 dict 行 ⇒ ``ValueError``（与 ``GenomeStore.load_chain``
      同款：损坏必须显式暴露，静默跳过会让枚举结论"看起来完整"而实际
      缺段历史）。

    **只读**：不创建目录、不写文件、不碰游标与活动指针。
    """
    chain_path = Path(root) / _CHAIN_FILE
    if not chain_path.exists():
        return []
    out: list[dict[str, Any]] = []
    for number, line in enumerate(
        chain_path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"genome chain has corrupt line {number}") from exc
        if not isinstance(record, dict):
            raise ValueError(f"genome chain has invalid line {number}")
        out.append(record)
    return out


def read_active_version_id(root: str | Path) -> str | None:
    """纯只读读回 ``<root>/active.json`` 指向的 ``version_id``。

    - 指针不存在 ⇒ ``None``（从未写过 / 全新库）；
    - 指针损坏 ⇒ ``ValueError``（静默当成"未写过"会让恢复落到链上另一版，
      与 ``GenomeStore.load_active`` 同款理由）。

    **只读**：不创建目录、不写文件。
    """
    active_path = Path(root) / _ACTIVE_FILE
    if not active_path.exists():
        return None
    try:
        data = json.loads(active_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"genome active pointer unreadable: {exc}") from exc
    active = str(data.get("active") or "").strip()
    if not active:
        raise ValueError("genome active pointer is empty")
    return active


__all__ = [
    "DEFAULT_SUBDIR",
    "GenomeStore",
    "read_active_version_id",
    "read_chain_versions",
]
