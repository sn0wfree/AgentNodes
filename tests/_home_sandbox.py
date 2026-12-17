"""用户主目录沙箱（阶段 4 测试隔离）。

问题（实测）：28+ 个模块解析 ``Path.home()``——其中 13 个是 **import 时求值**
的模块级常量（memory_manager.DEFAULT_DB_PATH、memory/fts5.MEMORY_FTS5_DB、
quantnodes_bridge.CONFIG_PATH 等）。任何只重定向 ``HOME`` 的测试在 Windows 上
都拦不住 ``Path.home()``（它读 ``USERPROFILE``/``HOMEDRIVE+HOMEPATH``）——
曾有一个测试长期覆写宿主的 ``~/.quantnodes/jwt_secret``。

方案：conftest **顶部**（任何 agentnodes 模块 import 之前）调用
``apply()``，把整个进程的 home 解析指向会话沙箱。import 时常量、运行时
解析、env 直读三条路全部落在沙箱。

需要真实 home 的测试（live 套件读宿主 llm.json/.env）用 ``restore_real()``
显式豁免——豁免是显式动作，而不是默认。
"""
from __future__ import annotations

import os
from pathlib import Path

# 真实主目录：必须在重定向之前记录。
#
# **xdist 陷阱（2026-11-10 实测）**：``REAL_HOME`` 是模块级常量，在 import
# 时求值。串行跑没问题（conftest 先 import 再 apply），但 xdist 下主进程
# conftest 已经 ``apply()`` 过——``USERPROFILE``/``HOME`` 都指向沙箱，worker
# 进程继承这套 env 后再 import 本模块，``REAL_HOME`` 就被冻成**沙箱路径**。
# 于是 live 测试在 ``-n 8`` 下拿不到宿主 key（报 "API key not configured"），
# 单跑却是好的。
#
# 修法：真实 home 在 intt 时就写进一个专用 env var（``_REAL_HOME_ENV``），
# 该值随进程继承传下去；后来者优先读它。
_REAL_HOME_ENV = "AGENTNODES_TEST_REAL_HOME"


def _resolve_real_home() -> Path:
    """真实 home：优先用已记录的 env（跨 xdist worker 传递），否则推断。"""
    recorded = os.environ.get(_REAL_HOME_ENV)
    if recorded:
        return Path(recorded)
    inferred = Path(
        os.environ.get("USERPROFILE") or os.environ.get("HOME") or Path.home()
    )
    # 首次推断时记下来，供后续进程/worker 使用。
    os.environ[_REAL_HOME_ENV] = str(inferred)
    return inferred


REAL_HOME = _resolve_real_home()

SANDBOX_HOME = Path(__file__).resolve().parent / "_user_home_sandbox"

# env 变量名：Windows Path.home() 读 USERPROFILE（3.8+ 不再看 HOME），
# POSIX 读 HOME；另有代码直读 HOME（model_catalog）。
_HOME_VARS = ("USERPROFILE", "HOME")

#: 测试统一使用的 admin 播种口令（SEC-4 的「已知口令」opt-in）。
#:
#: 生产首启播种的是**随机** admin 口令（user_db.seed_admin_if_empty），
#: 只有显式设置 AGENTNODES_ADMIN_PASSWORD 才是已知值。测试进程内由
#: conftest 的 _admin_seed_password 用 monkeypatch 注入；**子进程**拿不到
#: monkeypatch，必须在 env 里显式带上——两处共用同一常量，避免口径漂移
#: （2026-12-05：tests/test_sse_e2e.py 长期 401 就是漂移的后果）。
ADMIN_SEED_PASSWORD = "admin"


def apply() -> None:
    """进程级重定向（幂等）。必须在任何 agentnodes import 之前调用。"""
    SANDBOX_HOME.mkdir(parents=True, exist_ok=True)
    for var in _HOME_VARS:
        os.environ[var] = str(SANDBOX_HOME)


def subprocess_home_env(home: Path) -> dict[str, str]:
    """子进程专属 home 的 env 覆盖片段（USERPROFILE + HOME）。

    **为什么需要**：user_db.get_user_db() 的默认位置是
    Path.home()/".agentnodes" ⇒ 子进程若沿用测试进程的沙箱 home，就与
    测试进程**共用同一个 sqlite 用户库**：

    - 已存在的 admin（可能是随机口令播种的）会让 admin/admin 稳定 401；
    - xdist 下多个 worker 的子进程抢同一个文件（database is locked）。

    给子进程一个专属 home ⇒ 用户库路径确定（该 home 下新建）、口令确定
    （配合 AGENTNODES_ADMIN_PASSWORD），且不与任何其它进程共享。

    Windows 上 Path.home() 读 USERPROFILE（3.8+ 不再看 HOME），
    两个都设 ⇒ POSIX 侧同样成立。
    """
    return {"USERPROFILE": str(home), "HOME": str(home)}


def restore_real(env: dict[str, str | None]) -> None:
    """在 env dict 里把 home 变量恢复为真实值（供 live 夹具豁免用）。

    用法（live fixture 内）::

        mp = pytest.MonkeyPatch()
        restore_real(mp.__dict__ ...)  # 或手工：
        for k, v in real_home_env().items():
            if v is None:
                monkeypatch.delenv(k, raising=False)
            else:
                monkeypatch.setenv(k, v)
    """
    for var in _HOME_VARS:
        env[var] = str(REAL_HOME)


#: xdist worker 专属的 user DB 目录名（放在沙箱内 ⇒ 已被 .gitignore 覆盖）。
_USER_DB_DIRNAME = "_userdb"


def worker_user_db_dir() -> Path:
    """xdist worker 专属的 user DB 目录（**每 worker 一份**）。

    **为什么需要**（2026-12-04）：``get_user_db()`` 的默认位置是
    ``Path.home()/".agentnodes"`` ⇒ xdist 下 12 个 worker 共写**同一个**
    sqlite 文件 ⇒ 本地并行全量偶发 ``sqlite3.OperationalError: database is
    locked``（实测同一提交树 ``-n 12`` 连跑 3 次 1 红 2 绿，7 项全在
    ``test_security_hardening.py::TestSessionIDOR``）。``UserDB._lock`` 是
    **进程内**的 ``threading.Lock``，跨 worker 无效 ⇒ 只能靠**路径**隔离。

    **只隔离 user DB，整个 home 仍共享**：把整个沙箱 home 按 worker 分目录
    实测会让依赖「跨 worker 共享 home」的用例失败（6 failed + 3 errors，
    2026-12-04 复核）⇒ 共享 home 是**被依赖**的，不能拆。
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")
    if not worker:
        return SANDBOX_HOME / ".agentnodes"
    return SANDBOX_HOME / _USER_DB_DIRNAME / worker


def sandboxed() -> bool:
    """当前进程 home 是否已指向沙箱。"""
    return os.environ.get("USERPROFILE") == str(SANDBOX_HOME)
