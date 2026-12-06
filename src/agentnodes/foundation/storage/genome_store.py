"""基因组版本链的持久化（L4 存储原语）。

**为什么必须在 L4**：``GenomeVersionStore`` 在 kernel（L3），它要落盘就得
依赖存储层——L3 → L4 是下行，合法。反过来让 foundation import kernel 才是
上行违规。所以这里只做**纯 dict 读写**，不认识 ``GenomeVersion`` 类型；
类型还原由 kernel 侧完成（与 ``foundation/storage/holdout/store.py`` 同一
分工）。

**为什么需要持久化**：当前 ``GenomeVersionStore`` 的链全部在内存里。
进程一重启，所有经 ``ValidationGate`` 验证通过的进化结果归零——回到
``gv-0``。一个自我进化系统若基因组活不过进程，等于没有进化。

**存储形态**：单文件 JSONL（append-only）+ 两个指针文件。

- ``chain.jsonl``：每行一个版本的 dict，只追加，不改写（历史的不可变性
  与内存链一致——回退是移动指针，不是改历史）
- ``active.json``：**当前版本的 ``version_id``**（权威指针）
- ``cursor.json``：当前游标（整数索引）——**历史格式**，仅用于迁移旧库

**为什么权威指针必须是 ``version_id`` 而不是整数索引**（2026-12-06 修复）：
内存实现里 ``activate()`` 会丢弃游标之后的分支（线性化版本链），而落盘时这些行
按 append-only 保留。于是整数索引在磁盘链上的含义与内存链**不再一致**：
`A → B → rollback(A) → C` 之后，内存游标指向 C（磁盘第 4 行），而磁盘游标仍是 2，
重启后按整数索引取到的却是 B。实测确认（见 ``test_genome_persistence.py``）。
⇒ 指针改存 ``version_id``：重启时**按 id 查找**行，语义与内存链一致，且天然免疫行号漂移。

**迁移与失败语义**（不再静默兜底）：

- 旧库只有 ``cursor.json``：读出整数游标 → 映射到该行的 ``version_id`` → 用它作权威指针，
  并**立即回写** ``active.json``。迁移失败（索引越界 / 行无 id）时**显式失败**，
  不再静默退回 0（那正是「恢复错版」的同类问题）。
- ``active.json`` 指向的 ``version_id`` 在链上不存在：显式失败并保留磁盘内容，不静默改指。
- 链里有半写行：仍跳过（append-only 的历史事实不能改），但**显式告警**并记明跳了几行。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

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
        self._lock = threading.RLock()

    # ── 写 ──────────────────────────────────────────────────────────

    def append(self, version: dict[str, Any]) -> None:
        """追加一个版本快照（append-only，不改写既有行）。"""
        line = json.dumps(
            version, ensure_ascii=False, sort_keys=True, default=str
        )
        with self._lock:
            with self._chain_path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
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

    def set_active(self, version_id: str) -> None:
        """记录**当前生效版本**的 ``version_id``（权威指针，原子替换）。

        为什么不用整数游标：``activate()`` 会线性化内存链（丢弃游标之后的分支），
        而磁盘链是 append-only、保留被弃分支。整数索引在两条链上含义不同，
        重启后按索引取到的可能是另一个版本（``A → B → rollback(A) → C`` 恢复出 B）。
        按 ``version_id`` 查找则与内存链语义一致，且免疫行号漂移。
        """
        payload = json.dumps({"active": str(version_id)}, ensure_ascii=False)
        tmp = self._active_path.with_suffix(".tmp")
        with self._lock:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, self._active_path)

    # ── 读 ──────────────────────────────────────────────────────────

    def load_chain(self) -> list[dict[str, Any]]:
        """读回全部版本（保持写入顺序）。文件不存在时返回空列表。"""
        if not self._chain_path.exists():
            return []
        out: list[dict[str, Any]] = []
        skipped = 0
        with self._lock:
            for line in self._chain_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    # 半写行（崩溃时可能留下）跳过，不阻断整体加载——
                    # 丢一个尾部残行比整个基因组报错更有价值。
                    skipped += 1
        if skipped:
            logger.warning(
                "genome chain: skipped %d corrupt line(s); recovered %d version(s)",
                skipped, len(out),
            )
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
        if not self._active_path.exists():
            return None
        try:
            data = json.loads(self._active_path.read_text(encoding="utf-8"))
            active = str(data.get("active") or "").strip()
        except Exception as exc:  # noqa: BLE001
            raise ValueError(f"genome active pointer unreadable: {exc}") from exc
        if not active:
            raise ValueError("genome active pointer is empty")
        return active

    # ── 维护 ────────────────────────────────────────────────────────

    def exists(self) -> bool:
        return self._chain_path.exists() and self._chain_path.stat().st_size > 0

    def clear(self) -> None:
        """清空存储（测试用）。"""
        with self._lock:
            for p in (self._chain_path, self._cursor_path):
                if p.exists():
                    p.unlink()


__all__ = ["DEFAULT_SUBDIR", "GenomeStore"]
