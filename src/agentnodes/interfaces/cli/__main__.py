"""Top-level entry-point for the QuantNodes-Research CLI.

Invocation matrix (mirrors vibe-trading):

================================  ============================================
``agentnodes`` (TTY)       Full-screen Textual TUI (Commit 2+).
``agentnodes`` (non-TTY)   argparse help printed + exit 0.
``agentnodes --banner``    legacy prompt_toolkit REPL.
``agentnodes --repl``      legacy prompt_toolkit REPL.
``agentnodes <subcmd>``    legacy argparse dispatcher.
``agentnodes resume <id>``  legacy REPL with that session loaded
                                    (currently a no-op stub; Commit 5).
================================  ============================================

TTY guard
---------
When the invocation qualifies for TUI but ``sys.stdin.isatty()`` or
``sys.stdout.isatty()`` is False (piped invocation, CI runner, etc.) we
deliberately fall through to ``cli.main``'s argparse help so we don't
hang waiting for a TTY.

The legacy ``cli.main`` argparse path remains authoritative for every
non-bare invocation: ``status``, ``autoresearch``, ``goal``,
``hypothesis``, ``validate``, ``export``, ``mcp``, ``api``, ``webui``,
etc. — all 19 subcommands the v0.4.0 release ships with.

Test injection
--------------
``_is_interactive_invocation`` accepts an optional ``is_tty`` callable.
Tests pass a deterministic stub rather than relying on monkeypatched
``sys.stdin``/``sys.stdout`` (which conflict with pytest's own capture).
"""
from __future__ import annotations

import sys
from typing import Any, Callable, Sequence

# 冷启动（2026-12-24）：三符号懒解析——子命令/非 TTY 路径不加载 cli.main /
# interactive.main / tui.app（textual + rich）。旧 import 形态与 mock.patch.object
# 仍可用：__getattr__ 把结果缓存回 globals，_resolve 走模块属性查找（补丁优先）。
_LAZY_ENTRY_ATTRS: dict[str, tuple[str, str]] = {
    "_cli_main": ("agentnodes.interfaces.cli", "main"),
    "_interactive_main": ("agentnodes.interfaces.cli.interactive.main", "main"),
    "ResearchApp": ("agentnodes.interfaces.cli.tui.app", "ResearchApp"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_ENTRY_ATTRS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module = importlib.import_module(target[0])
    value = getattr(module, target[1])
    globals()[name] = value
    return value


def _resolve(name: str) -> Any:
    """Resolve a lazy entry attribute; mock.patch.object(entry, name) still wins."""
    return getattr(sys.modules[__name__], name)

# Flags understood by the REPL entry point only. Anything outside this
# set (subcommands, --help, --llm-list-profiles, ...) falls through to
# argparse.
_REPL_ONLY_FLAGS: frozenset[str] = frozenset({"--banner", "--repl"})

# Flags the TUI entry-point recognises. Anything outside this set at a
# bare invocation is forwarded to argparse.
_TUI_ONLY_FLAGS: frozenset[str] = frozenset({"--banner"})


def _default_is_tty() -> bool:
    """Default TTY probe — both streams must be real TTYs."""
    return bool(sys.stdin.isatty() and sys.stdout.isatty())


def _is_interactive_invocation(
    argv: Sequence[str],
    *,
    is_tty: Callable[[], bool] = _default_is_tty,
) -> bool:
    """Return ``True`` iff this argv routes to the interactive surface.

    Interactive entry requires:

    * No subcommand (empty argv or every token is a recognised flag).
    * TTY for both stdin and stdout (a piped invocation would hang
      waiting for a TTY). Tests pass an ``is_tty`` stub to bypass the
      real ``sys.stdin`` / ``sys.stdout`` probe.

    Args:
        argv: The argument list passed to :func:`main`, *excluding*
            ``sys.argv[0]``.
        is_tty: Callable returning ``True`` iff the runtime has TTY I/O.
            Defaults to the ``sys.stdin``/``sys.stdout`` probe.

    Returns:
        ``True`` iff the caller should drive the interactive surface.
    """
    if not is_tty():
        return False

    if not argv:
        return True
    if argv[0].startswith("-"):
        if argv[0] in _REPL_ONLY_FLAGS or argv[0] in _TUI_ONLY_FLAGS:
            return True
        return False
    return False


def _build_llm_client():
    """Build an OpenAICompatClient from the resolved LLMConfig.

    Returns ``(client, model_name)``. Either can be None (e.g. in
    test/CI environment with no api_key, or when config load fails).
    Callers that don't need the model name should use ``[0]`` only.
    """
    try:
        # M9-4（批 3c）：dotenv 加载单点 reload_user_dotenv（override=True
        # 语义=向导写盘后立即让密钥可见，见其 docstring）。
        from agentnodes.interfaces.cli.commands.llm import reload_user_dotenv

        reload_user_dotenv()
    except Exception:  # noqa: BLE001  dotenv 重载可选：失败用已有环境变量继续，不阻断 CLI 启动
        pass
    try:
        from agentnodes.foundation.llm.config import LLMConfig
        from agentnodes.foundation.llm.openai_client import OpenAICompatClient
        cfg = LLMConfig.load()
        if not cfg.api_key:
            return None, cfg.model or "unknown"
        return OpenAICompatClient(cfg), cfg.model or "unknown"
    except Exception:  # noqa: BLE001  构建 LLM 客户端失败降级为「无可用 LLM」提示返回，不让 CLI 启动崩
        return None, "unknown"


def _wants_legacy_repl(argv: Sequence[str]) -> bool:
    """``--repl`` and ``--banner`` (legacy REPL) opt out of TUI."""
    return bool(argv) and argv[0] in _REPL_ONLY_FLAGS


def main(
    argv: Sequence[str] | None = None,
    *,
    is_tty: Callable[[], bool] = _default_is_tty,
) -> int:
    """Top-level entry: bare / flag-only → TUI or REPL, else argparse.

    Dispatch table:

    * TTY + bare → Textual TUI (``ResearchApp().run()``).
    * TTY + ``--repl`` → legacy prompt_toolkit REPL.
    * TTY + ``--banner`` → legacy prompt_toolkit REPL with banner
      pre-rendered (alias kept for back-compat with v0.3.x).
    * non-TTY → delegate to argparse.
    * subcommand / unknown flag → delegate to argparse.

    First-launch onboarding (v0.5.0):

    When ``raw_argv`` qualifies for an interactive surface (bare or one
    of the recognised REPL/TUI flags) and no ``.env`` candidate exists
    at any of the three locations, the credentials wizard runs before
    the surface launches. The wizard mirrors
    ``vibe-trading/cli/main.py:268 _maybe_run_onboarding``.

    Args:
        argv: The argument list (defaults to ``sys.argv[1:]``).
        is_tty: Test-injection hook; defaults to a real TTY probe.

    Returns:
        Process exit code.
    """
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # 日志统一入口（docs/guides/logging-unified-entry-design-20261102.md §4.1）：
    # CLI 是严格开关语义——AGENTNODES_LOG_JSON / AGENTNODES_LOG_FILE 任一设置才装配
    # stderr handler（trace 过滤 + 对应格式）；默认（未设）完全不装配，
    # 与 TUI/界面输出（print/rich 走 stdout）互不干扰，逐字节同从前。
    try:
        from agentnodes.foundation.observability import configure_logging

        configure_logging("cli")
    except Exception:  # noqa: BLE001 — 日志装配失败不能阻断 CLI
        pass

    # W10-3 (2026-11-04): fill the L4 DataStore slot before any agent loop
    # runs. AgentLoop reads the slot rather than importing
    # ``apps.data_store_registry`` (a L3 → L2 upward import). Best-effort:
    # a DB that cannot open must not prevent every other subcommand from
    # running — the loop warns once and passes ``data_store=None``.
    try:
        from agentnodes.apps.data_store_registry import get_store
        from agentnodes.foundation.storage import register_default_data_store

        register_default_data_store(get_store())
    except Exception:  # noqa: BLE001  数据存储初始化探测失败静默：存储后端状态不同只影响显示，不阻断 CLI 启动
        pass

    # First-launch onboarding (v0.5.0). Mirrors vibe-trading's
    # _maybe_run_onboarding: if no .env exists and we are routing to an
    # interactive surface, run the 5-step wizard before the TUI/REPL.
    _interactive_dispatch = (
        _is_interactive_invocation(raw_argv, is_tty=is_tty)
        or _wants_legacy_repl(raw_argv)
    )
    if _interactive_dispatch:
        from agentnodes.interfaces.cli._auto_onboard import _maybe_run_onboarding
        from agentnodes.interfaces.cli.theme import get_console
        if not _maybe_run_onboarding(get_console()):
            return 0  # user cancelled wizard cleanly

    # TUI dispatch (preferred) — full-screen interactive.
    if _is_interactive_invocation(
        raw_argv, is_tty=is_tty
    ) and not _wants_legacy_repl(raw_argv):
        try:
            llm_client, model_name = _build_llm_client()
            app = _resolve("ResearchApp")(
                model=model_name or "unknown",
                llm_client=llm_client,
            )
            return app.run() or 0
        except SystemExit as exc:
            return int(exc.code or 0)
        except Exception as exc:  # noqa: BLE001  启动 TUI 失败打印原因并回落 legacy REPL：TUI 起不来不能阻断 CLI 使用
            print(f"TUI failed: {exc}\nFalling back to legacy REPL.")
            return _resolve("_interactive_main")(raw_argv)

    # Legacy REPL dispatch (opt-in).
    if raw_argv and raw_argv[0] in _REPL_ONLY_FLAGS:
        return _resolve("_interactive_main")(raw_argv)

    # Subcommand / non-TTY: argparse CLI path.
    return _run_argparse(raw_argv)


def _run_argparse(argv: Sequence[str]) -> int:
    """Run the legacy argparse dispatcher in :func:`agentnodes.interfaces.cli.main`.

    Stubs ``sys.argv`` so the legacy :func:`cli.main` (which uses
    ``argparse.ArgumentParser.parse_args()`` with the default ``sys.argv``
    binding) sees our ``argv`` instead of the real process argv.
    """
    original_argv = sys.argv
    sys.argv = [original_argv[0], *argv] if argv else [original_argv[0]]
    try:
        try:
            return int(_resolve("_cli_main")())
        except SystemExit as exc:
            return int(exc.code or 0)
    finally:
        sys.argv = original_argv


if __name__ == "__main__":
    sys.exit(main())
