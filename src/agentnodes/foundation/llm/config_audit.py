"""LLM configuration audit — detect and fix common issues.

Detects:
    C1: Plaintext API key in llm.json (should be ``env:VAR`` reference).
    C2: Placeholder ``OPENAI_API_KEY`` in .env (would shadow LLM_API_KEY).
    C3: Missing ``LLM_API_KEY`` in .env when llm.json references it.
    C4: Missing required fields in llm.json (base_url / timeout / max_retries).
        Reports the value that actually takes effect at runtime; the
        auto-fix value is stated separately (the two differ).
    C5: Dead legacy keys in .env (LANGCHAIN_* / TIMEOUT_SECONDS / MAX_RETRIES /
        OPENAI_BASE_URL when provider != openai).
    C6: ``max_tokens`` is below the provider's recommended budget (long
        answers may be truncated at the cap).

Design:
    - Pure functions, no CLI dependencies.
    - Atomic writes (mkstemp + os.replace) + chmod 0600.
    - PROVIDER_DEFAULTS imported from config.py for C4/C6 fallback.
    - LLM_JSON_RUNTIME_DEFAULTS imported from config.py: the runtime
      default C4 reports (so it can never drift from LLMConfig).
"""
from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
from typing import Any, Final, Sequence

from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.llm.config import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_LLM_API_KEY,
    LLM_JSON_RUNTIME_DEFAULTS,
    PROVIDER_DEFAULTS,
)

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────

_PLACEHOLDER_KEYS: frozenset[str] = frozenset({
    "sk-test",
    "sk-placeholder",
    "your-api-key-here",
    "sk-YOUR-KEY",
})

_DEAD_ENV_KEYS: frozenset[str] = frozenset({
    "LANGCHAIN_PROVIDER",
    "LANGCHAIN_MODEL_NAME",
    "TIMEOUT_SECONDS",
    "MAX_RETRIES",
})

# C4 审计的 llm.json 字段。
_REQUIRED_LLM_FIELDS: tuple[str, ...] = ("base_url", "timeout", "max_retries")

# _fix_c4 落盘写入 llm.json 的值（init 向导的建议值）。
#
# 这与「缺该字段时运行时真正生效的默认值」**是两个不同的数**：
# 前者是向导写进文件的显式配置，后者是 LLMConfig 的 dataclass 默认值
# （见 config.LLM_JSON_RUNTIME_DEFAULTS）。此前两者混在同一张表里，
# 导致 C4 报告把向导建议值说成「will default to」—— 与实际生效值矛盾。
#
# base_url 不在此表：它按 provider 从 PROVIDER_DEFAULTS 取（见下）。
_WIZARD_FIELD_VALUES: dict[str, Any] = {
    "timeout": 300,        # init wizard default
    "max_retries": 2,      # init wizard default
}


# ── Dataclass ────────────────────────────────────────────────────────


@dataclasses.dataclass(frozen=True)
class AuditIssue:
    """One detected configuration issue.

    Attributes:
        code:        Short code (C1–C5).
        severity:    "error" | "warn" | "info".
        description: Human-readable explanation.
        fixable:     Whether ``fix_issues`` can automatically resolve this.
        fix_summary: Brief text describing what fix was applied (populated
                     after ``fix_issues`` runs; empty string before).
    """
    code: str
    severity: str          # "error" | "warn" | "info"
    description: str
    fixable: bool
    fix_summary: str = ""  # filled after fix


# ── Detection ────────────────────────────────────────────────────────


def _read_llm_json(path: Path) -> dict[str, Any]:
    """Read llm.json, return ``{"llm": {...}}`` dict or ``{}``.

    Thin delegate → ``foundation.utils.io_utils.read_json_dict`` (the single
    implementation; sibling of ``_read_env`` → ``read_dotenv`` just below).
    ``interfaces/cli/onboard.py`` had a second copy of this logic — both now
    share one implementation
    (see ``docs/design/code-factory-registry-reuse-20261210.md`` §3).
    """
    from agentnodes.foundation.utils.io_utils import read_json_dict

    return read_json_dict(path)


def _read_env(path: Path) -> dict[str, str]:
    """Read .env into ``{KEY: value}`` dict (shared impl; empty kept)."""
    from agentnodes.foundation.utils.io_utils import read_dotenv
    return read_dotenv(path)


def _is_placeholder(value: str) -> bool:
    """Return True if the value looks like a test/placeholder key."""
    v = value.strip()
    if not v:
        return False
    if v in _PLACEHOLDER_KEYS:
        return True
    if len(v) < 20 and v.startswith("sk-"):
        return True  # real keys are always > 50 chars
    return False


# Canonical config locations (core-owned; api/cli/onboard import from here
# rather than the reverse — previously this module imported cli.onboard's
# private constants, forming a core↔cli cycle). M9-2（批 3c）：公式单源到
# foundation.config.paths；旧常量名保留作测试锚。
_QUANTNODES_DIR: Final[Path] = PathsConfig.current().data_dir()
DEFAULT_LLM_JSON_PATH: Final[Path] = PathsConfig.current().llm_json_path()
DEFAULT_DOTENV_PATH: Final[Path] = PathsConfig.current().dotenv_path()


def _key_fingerprint(value: str) -> str:
    """脱敏指纹：sha256 前 12 hex（E2）。

    可对账（同一 key 恒得同一指纹）而不可还原——替代旧版「打印前 8 字符」
    的部分明文暴露（用户红线：显示必须脱敏）。
    """
    import hashlib

    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]


def detect_issues(
    llm_json_path: Path | None = None,
    env_path: Path | None = None,
) -> list[AuditIssue]:
    """Detect configuration issues in llm.json and .env.

    Args:
        llm_json_path: Path to llm.json (default: ``~/.agentnodes/llm.json``
                       — 实际默认档，随 ``AGENTNODES_PROFILE`` 变).
        env_path:      Path to .env (default: ``~/.agentnodes/.env`` — 同上).

    Returns:
        List of ``AuditIssue`` instances (may be empty if config is clean).
    """
    llm_path = llm_json_path or DEFAULT_LLM_JSON_PATH
    env_p = env_path or DEFAULT_DOTENV_PATH

    issues: list[AuditIssue] = []

    llm_data = _read_llm_json(llm_path)
    llm = llm_data.get("llm", {})
    env = _read_env(env_p)

    # ── C1: plaintext api_key in llm.json ──
    if isinstance(llm.get("api_key"), str) and llm["api_key"] and not llm["api_key"].startswith("env:"):
        issues.append(AuditIssue(
            code="C1",
            severity="error",
            description=(
                f"api_key in llm.json is plaintext "
                f"(fingerprint {_key_fingerprint(llm['api_key'])}). "
                "Should be an env:LLM_API_KEY reference."
            ),
            fixable=True,
        ))

    # ── C2: placeholder OPENAI_API_KEY in .env ──
    openai_key = env.get(ENV_API_KEY, "")
    if openai_key and _is_placeholder(openai_key):
        issues.append(AuditIssue(
            code="C2",
            severity="warn",
            description=(
                f"OPENAI_API_KEY in .env is a placeholder ({openai_key[:12]}...). "
                "Will shadow LLM_API_KEY if left in place."
            ),
            fixable=True,
        ))

    # ── C3: missing LLM_API_KEY in .env when llm.json references it ──
    if llm.get("api_key", "").startswith("env:LLM_API_KEY") and not env.get(ENV_LLM_API_KEY):
        issues.append(AuditIssue(
            code="C3",
            severity="error",
            description=(
                "llm.json references env:LLM_API_KEY but LLM_API_KEY is not set in .env."
            ),
            fixable=False,
        ))

    # ── C4: missing required fields in llm.json ──
    #
    # 报告两个数：
    #   · runtime default —— 缺该字段时**运行时真正生效**的值
    #     （单一真源：config.LLM_JSON_RUNTIME_DEFAULTS）
    #   · auto-fix would write —— _fix_c4 会写进 llm.json 的向导建议值
    # 两者不同时并列写明，避免用户误以为「不管它也会取 300/2」。
    for field in _REQUIRED_LLM_FIELDS:
        if field in llm and llm[field] is not None:
            continue
        if field == "base_url":
            # base_url 的生效值取决于 provider（见 config._apply_provider_defaults），
            # provider 未知时无从判断 —— 与既有行为一致，不报。
            provider = llm.get("provider")
            defaults = PROVIDER_DEFAULTS.get(provider, {}) if provider else {}
            runtime_default = defaults.get("base_url")
            fix_value = runtime_default  # provider 回落值 = 修复写入值
        else:
            runtime_default = LLM_JSON_RUNTIME_DEFAULTS.get(field)
            fix_value = _WIZARD_FIELD_VALUES.get(field)
        if runtime_default is None:
            continue
        if fix_value is not None and fix_value != runtime_default:
            detail = (
                f"runtime default {runtime_default!r}; "
                f"auto-fix would write {fix_value!r}"
            )
        else:
            detail = f"runtime default {runtime_default!r}"
        issues.append(AuditIssue(
            code="C4",
            severity="warn",
            description=f"llm.json missing field '{field}' ({detail}).",
            fixable=True,
        ))

    # ── C5: dead legacy keys in .env ──
    dead = [k for k in _DEAD_ENV_KEYS if k in env]
    # Special case: OPENAI_BASE_URL is dead only if provider != openai
    provider = llm.get("provider", "")
    openai_url = env.get(ENV_BASE_URL, "")
    if provider and provider != "openai" and openai_url:
        dead.append(ENV_BASE_URL)
    dead = list(dict.fromkeys(dead))  # dedup preserving order
    if dead:
        issues.append(AuditIssue(
            code="C5",
            severity="info",
            description=f"Legacy/dead keys in .env: {', '.join(dead)}",
            fixable=True,
        ))

    # ── C6: max_tokens below provider recommendation ──
    # Only fires if the user explicitly set a value that's lower than the
    # provider's recommended budget.  We don't flag the default 8192 (which
    # is set by the bridge fallback) because that's already a sane default.
    recommended = PROVIDER_DEFAULTS.get(provider, {}).get("max_tokens")
    user_max_tokens = llm.get("max_tokens")
    if (
        recommended
        and isinstance(user_max_tokens, int)
        and user_max_tokens > 0
        and user_max_tokens < recommended
    ):
        issues.append(AuditIssue(
            code="C6",
            severity="info",
            description=(
                f"max_tokens={user_max_tokens} is below the {provider} "
                f"recommendation ({recommended}).  Long answers may be "
                f"truncated at the cap."
            ),
            fixable=True,
        ))

    return issues


# ── Fix logic ────────────────────────────────────────────────────────


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    """Atomic write JSON file with chmod 0600 (shared impl)."""
    from agentnodes.foundation.utils.io_utils import atomic_write_json
    atomic_write_json(path, data)


def _atomic_write_env(path: Path, lines: dict[str, str]) -> None:
    """Atomic write .env file with chmod 0600 (shared impl).

    Args:
        lines: Ordered dict of key=value pairs. Empty-string values
               are written as ``KEY=`` (empty value, not omitted).
    """
    from agentnodes.foundation.utils.io_utils import atomic_write_env
    atomic_write_env(path, lines)


def _fix_c1(issue, llm, env, state):
    """C1: plaintext key → env:LLM_API_KEY."""
    plaintext = llm.get("api_key", "")
    if plaintext and not plaintext.startswith("env:"):
        env[ENV_LLM_API_KEY] = plaintext
        state["env_changed"] = True
        llm["api_key"] = "env:LLM_API_KEY"
        state["llm_changed"] = True
        return dataclasses.replace(issue, fix_summary="Migrated plaintext key to env:LLM_API_KEY in .env")
    return dataclasses.replace(issue, fix_summary="(skipped: already env:VAR or empty)")


def _fix_c2(issue, llm, env, state):
    """C2: placeholder OPENAI_API_KEY → delete."""
    if ENV_API_KEY in env:
        del env[ENV_API_KEY]
        state["env_changed"] = True
        return dataclasses.replace(issue, fix_summary="Deleted OPENAI_API_KEY from .env")
    return issue


def _fix_c4(issue, llm, env, state):
    """C4: missing required fields → fill with the init wizard's values.

    写入的是**向导建议值**（timeout 300 / max_retries 2），不是运行时
    默认值（60.0 / 3）—— 两者是不同的语义，见 _WIZARD_FIELD_VALUES。
    落盘结果与 init 向导产出的 llm.json 保持一致。
    """
    for field in _REQUIRED_LLM_FIELDS:
        if field not in llm or llm[field] is None:
            if field == "base_url" and llm.get("provider"):
                defaults = PROVIDER_DEFAULTS.get(llm["provider"], {})
                fallback = defaults.get("base_url")
            else:
                fallback = _WIZARD_FIELD_VALUES.get(field)
            if fallback is not None:
                llm[field] = fallback
                state["llm_changed"] = True
    return dataclasses.replace(issue, fix_summary="Filled missing fields with defaults")


def _fix_c5(issue, llm, env, state):
    """C5: dead legacy keys → delete."""
    dead = [k for k in _DEAD_ENV_KEYS if k in env]
    provider = llm.get("provider", "")
    if provider and provider != "openai" and ENV_BASE_URL in env:
        dead.append(ENV_BASE_URL)
    removed = []
    for k in dead:
        if k in env:
            del env[k]
            removed.append(k)
            state["env_changed"] = True
    return dataclasses.replace(issue, fix_summary=f"Deleted: {', '.join(removed)}")


def _fix_c6(issue, llm, env, state):
    """C6: max_tokens below provider recommendation → bump up."""
    provider = llm.get("provider", "")
    recommended = PROVIDER_DEFAULTS.get(provider, {}).get("max_tokens")
    if recommended:
        llm["max_tokens"] = recommended
        state["llm_changed"] = True
        return dataclasses.replace(
            issue,
            fix_summary=f"Set max_tokens to {recommended} (provider recommendation)",
        )
    return issue


_FIX_HANDLERS = {
    "C1": _fix_c1,
    "C2": _fix_c2,
    "C4": _fix_c4,
    "C5": _fix_c5,
    "C6": _fix_c6,
}


def fix_issues(
    issues: Sequence[AuditIssue],
    llm_json_path: Path | None = None,
    env_path: Path | None = None,
) -> list[AuditIssue]:
    """Apply fixes for detected issues. Returns issues with fix_summary filled.

    Args:
        issues:        Output of ``detect_issues()``.
        llm_json_path: Path to llm.json.
        env_path:      Path to .env.

    Returns:
        Updated issues list (same objects, fix_summary filled for applied fixes).
    """
    llm_path = llm_json_path or DEFAULT_LLM_JSON_PATH
    env_p = env_path or DEFAULT_DOTENV_PATH

    llm_data = _read_llm_json(llm_path)
    llm = llm_data.get("llm", {})
    env = _read_env(env_p)
    state = {"llm_changed": False, "env_changed": False}
    updated: list[AuditIssue] = []

    for issue in issues:
        if not issue.fixable:
            updated.append(issue)
            continue
        updated.append(_FIX_HANDLERS[issue.code](issue, llm, env, state))

    # Write changes
    if state["llm_changed"]:
        _atomic_write_json(llm_path, llm_data)
        logger.info("config_audit: updated %s", llm_path)
    if state["env_changed"]:
        _atomic_write_env(env_p, env)
        logger.info("config_audit: updated %s", env_p)

    return updated


# ── Summary formatter ────────────────────────────────────────────────


def format_report(issues: list[AuditIssue], *, use_color: bool = True) -> str:
    """Format issues into a human-readable report string."""
    if not issues:
        return "  No issues found."
    lines = []
    for issue in issues:
        sev = issue.severity.upper()
        if use_color:
            sev_map = {"ERROR": "\033[91m", "WARN": "\033[93m", "INFO": "\033[96m"}
            reset = "\033[0m"
            color = sev_map.get(sev, "")
            sev_str = f"{color}{sev}{reset}"
        else:
            sev_str = sev
        fix = f" -> {issue.fix_summary}" if issue.fix_summary else ""
        lines.append(f"  [{issue.code}] {sev_str}: {issue.description}{fix}")
    return "\n".join(lines)
