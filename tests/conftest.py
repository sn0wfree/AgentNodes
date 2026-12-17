"""Shared pytest fixtures for CLI tests.

Extracted from duplicated ``_reset_halt`` definitions across 5 test files.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# ── 用户主目录沙箱（必须在任何 agentnodes import 之前）──────────
# 28+ 模块解析 Path.home()，13 个是 import 时求值的模块级常量。conftest 是
# pytest 最早加载的测试模块，这里重定向后整个进程的 home 解析都落沙箱。
sys.path.insert(0, os.path.dirname(__file__))
import _home_sandbox  # noqa: E402

_home_sandbox.apply()

import pytest  # noqa: E402

# ── xdist worker 隔离：halt 状态文件（**必须在 import halt 之前**）────
# **为什么需要**：halt 是**跨进程**设计（一个进程 trip，其它进程靠文件可见）。
# 这对生产是对的，但 xdist 下多个 worker 共用同一个 `~/.agentnodes/halt.json`：
#   - worker A 的 clear_halt() 会删掉 worker B 刚写完的文件
#   - worker B 的 trip 可能被 worker A 的 clear 抹掉
# 实测 `-n 8` 时出现 2 个 halt 测试偶发失败（串行必过）。
# 修法：每个 worker 用**自己的** halt 文件（`PYTEST_XDIST_WORKER` 是 xdist
# 注入的环境变量；串行运行该变量为空，行为不变）。
if os.environ.get("PYTEST_XDIST_WORKER"):
    _worker_halt = Path(__file__).parent / ".halt" / (
        f"halt-{os.environ['PYTEST_XDIST_WORKER']}.json"
    )
    _worker_halt.parent.mkdir(parents=True, exist_ok=True)
    os.environ["AGENTNODES_HALT_PATH"] = str(_worker_halt)

# ── xdist worker 隔离：user DB 每 worker 一份 ──────────────────────
# **为什么需要**：user DB 默认落 ``Path.home()/".agentnodes"`` ⇒ 12 个 worker
# 共写**同一个** sqlite 文件 ⇒ 偶发 ``database is locked``（``UserDB._lock``
# 是**进程内**锁，跨 worker 无效 ⇒ 只能靠**路径**隔离）。
# **只隔离 user DB**：整个沙箱 home 按 worker 分目录实测会让依赖「跨 worker
# 共享 home」的用例失败（6 failed + 3 errors，2026-12-04 复核）⇒ home 共享是
# **被依赖**的，不能拆。
# 手法与 halt 文件同源：按 ``PYTEST_XDIST_WORKER`` 区分；串行时该变量为空
# ⇒ 不装补丁 ⇒ 行为完全不变。
if os.environ.get("PYTEST_XDIST_WORKER"):
    from agentnodes.interfaces.api import user_db as _user_db_mod

    _real_get_user_db = _user_db_mod.get_user_db
    _worker_user_db_dir = _home_sandbox.worker_user_db_dir()

    def _get_user_db_per_worker(workspace_path=None):
        """默认位置改落本 worker 专属目录；显式传 workspace 时行为不变。"""
        if workspace_path is None:
            workspace_path = _worker_user_db_dir
        return _real_get_user_db(workspace_path)

    _user_db_mod.get_user_db = _get_user_db_per_worker

from agentnodes.interfaces.cli.halt import clear_halt  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_halt():
    """Reset HALT before and after every test."""
    clear_halt()
    yield
    clear_halt()


# ── 真实配置金丝雀（阶段 4）───────────────────────────────────────────

_CANARY_DIRS = (
    _home_sandbox.REAL_HOME / ".quantnodes",
    _home_sandbox.REAL_HOME / ".agentnodes",
)


def _snapshot_real_config() -> dict[str, tuple[int, float]]:
    """记录真实配置目录的 文件名→(大小, mtime) 指纹（递归，跳过沙箱自身）。"""
    sandbox_root = _home_sandbox.SANDBOX_HOME
    snapshot: dict[str, tuple[int, float]] = {}
    for root in _CANARY_DIRS:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if path.is_file():
                # xdist worker 继承主进程被 apply() 污染的 USERPROFILE 时，
                # REAL_HOME 会误指向沙箱本身——此时扫描的是沙箱，必须排除，
                # 否则任何写 model_catalog.json 的测试都会误报"绕过沙箱"。
                try:
                    if sandbox_root in path.resolve().parents:
                        continue
                except OSError:
                    continue
                try:
                    stat = path.stat()
                    snapshot[str(path)] = (stat.st_size, stat.st_mtime)
                except OSError:
                    continue
    return snapshot


@pytest.fixture(scope="session", autouse=True)
def _guard_real_config():
    """测试会话不得触碰真实用户配置（金丝雀对账）。

    沙箱重定向（conftest 顶部）是主防线；这是兜底——捕获绕过 home 解析
    的写入（win32 API 直读、绝对路径拼接、时序竞态）。会话结束时目录
    指纹有变化 → 列出被改文件并让会话报错。测试自身产生的临时数据库等
    都在 tmp_path / 沙箱里，不该出现在这里。
    """
    before = _snapshot_real_config()
    yield
    after = _snapshot_real_config()
    changed = sorted(
        str(p) for p, sig in after.items() if before.get(p) != sig
    )
    created = sorted(p for p in after if p not in before)
    if changed or created:
        lines = ["测试会话修改了真实用户配置（home 沙箱被绕过）："]
        if created:
            lines.append(f"  新建: {len(created)} 个文件，如 {created[:3]}")
        if changed:
            lines.append(f"  修改: {len(changed)} 个文件，如 {changed[:3]}")
        raise AssertionError("\n".join(lines))


@pytest.fixture(autouse=True, scope="session")
def _isolate_llm_bridge(tmp_path_factory):
    """Isolate the test session from the host's ``~/.quantnodes/llm.json``.

    Without this, every test that calls ``LLMConfig.load()`` inherits the
    host's real API key (e.g. minimax), causing unintended network calls
    and breaking tests that assume "no API key -> stub mode".

    Implementation: point the existing ``AGENTNODES_LLM_CONFIG`` env
    var (read by ``config._resolve_bridge_path``) at a fixture JSON whose
    ``enabled`` flag is false. ``_load_bridge_dict`` then returns ``{}``,
    so the cascade falls through to code defaults and env vars only.

    Uses a session-scoped ``pytest.MonkeyPatch`` instance (the built-in
    function-scoped ``monkeypatch`` fixture cannot be used here).
    """
    fixture = tmp_path_factory.mktemp("llm_bridge") / "llm.json"
    fixture.write_text('{"llm": {"enabled": false}}')
    mp = pytest.MonkeyPatch()
    mp.setenv("AGENTNODES_LLM_CONFIG", str(fixture))
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def _purge_llm_env(monkeypatch, request):
    """Strip host LLM credentials before every test.

    ``LLMConfig.load()`` calls ``LLMConfig.try_load_dotenv()`` which re-injects keys
    from ``~/.quantnodes/.env`` into ``os.environ`` after a test's own
    ``monkeypatch.delenv`` has cleared them — so the very first ``load()``
    would see a clean env, but the second (e.g. inside ``should_use_real_llm``)
    would see the dotenv-restored ``LLM_API_KEY`` and take the real-LLM path.

    This runs per-test (not session) so it re-cleans right before each test,
    and is order-independent of any test-local monkeypatch calls.

    ``LLMConfig.try_load_dotenv`` is neutralized entirely so ``LLMConfig.load()`` can
    never pull host keys from ``~/.quantnodes/.env`` mid-test (tests that
    genuinely need a key load it explicitly, e.g. ``test_chat_real_llm``).

    **豁免**（2026-11-09）：标了 ``live_llm`` 的测试需要真实 key——它们
    走 ``_home_sandbox`` 的显式 bypass + ``QNODES_LIVE_LLM=1`` 双重 opt-in，
    再被这里清掉就永远拿不到 key（V2 首次运行时踩到）。
    """
    if request.node.get_closest_marker("live_llm"):
        return

    for var in (
        "LLM_API_KEY",
        "OPENAI_API_KEY",
        "NVIDIA_API_KEY",
        "MINIMAX_API_KEY",
        "DEEPSEEK_API_KEY",
        "ZHIPU_API_KEY",
        "QIANFAN_API_KEY",
        "MOONSHOT_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    from agentnodes.foundation.llm.config import LLMConfig

    monkeypatch.setattr(LLMConfig, "try_load_dotenv", staticmethod(lambda: None))


@pytest.fixture(autouse=True)
def _admin_seed_password(monkeypatch):
    """Tests opt in to the known seed password ``admin`` (SEC-4).

    Production seeds a RANDOM admin password on first start (user_db.
    seed_admin_if_empty); without this fixture the 12+ suites that log in
    as admin/admin would break. Declaring it here keeps that dependency
    explicit and host runs unaffected.

    口令常量与子进程夹具共用（_home_sandbox.ADMIN_SEED_PASSWORD）——
    进程内与进程外必须同一个值，否则两边永远对不上。
    """
    monkeypatch.setenv(
        "AGENTNODES_ADMIN_PASSWORD", _home_sandbox.ADMIN_SEED_PASSWORD
    )


@pytest.fixture(scope="session")
def isolated_subprocess_env(tmp_path_factory):
    """独立子进程（server 类夹具）用的 env 覆盖片段。

    返回两个键：

    - USERPROFILE / HOME：子进程**专属 home** ⇒ 用户库
      （Path.home()/".agentnodes"）落在自己的目录里——路径确定，且不与
      测试进程 / 其它 worker 共用同一个 sqlite 文件；
    - AGENTNODES_ADMIN_PASSWORD：已知的 admin 播种口令——生产首启播种
      **随机**口令，子进程不显式拿到这个常量就永远登录不上
      （/api/auth/login 401）。

    两者缺一，「起独立 server 的夹具」就会随机 401（2026-12-05 修的就是
    这个：SSE e2e 4 个用例长期红）。
    """
    home = tmp_path_factory.mktemp("subproc_home")
    env = _home_sandbox.subprocess_home_env(home)
    env["AGENTNODES_ADMIN_PASSWORD"] = _home_sandbox.ADMIN_SEED_PASSWORD
    return env


@pytest.fixture(autouse=True)
def _purge_hypothesis_sqlite_env(monkeypatch):
    """Keep tests in JSON mode unless they explicitly opt into SQLite.

    ``create_app`` sets ``HYPOTHESIS_USE_SQLITE`` (v2 design §14.2 default-on),
    and some test modules call ``create_app()`` at import time — without this,
    every ``HypothesisRegistry()`` would silently switch to the host SQLite DB
    (~/.agentnodes/hypotheses.db) for the rest of the session.
    """
    monkeypatch.delenv("HYPOTHESIS_USE_SQLITE", raising=False)


@pytest.fixture(autouse=True)
def _isolate_gate_flags():
    """Snapshot/restore every ``QNODES_*`` and ``SR_*`` env var per test.

    Stage 4: gate flags (``QNODES_NEW_ENTRY_STUDY``, ``QNODES_RESEARCH_GRAPH``)
    and tunables (``AN_STUDY_MAX_CONCURRENT``, ``AN_STUDY_HEARTBEAT_TIMEOUT``,
    ...) are read at call time by many modules. Tests that set them via
    ``os.environ`` directly and forget to restore leak into later tests — one
    of the documented order-dependent failure sources. ``monkeypatch``
    handles tests that use it; this fixture
    closes the hole for raw ``os.environ`` writes.

    Session defaults (``AN_WORKSPACE_PATH`` etc.) are set by other autouse
    fixtures; this snapshot runs after them so their values are preserved
    and restored, not clobbered.
    """
    import os

    saved = {
        k: v for k, v in os.environ.items()
        if k.startswith(("QNODES_", "SR_"))
    }
    yield
    for k in [k for k in os.environ if k.startswith(("QNODES_", "SR_"))]:
        if k not in saved:
            os.environ.pop(k, None)
    for k, v in saved.items():
        os.environ[k] = v


@pytest.fixture(autouse=True)
def _isolate_workspace_env(tmp_path):
    """Snapshot/restore workspace env vars around every test.

    Guards against tests that mutate ``AN_WORKSPACE_PATH`` /
    ``AN_SESSIONS_DB`` via raw ``os.environ`` and forget to restore them —
    a leaked value redirects every later test's session DB to one shared
    file, producing cascade ``database is locked`` failures (the suite is
    order-sensitive otherwise).

    Also sets ``AGENTNODES_GOAL_DB_PATH`` to a temporary path
    to prevent tests from writing to the production database.
    """
    import os

    saved = {
        k: os.environ.get(k)
        for k in (
            "AGENTNODES_WORKSPACE", "AGENTNODES_SESSION_DB", "HYPOTHESIS_USE_SQLITE",
            "AGENTNODES_STATIC_DIR", "AGENTNODES_GOAL_DB_PATH",
        )
    }

    # Set goal DB to a temporary path to isolate tests from production
    test_goal_db = tmp_path / "test_goals.db"
    os.environ["AGENTNODES_GOAL_DB_PATH"] = str(test_goal_db)

    yield

    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture(autouse=True, scope="session")
def _default_session_workspace(tmp_path_factory):
    """Default ``AN_WORKSPACE_PATH`` to a session temp dir.

    Code paths that fall back to the current working directory (TUI/CLI
    chat flow, memory manager) otherwise write to the repo-root
    ``.quantnodes_agentnodes_session.db``, shared across the whole
    test session — cross-test message pollution produced order-dependent
    failures (e.g. ``test_tui_event_routing`` expecting an empty
    history). Tests that need a specific workspace override it per-test;
    ``_isolate_workspace_env`` restores this default afterwards.
    """
    workspace = tmp_path_factory.mktemp("session_workspace")
    mp = pytest.MonkeyPatch()
    mp.setenv("AGENTNODES_WORKSPACE", str(workspace))
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def _restore_logging_state():
    """Undo process-wide logging side effects of ``create_app()``.

    ``api.app.create_app`` calls ``logging.basicConfig`` and sets the
    ``agentnodes`` namespace level (default INFO), which silently
    filters DEBUG logs for every later test — e.g. projector tests that
    ``assertLogs(level="DEBUG")`` fail only when run after a test that
    built the app.
    """
    import logging

    root = logging.getLogger()
    sr_logger = logging.getLogger("agentnodes")
    saved_root_level = root.level
    saved_sr_level = sr_logger.level
    yield
    root.setLevel(saved_root_level)
    sr_logger.setLevel(saved_sr_level)

    # Reset the main-thread asyncio loop binding. Sync tests that touch
    # asyncio (e.g. sse_buffer push) call ``asyncio.get_event_loop()``,
    # which can return a closed loop left behind by an earlier test;
    # ``asyncio.Event.set()`` then silently fails. Detaching lets
    # get_event_loop() create a fresh loop (pytest-asyncio re-sets its
    # own loop for async tests).
    import asyncio

    try:
        asyncio.set_event_loop(None)
    except Exception:  # noqa: BLE001
        pass


@pytest.fixture(autouse=True)
def _close_session_services():
    """Release process-level singletons holding SQLite connections after
    every test.

    ``chat._session_service_cache`` holds one SessionService per DB path and
    ``MemoryManagerFactory`` keeps a process-singleton SQLiteStore for the
    suite's lifetime. A failed/left-open write transaction on either keeps
    the DB write-locked, so a later test's schema migration
    (``web_session._ensure_schema``) fails with ``database is locked``.
    """
    yield
    import agentnodes.interfaces.api.routers.chat as _chat_mod

    cache = _chat_mod._session_service_cache
    for svc in cache.values():
        store = getattr(svc, "store", None)
        if store is not None:
            try:
                store.close()
            except Exception:
                pass
    cache.clear()

    # Close the process-singleton MemoryManager (its SQLiteStore keeps a
    # connection that may hold an uncommitted transaction).
    from agentnodes.kernel.session.state.memory_manager import MemoryManagerFactory

    try:
        MemoryManagerFactory.reset()
    except Exception:
        pass

    # Stage 4: the Gateway module-level singleton caches mailboxes and the
    # session_key → session_id map. Left in place it carries queued work
    # (and AUTOMATION jobs picked up by scheduler consumers) into later
    # tests — a source of order-dependent failures.
    try:
        from agentnodes.kernel.gateway import reset_gateway

        reset_gateway()
    except Exception:
        pass

    # Drop thread-local session DB connections on the main thread.
    # **2026-11-16 批次 B2**：连接缓存原住 L1 的 web_session_db，现在实现下沉到
    # kernel/session/db.py。此前这里读的是 router 模块的 `_db_thread_local` ——
    # 而 router 的 re-export 清单从未包含它，所以 `getattr` 恒为 None，
    # **这段清理一直不生效**（K4 明令连接必须显式关闭；失效的清理正是
    # WinError-32 flake 的来源）。改指实现模块后它才真正开始工作。
    import agentnodes.kernel.session.db as _db_mod

    tl = getattr(_db_mod, "_db_thread_local", None)
    if tl is not None:
        conns = getattr(tl, "conns", None)
        if conns:
            for conn in conns.values():
                try:
                    conn.close()
                except Exception:
                    pass
            conns.clear()


# Archived dead tests (tests/attic/) must never be collected — they
# reference modules removed in the P4/P8/Phase-A cleanups. See
# tests/attic/README.md.
collect_ignore_glob = ["attic/*"]


# ── Live LLM fixtures（opt-in：QNODES_LIVE_LLM=1 时才可用） ──────────────
# 供 test_llm_live.py / test_react_live.py 使用。这两个文件标记 llm 且
# 自带「未显式开启即 skip」的门，所以这里的绕过逻辑不会影响普通单测。
# bypass 手法与上面的 autouse 隔离相反：恢复真实 llm.json 路径、回填
# ~/.quantnodes/.env 中的 key。

def _host_key_env() -> dict[str, str]:
    """从宿主真实 .env 读 key（新位置优先，旧位置兼容回退）。"""
    env: dict[str, str] = {}
    _real = _home_sandbox.REAL_HOME
    dotenv = None
    for cand in (_real / ".agentnodes" / ".env", _real / ".quantnodes" / ".env"):
        if cand.exists():
            dotenv = cand
            break
    if dotenv is not None:
        for line in dotenv.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            if value.strip():
                env[name.strip()] = value.strip()
    return env


@pytest.fixture(scope="session")
def real_llm_config():
    """真实 LLMConfig（bypass 隔离）。key 不在 → skip。

    豁免主目录沙箱：显式读**真实**宿主配置——live 测试是唯一合法触碰
    宿主配置的场景（``_home_sandbox.restore_real``）。

    **批 D（2026-11-11）**：候选列表与生产链
    （``quantnodes_bridge.CONFIG_PATHS``）保持一致——
    ``config.yaml`` → ``.agentnodes/llm.json`` → ``.quantnodes/llm.json``。
    此前这里只列了两个 llm.json（漏掉 config.yaml 用户），而生产链本身
    又只读第一个（`.quantnodes` 那份根本读不到）——两处都修了。
    """
    if os.environ.get("QNODES_LIVE_LLM") != "1":
        pytest.skip("live LLM is opt-in: set QNODES_LIVE_LLM=1")

    candidates = (
        _home_sandbox.REAL_HOME / ".agentnodes" / "config.yaml",  # 新格式优先
        _home_sandbox.REAL_HOME / ".agentnodes" / "llm.json",     # agentnodes
        _home_sandbox.REAL_HOME / ".quantnodes" / "llm.json",     # quantnodes
    )
    real_json = next((p for p in candidates if p.exists()), None)
    if real_json is None:
        pytest.skip(f"no LLM config at {[str(p) for p in candidates]}")

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(real_json))
    for name, value in _host_key_env().items():
        monkeypatch.setenv(name, value)
    # key 在 llm.json 同级的 .env：dotenv 解析走 Path.home()，指回真实目录
    for var in ("USERPROFILE", "HOME"):
        monkeypatch.setenv(var, str(_home_sandbox.REAL_HOME))

    from agentnodes.foundation.llm import LLMConfig

    cfg = LLMConfig.load()
    if not cfg.api_key:
        monkeypatch.undo()
        pytest.skip("host llm.json/.env 未解析出 api_key")
    yield cfg
    monkeypatch.undo()


@pytest.fixture(scope="session")
def live_client(real_llm_config):
    from agentnodes.foundation.llm import OpenAICompatClient

    return OpenAICompatClient(real_llm_config)


# ── Lane markers (docs/guides/test-marker-lanes-design.md) ──────────────
# Centralized file-name whitelist: every test NOT listed here stays in
# the PR gate (default-safe — missing an entry only makes PRs slower;
# a wrong entry silently drops coverage, so review whitelist changes).
# Markers are registered in pyproject.toml [tool.pytest.ini_options].

_LANE_LLM_FILES = frozenset({
    # real LLM / real network (see doc §3)
    # 2026-11-10：test_chat_real_llm.py 移入 E2E 车道（它驱动真实 uvicorn
    # 子进程 ~90s，与纯 in-process live 套件合跑会互相干扰：实测五套件
    # 连跑时它因端口/HOME 环境竞争随机产生 4 个 error）。
    "test_web_search.py",           # live DDGS queries (skipif HAS_NETWORK)
    "test_llm_live.py",             # opt-in live LLM (QNODES_LIVE_LLM=1)
    "test_fanout_live.py",          # opt-in live fanout multi-subagent
    "test_p51b_live.py",            # opt-in live chat streaming/tools/history
    "test_entry_migration_live.py", # opt-in live gateway/entry migration
    "test_agent_loop_live.py",      # opt-in live agent loop (V2)
})

_LANE_E2E_FILES = frozenset({
    # cross-process / browser / full-stack; only the heavy ones —
    # fast e2e-named files (0.01–0.5s, mock-backed) stay in the PR gate
    # because excluding them buys no time and costs coverage.
    "test_chat_e2e_playwright.py",  # browser-driven
    "test_sse_e2e.py",
    # 2026-11-10：playwright 装进 PYTEST_PI 后这 3 个才真正开始执行
    # （此前一直是收集错误）。都驱动 live uvicorn + 真浏览器，且
    # test_e2e_persist 的 backend_server 会触发前端 npm build —— PR 门
    # 不能承受（3min+/次）。
    "test_e2e_persist.py",          # live uvicorn + browser
    "test_webui_catalog.py",        # browser (visual baseline)
    "test_webui_visual.py",         # browser (visual baseline)
    # 2026-11-10：驱动真实 uvicorn 子进程（~90s/次），属 e2e 而非纯 live。
    "test_chat_real_llm.py",
    # 2026-11-11（阶段 3 批 2）：清理 7 个**幽灵条目**——文件已删但白名单
    # 仍留着（test_goal_e2e / test_study_e2e_api / test_study_e2e_integration /
    # test_integration / test_p3_integration / test_e2e_full_flow /
    # test_webui_e2e_playwright）。幽灵条目不产生标记，但会让白名单失真：
    # 「这个文件为什么没进 e2e 车道」再也查不出答案（文件已经不存在了）。
    # 真正仍存在的 e2e 文件：
    "test_e2e_chat.py",             # live uvicorn
    "test_e2e_comprehensive.py",    # live uvicorn
    "test_webui_e2e.py",            # live uvicorn
})

_LANE_SLOW_FILES = frozenset({
    # **判据**：串行实测 >= 5s（沿用 pyproject 里 `slow` marker 的既有定义
    # ">~5s wall time"）。数据来源 = 2026-12-04 重建的 `.shard-timings.json`
    # （599/599 全覆盖，合计 460.4s；这 21 个文件合计 263.1s = 总额 57.1%）。
    #
    # 2026-12-04（阶段 3 批 2）刷新：旧列表 21 项里 **14 项是幽灵**（文件已删），
    # 且**漏掉了 13 个真正 ≥5s 的重文件**——最重的 `test_m2c_persistence.py`
    # （30.6s）压根没进列表。现在这份是**按数据全量重算**的。
    "test_m2c_persistence.py",            # 30.55s
    "test_graph_engine_fanout_t2.py",      # 28.15s
    "test_sse_e2e.py",                    # 25.72s（同时是 e2e）
    "test_bg_proc.py",                    # 25.05s
    "test_gateway_timeout_and_strict_history.py",  # 15.44s
    "test_minimax_search.py",             # 12.44s
    "test_scripts_arch.py",               # 11.81s
    "test_isolation_pilot.py",            # 11.36s
    "test_llm_retry.py",                  # 10.31s
    "test_dead_params.py",                # 10.08s
    "test_bare_loop_differential.py",     # 10.02s
    "test_workflow_sse_stream.py",        #  8.57s
    "test_tool_retry.py",                 #  8.04s
    "test_workflow_segment_loop.py",      #  8.00s
    "test_loop_engine_equivalence.py",    #  7.77s
    "test_executor_bridge.py",            #  7.56s
    "test_system_api.py",                 #  7.36s
    "test_engine_parity.py",              #  6.61s
    "test_workflow_approval_api.py",      #  6.57s
    "test_isolation_channel.py",          #  6.41s
    "test_shell_tool.py",                 #  5.28s
    #
    # **退出 slow 车道**（本批优化后的实测值，说明优化确实见效）：
    #   test_dead_code_no_imports.py  75.2s -> 0.62s（结果缓存）
    #   test_legacy_audit.py          12.7s -> 1.54s（生产侧预筛 + 复用）
    # 两个都不再 ≥5s ⇒ 回到 PR 门。
    #
    # 历史条目已随文件删除而失效（2026-11-04 减法批次 1 起陆续删除）：
    # test_backtest.py / test_decide_wired.py / test_cli_init.py /
    # test_study_api.py / test_mcp_data_tools.py /
    # test_backtest_metrics_contract.py / test_config_runner_import.py /
    # test_data_readiness.py / test_load_ohlcv.py / test_study_actions.py /
    # test_hypothesis_ops.py / test_swarm_presets_30.py /
    # test_tools_integration.py / test_all_tools.py
    #
    # not listed (covered by other lanes): test_chat_real_llm (llm),
    # test_goal_e2e (e2e). test_integration was retired with the same legacy
    # stack in B4 Step 4-5.
})


def pytest_collection_modifyitems(items):
    """Tag collected tests with their lane (llm / e2e / slow)."""
    from pathlib import Path

    for item in items:
        fname = Path(str(item.fspath)).name
        if fname in _LANE_LLM_FILES:
            item.add_marker(pytest.mark.llm)
        if fname in _LANE_E2E_FILES:
            item.add_marker(pytest.mark.e2e)
        if fname in _LANE_SLOW_FILES:
            item.add_marker(pytest.mark.slow)
