"""编辑备份存储层（M3-C / A6 有限回退，2026-12-01）。

布局（工作区内 ``.agentnodes/edit-backups/``）::

    index.json                          每文件版本链 {relpath: [version_id, ...]}
    files/<sha1(relpath)>.json          元数据 {relpath, created_at, backup_hash,
                                                 after_hash, size, version_id}
    files/<sha1(relpath)>.<ts>.bak       内容快照（写入前原文）

**冲突判定的依据**是元数据里的 ``after_hash``——写入完成后内容的 sha1。
restore 时把当前文件哈希与之比对：相等 = 备份后无人改动 → 可安全回退；
不等 = 已被后续修改 → 拒绝（除非 force）。

**保留期**：每文件最多 ``MAX_VERSIONS_PER_FILE`` 版；总目录不超过
``MAX_TOTAL_BYTES``；超过 ``TTL_DAYS`` 天的版本惰性清理（默认 30 天，
``AGENTNODES_EDIT_BACKUP_TTL_DAYS=0`` = 不清理）。

**旧布局兼容**：M3-A 的平铺备份 ``<ts>__<relpath %2F 转义>`` 仍可被
``list_versions`` 发现（作为 legacy 版本，仅内容、无 after_hash → 回退时
按「force 语义」处理，见 restore 实现）。

**R-01（2026-12-14）**：核心实现收进 ``EditBackupStore``（持有 workspace，派生路径为
属性/方法）。模块级函数是**兼容门面**，函数体只有一行委托（R-015：完整测试 + 审计
能力齐备之前不删门面）。锁仍挂在**工具调用边界**（``workspace_locked``），类内方法
**不加锁**——一次工具调用 = 一批文件，多文件原子性由同一把锁覆盖。
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from functools import wraps
from pathlib import Path
from typing import Any, Iterator, Optional

from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.utils.io_utils import atomic_write_json, atomic_write_text
from agentnodes.kernel.agent.builtin_tools.utils import err_actionable

logger = logging.getLogger(__name__)

#: 备份根目录（相对工作区；.agentnodes 在工具 hard-deny 区——本模块是
#: 工具内部系统行为，不经 PathWhitelist，属受控内部写）。
BACKUP_ROOT = ".agentnodes/edit-backups"
#: 每文件保留的最大版本数。
MAX_VERSIONS_PER_FILE = 20
#: 备份目录总大小上限（字节）。
MAX_TOTAL_BYTES = 64 * 1024 * 1024
#: 版本保留天数（0 = 不清理）。
DEFAULT_TTL_DAYS = 30


def sha1_text(text: str) -> str:
    """文本 sha1（冲突判定用；统一 UTF-8 编码）。"""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _rel_key(relpath: str) -> str:
    """relpath → 稳定的文件键（sha1，避免路径分隔符/特殊字符问题）。"""
    return hashlib.sha1(relpath.encode("utf-8")).hexdigest()


def backup_root(workspace: Path) -> Path:
    return workspace / BACKUP_ROOT


def workspace_locked(execute):
    """Serialize tool operations using a workspace-scoped SQLite write lock."""
    @wraps(execute)
    def wrapped(self, ctx, *args, **kwargs):
        if ctx.workspace is None:
            return execute(self, ctx, *args, **kwargs)
        try:
            with EditBackupStore(ctx.workspace).lock():
                return execute(self, ctx, *args, **kwargs)
        except (OSError, sqlite3.Error) as exc:
            return err_actionable(
                f"backup lock failed: {exc}",
                fix="check backup storage permissions and retry",
                tool=self.name,
            )
    return wrapped


def _index_path(workspace: Path) -> Path:
    return backup_root(workspace) / "index.json"


def _files_dir(workspace: Path) -> Path:
    return backup_root(workspace) / "files"


def _read_index(workspace: Path) -> dict[str, list[str]]:
    p = _index_path(workspace)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise OSError(f"invalid backup index: {p}") from exc
    if not isinstance(data, dict) or any(
        not isinstance(key, str)
        or not isinstance(versions, list)
        or any(not isinstance(version, str) for version in versions)
        for key, versions in data.items()
    ):
        raise OSError(f"invalid backup index: {p}")
    return data


def _write_index(workspace: Path, index: dict[str, list[str]]) -> None:
    p = _index_path(workspace)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(p, index)


def _meta_path(workspace: Path, relpath: str, version_id: str) -> Path:
    """每版本一份元数据（`<sha1>.<version>.json`）。

    **不能按 relpath 单名存**——新版本会覆盖旧版本元数据，导致旧版本的
    after_hash 丢失、版本链断链（M3-C 实现期实测）。
    """
    return _files_dir(workspace) / f"{_rel_key(relpath)}.{version_id}.json"


def _content_path(workspace: Path, relpath: str, version_id: str) -> Path:
    return _files_dir(workspace) / f"{_rel_key(relpath)}.{version_id}.bak"


def _version_id() -> str:
    return uuid.uuid4().hex


def _legacy_candidates(workspace: Path) -> list[tuple[float, str, str, list[Path]]]:
    """M3-A 平铺备份 → 清理候选 ``(created, key, version_id, paths)``。

    这些文件不在 index.json 里，但**确实占用备份目录配额**。必须与索引
    版本一起参与 TTL / 容量清理，否则会既清不掉、又占满 MAX_TOTAL_BYTES，
    导致后续 write/edit/restore 永久失败（M3-C 保留期缺陷，2026-12-04）。
    key / version_id 加 ``legacy:`` 前缀，避免与结构化版本的 sha1 key 撞名。
    """
    root = backup_root(workspace)
    if not root.exists():
        return []
    out: list[tuple[float, str, str, list[Path]]] = []
    for path in root.iterdir():
        if not path.is_file() or "__" not in path.name:
            continue
        _, _, quoted = path.name.partition("__")
        if not quoted:
            continue
        out.append((
            path.stat().st_mtime,
            f"legacy:{quoted}",
            f"legacy:{path.name}",
            [path],
        ))
    return out


class EditBackupStore:
    """工作区内的编辑备份存储（R-01 地基）。

    持有 workspace，派生路径为属性/方法；模块级同名函数是兼容门面，
    函数体只做一行委托（R-015：门面删除排在最后）。

    锁归属（设计 §4.1 方案 A）：workspace_locked 仍挂在工具调用边界，
    本类方法**不加锁**。一次工具调用 = 一批文件，多文件原子性由同一把锁
    覆盖；需要显式事务边界时用 lock()，不要在每个方法里各加一把。
    """

    def __init__(self, workspace: Path) -> None:
        self._workspace = Path(workspace)

    # ── 派生路径 ────────────────────────────────────────────────────
    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def root(self) -> Path:
        return backup_root(self._workspace)

    @property
    def index_path(self) -> Path:
        return _index_path(self._workspace)

    @property
    def files_dir(self) -> Path:
        return _files_dir(self._workspace)

    @property
    def lock_path(self) -> Path:
        return self.root / "lock.sqlite"

    def meta_path(self, relpath: str, version_id: str) -> Path:
        return _meta_path(self._workspace, relpath, version_id)

    def content_path(self, relpath: str, version_id: str) -> Path:
        return _content_path(self._workspace, relpath, version_id)

    # ── 锁（唯一锁，调用边界用）────────────────────────────────────
    @contextmanager
    def lock(self) -> Iterator[None]:
        """工作区级 SQLite 写锁（BEGIN IMMEDIATE 串行）。

        锁文件 = root/lock.sqlite。一次工具调用持锁覆盖其全部文件操作，
        因此多文件批量写天然共享同一把锁（不重复加锁）。
        """
        self.root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.lock_path, timeout=30)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                yield

    # ── 索引 / 元数据 ───────────────────────────────────────────────
    def read_index(self) -> dict[str, list[str]]:
        return _read_index(self._workspace)

    def write_index(self, index: dict[str, list[str]]) -> None:
        _write_index(self._workspace, index)

    def read_meta(self, relpath: str, version_id: str) -> Optional[dict]:
        return _read_meta(self._workspace, relpath, version_id)

    def legacy_candidates(self) -> list[tuple[float, str, str, list[Path]]]:
        return _legacy_candidates(self._workspace)

    def legacy_versions(self, relpath: str) -> list[dict]:
        return _legacy_versions(self._workspace, relpath)

    # ── 写：三段契约 stage → 目标写 → confirm / discard ─────────────
    def stage(
        self, relpath: str, content: str, *, after_hash: str | None = None
    ) -> dict[str, Any]:
        root = self.root
        root.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        # C1 预检一：损坏/不可读的 index 必须在**目标写之前**显式报错
        # （不得按空索引继续写入——§4 可靠性补充）。
        index = self.read_index()
        version_id = _version_id()
        content_path = self.content_path(relpath, version_id)
        meta_path = self.meta_path(relpath, version_id)
        new_size = len(content.encode("utf-8")) + 256  # .bak + meta 估算

        # C1 预检二：容量上限——假设性裁剪选择（**不实际删除**）：加入本版本
        # 后，若删光所有可裁剪旧版本仍超限 → 在目标写之前报错拒绝（否则目标
        # 会被覆盖而版本无法保留）。删旧可满足时放行，confirm 阶段执行真裁剪。
        candidates: list[tuple[float, str, str, list[Path]]] = [(
            time.time(), _rel_key(relpath), version_id, [content_path, meta_path],
        )]
        for key, versions in index.items():
            for vid in versions:
                cp = self.content_path(key, vid)
                mp = self.meta_path(key, vid)
                if cp.exists() and mp.exists():
                    candidates.append((0.0, _rel_key(f"{key}:{vid}"), vid, [cp, mp]))
        # legacy 平铺备份也占配额且可被 confirm 阶段的 prune 清除，
        # 预检必须把它们算作可裁剪候选，否则容量够用时仍报「超限」并永久拒绝写入。
        candidates.extend(self.legacy_candidates())
        total = sum(p.stat().st_size for p in root.rglob("*")
                    if p.is_file()) + new_size
        _select_for_size(candidates, selected=set(), total=total,
                         protected_version=version_id)  # 超限 → OSError

        meta = {
            "version_id": version_id,
            "relpath": relpath,
            "created_at": time.time(),
            "backup_hash": sha1_text(content),
            "after_hash": after_hash,
            "size": len(content.encode("utf-8")),
        }
        try:
            atomic_write_text(content_path, content)
            atomic_write_json(meta_path, meta)
        except (OSError, ValueError, TypeError):
            try:
                content_path.unlink(missing_ok=True)
            finally:
                meta_path.unlink(missing_ok=True)
            raise
        meta["content_path"] = str(content_path)
        return meta

    def record(
        self, relpath: str, content: str, *, after_hash: str | None = None
    ) -> dict[str, Any]:
        meta = self.stage(relpath, content, after_hash=after_hash)
        self.confirm(relpath, meta["version_id"])
        meta["content_path"] = str(self.content_path(relpath, meta["version_id"]))
        return meta

    def confirm(self, relpath: str, version_id: str) -> None:
        meta = self.read_meta(relpath, version_id)
        if meta is None:
            raise OSError(f"staged version {version_id} missing for {relpath}")
        versions = [v for v in self.read_index().get(relpath, []) if v != version_id]
        versions.insert(0, version_id)  # 最新在前
        index = self.read_index()
        index[relpath] = versions
        try:
            self.write_index(index)
            _prune(self._workspace, relpath, protected_version=version_id)
        except (OSError, ValueError, TypeError) as exc:
            raise OSError(f"could not retain backup: {exc}") from exc

    def discard(self, relpath: str, version_id: str) -> None:
        self.content_path(relpath, version_id).unlink(missing_ok=True)
        self.meta_path(relpath, version_id).unlink(missing_ok=True)

    # ── 读 ─────────────────────────────────────────────────────────
    def list_versions(self, relpath: str) -> list[dict]:
        out: list[dict] = []
        for vid in self.read_index().get(relpath, []):
            meta = self.read_meta(relpath, vid)
            if meta is None:
                raise OSError(f"backup version is incomplete: {relpath} {vid}")
            content_path = self.content_path(relpath, vid)
            if not content_path.exists():
                raise OSError(f"backup version is incomplete: {relpath} {vid}")
            entry = dict(meta)
            entry["content_path"] = str(content_path)
            out.append(entry)
        out.extend(self.legacy_versions(relpath))
        out.sort(key=lambda m: m.get("created_at", 0), reverse=True)
        return out

    def read_version_content(self, version: dict) -> str:
        path = version.get("content_path")
        if not path:
            raise FileNotFoundError("version content path missing")
        content = Path(path).read_text(encoding="utf-8")
        if sha1_text(content) != version.get("backup_hash"):
            raise OSError("backup content hash mismatch")
        return content

    # ── 裁剪 / 清理 ────────────────────────────────────────────────
    def prune(
        self,
        relpath: str | None = None,
        *,
        ttl_days: int = DEFAULT_TTL_DAYS,
        protected_version: str | None = None,
    ) -> int:
        root = self.root
        if not root.exists():
            return 0
        index = self.read_index()
        now = time.time()
        candidates: list[tuple[float, str, str, list[Path]]] = []
        selected: set[tuple[str, str]] = set()
        for key in list(index.keys()):
            versions = index[key]
            for position, vid in enumerate(versions):
                meta = self.read_meta(key, vid)
                content_path = self.content_path(key, vid)
                meta_path = self.meta_path(key, vid)
                if meta is None or not content_path.exists():
                    raise OSError(f"backup version is incomplete: {key} {vid}")
                created = float(meta["created_at"])
                paths = [content_path, meta_path]
                candidates.append((created, key, vid, paths))
                expired = (
                    ttl_days > 0
                    and (now - created) > ttl_days * 86400
                )
                if (relpath is None or key == relpath) and (expired or position >= MAX_VERSIONS_PER_FILE):
                    if vid != protected_version:
                        selected.add((key, vid))
        # 旧布局版本同样受 TTL 约束——此前 prune 只遍历 index，legacy 永不过期。
        legacy_key = f"legacy:{relpath.replace('/', '%2F')}" if relpath is not None else None
        for created, key, vid, paths in self.legacy_candidates():
            candidates.append((created, key, vid, paths))
            expired = ttl_days > 0 and (now - created) > ttl_days * 86400
            if (legacy_key is None or key == legacy_key) and expired and vid != protected_version:
                selected.add((key, vid))
        total = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        _select_for_size(candidates, selected, total, protected_version)
        for key in index:
            index[key] = [vid for vid in index[key] if (key, vid) not in selected]
        self.write_index(index)
        removed = 0
        for _, key, vid, paths in candidates:
            if (key, vid) in selected:
                for path in paths:
                    path.unlink()
                    removed += 1
        return removed

    def prune_for_file(self, relpath: str, *, protected_version: str | None) -> None:
        ttl = EnvConfig.current().get_int("AGENTNODES_EDIT_BACKUP_TTL_DAYS")
        if ttl < 0:
            raise OSError("AGENTNODES_EDIT_BACKUP_TTL_DAYS must be non-negative")
        self.prune(relpath, ttl_days=ttl, protected_version=protected_version)

    def clear(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)


def record_backup(
    workspace: Path,
    relpath: str,
    content: str,
    *,
    after_hash: str | None = None,
) -> dict[str, Any]:
    """两段式记录：stage（写 .bak+meta）→ confirm（纳入 index+裁剪）。

    M3-C1（2026-12-01）：**不建议在有后续目标写的流程里直接用本组合**——
    confirm 先于目标写会留下幻影版本。write/edit/restore 走
    ``stage_backup → 目标写 → confirm_version`` 三段（失败注入见
    tests/test_m3a_tools.py::TestFailureConsistency）。
    """
    return EditBackupStore(workspace).record(relpath, content, after_hash=after_hash)


def stage_backup(
    workspace: Path,
    relpath: str,
    content: str,
    *,
    after_hash: str | None = None,
) -> dict[str, Any]:
    """C1 阶段一：写 .bak + meta（**不更新 index、不裁剪**）。

    失败抛 OSError 并清理半成品。此时尚未产生「版本」——index 未动，
    旧历史完好；目标写失败时调用方 discard_staged 即可，无幻影版本。
    """
    return EditBackupStore(workspace).stage(relpath, content, after_hash=after_hash)


def confirm_version(workspace: Path, relpath: str, version_id: str) -> None:
    """C1 阶段二（成功点）：把 staged 版本纳入 index 并裁剪旧版本。

    失败保留 staged 文件；索引已写入时不撤销，使快照仍可查询。
    抛 OSError——调用方按「写入已生效但版本记录失败」如实返回。
    """
    EditBackupStore(workspace).confirm(relpath, version_id)


def discard_staged(workspace: Path, relpath: str, version_id: str) -> None:
    """丢弃 staged 版本（目标写失败时调用——目标未变，无需保留备份）。"""
    EditBackupStore(workspace).discard(relpath, version_id)


def _read_meta(workspace: Path, relpath: str, version_id: str) -> Optional[dict]:
    """读某版本的元数据（每版本一份文件）。"""
    p = _meta_path(workspace, relpath, version_id)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        isinstance(data, dict)
        and data.get("version_id") == version_id
        and data.get("relpath") == relpath
    ):
        return data
    return None


def _legacy_versions(workspace: Path, relpath: str) -> list[dict]:
    """M3-A 平铺备份（<ts>__<relpath %2F>）→ 版本条目（无 after_hash）。"""
    root = backup_root(workspace)
    if not root.exists():
        return []
    quoted = relpath.replace("/", "%2F")
    out: list[dict] = []
    for p in root.iterdir():
        if not p.is_file() or "__" not in p.name:
            continue
        ts, _, name = p.name.partition("__")
        if name != quoted:
            continue
        if "%2F" in name:
            raise OSError(f"ambiguous legacy backup for {relpath}: {p.name}")
        try:
            content = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        out.append({
            "version_id": ts,
            "relpath": relpath,
            "created_at": p.stat().st_mtime,
            "backup_hash": sha1_text(content),
            "after_hash": None,   # legacy 无写后哈希 → 回退按 force 语义
            "size": len(content.encode("utf-8")),
            "legacy": True,
            "content_path": str(p),
        })
    return out


def list_versions(workspace: Path, relpath: str) -> list[dict]:
    """某文件的版本列表（最新在前；新布局 + legacy 兼容）。"""
    return EditBackupStore(workspace).list_versions(relpath)


def read_version_content(workspace: Path, version: dict) -> str:
    """读某版本的内容。"""
    return EditBackupStore(workspace).read_version_content(version)


def _select_for_size(
    candidates: list[tuple[float, str, str, list[Path]]],
    selected: set[tuple[str, str]],
    total: int,
    protected_version: str | None,
) -> None:
    for _, key, vid, paths in candidates:
        if (key, vid) in selected:
            total -= sum(p.stat().st_size for p in paths)
    for _, key, vid, paths in sorted(candidates):
        if total <= MAX_TOTAL_BYTES:
            break
        if vid == protected_version or (key, vid) in selected:
            continue
        selected.add((key, vid))
        total -= sum(p.stat().st_size for p in paths)
    if total > MAX_TOTAL_BYTES:
        raise OSError("backup storage limit exceeded")


def prune(
    workspace: Path,
    relpath: str | None = None,
    *,
    ttl_days: int = DEFAULT_TTL_DAYS,
    protected_version: str | None = None,
) -> int:
    """惰性清理过期、超量版本；索引先更新，避免指向已删除文件。"""
    return EditBackupStore(workspace).prune(
        relpath, ttl_days=ttl_days, protected_version=protected_version
    )


def _prune(workspace: Path, relpath: str, *, protected_version: str) -> None:
    EditBackupStore(workspace).prune_for_file(relpath, protected_version=protected_version)


def backup_store_path(workspace: Path) -> Path:
    """备份根目录（诊断用）。"""
    return EditBackupStore(workspace).root


def clear_all(workspace: Path) -> None:
    """清空备份目录（测试辅助）。"""
    EditBackupStore(workspace).clear()

