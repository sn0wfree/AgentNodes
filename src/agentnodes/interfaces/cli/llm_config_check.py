"""LLM 配置检测：检查用户数据目录（默认 ~/.agentnodes/）是否已配置。

用户可见提示里的路径**由实际解析结果渲染**（见 :func:`display_data_dir` /
:func:`display_data_file`）——不硬编码品牌目录名，否则用户会照着提示去一个
根本没被检查的目录排查。

检测三件事：
1. `llm.json` 是否存在且包含有效 LLM 段
2. 用户数据目录的 `.env` 是否存在且包含 LLM_API_KEY
3. `OPENAI_API_KEY` 环境变量是否设置

返回值：
- bool: 已配置完整（任意一个 layer 有 api_key + provider/model）
- dict: 详细状态信息（供安装脚本展示）
"""

from __future__ import annotations

from pathlib import Path
from typing import TypedDict

from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.utils import io_utils

# 用户数据目录标准配置位置（M9-2：公式单源到 foundation.config.paths；
# 与 onboard.py 一致）。旧常量名保留作测试锚（tests patch 模块属性）。
QUANTNODES_DIR = PathsConfig.current().data_dir()
LLM_JSON_PATH = PathsConfig.current().llm_json_path()
DOTENV_PATH = PathsConfig.current().dotenv_path()


def display_data_dir(path: Path) -> str:
    """把用户数据目录渲染成提示文案里的形态（默认档 = ``~/.agentnodes``）。

    **实现单源在 foundation**（:mod:`agentnodes.foundation.config.paths`）——
    渲染规则要在 L1 的 CLI banner 与 L3 的 gateway 报错两处用，而 L3 不能
    上行引用 L1，所以规则只写一份、放在两层都能向下依赖的 L4。

    规则（见 :func:`paths.display_data_dir`）：点目录 → ``~/`` + 目录名；
    其它名字（``AGENTNODES_DATA_DIR`` 覆盖等）→ 绝对路径。
    """
    return PathsConfig.current().display_data_dir(path)


def display_data_file(path: Path) -> str:
    """把数据目录下的文件渲染成提示文案里的形态（``~/.agentnodes/llm.json``）。

    实现单源在 foundation（:func:`paths.display_data_file`）——理由同
    :func:`display_data_dir`。
    """
    return PathsConfig.current().display_data_file(path)


def default_llm_json_display() -> str:
    """当前 profile 下 ``llm.json`` 的默认路径文案（``~/.agentnodes/llm.json``）。

    **运行时求值**：随 ``AGENTNODES_PROFILE`` / ``AGENTNODES_DATA_DIR`` 变化，
    所以 CLI help 里的默认值不会与实际写入位置漂移。
    """
    return PathsConfig.current().display_llm_json_path()


class LLMConfigStatus(TypedDict):
    """LLM 配置状态。"""
    configured: bool         # 已配置完整（可启动 LLM 调用）
    quantnodes_dir_exists: bool
    llm_json_exists: bool
    llm_json_has_llm_section: bool
    dotenv_exists: bool
    dotenv_has_api_key: bool
    env_var_set: bool        # OPENAI_API_KEY 或 LLM_API_KEY
    api_key_source: str      # "env" | "llm.json" | "dotenv" | "none"
    model: str               # 解析到的模型名（可能为空）
    provider: str            # 解析到的 provider（可能为空）
    model_context_tokens: int | None = None     # 用户覆盖（settings modal 用）
    model_max_output_tokens: int | None = None  # 同上


def _read_llm_json(path: Path) -> dict:
    """读取 llm.json，失败返回空 dict。

    Thin delegate → ``foundation.utils.io_utils.read_json_dict`` (the single
    implementation, shared with ``foundation/llm/config_audit.py`` and
    ``interfaces/cli/onboard.py``).

    **本副本原先少了 isinstance 判定**：llm.json 若是合法 JSON 但**不是对象**
    （如 `[1,2]`），旧实现会原样返回该 list，调用方 `data.get("llm")` 直接
    抛 AttributeError。公共实现统一返回 {} —— 缺失/坏 JSON/非对象三种情况一致。
    See ``docs/design/code-factory-registry-reuse-20261210.md`` §3.
    """
    return io_utils.read_json_dict(path)


def _read_dotenv_api_key(path: Path) -> str:
    """从 .env 文件提取 LLM_API_KEY 或 OPENAI_API_KEY。

    M9-3（批 3c）：解析单源 ``io_utils.read_dotenv``。语义裁决：

    - **按文件行序取第一个匹配 key**（dict 保序，遍历 items() 复刻旧
      实现的行序语义），不按 key 名固定优先级——两个 key 同时在文件里
      时行为与旧实现一致；
    - **引号/空白剥离留在调用方**：io_utils 契约是 values are NOT
      quote-stripped（且 ``=`` 后空白原样保留），所以 ``strip() +
      剥引号`` 在这里补上，不能省略也不重复。
    """
    for key, value in io_utils.read_dotenv(path).items():
        if key in ("LLM_API_KEY", "OPENAI_API_KEY"):
            return value.strip().strip('"').strip("'")
    return ""


def _profile_effective(
    llm_section: dict,
    provider: str,
    model: str,
    effective_api_key: str,
    api_key_source: str,
) -> tuple[str, str, str, str]:
    """Resolve provider/model through the profile layer.

    When llm.json uses the ``profiles``/``active_profile`` structure the
    top-level provider/model may be absent; the effective values come
    from ``LLMConfig.load()``. Falls back to the given top-level values
    on any error.
    """
    try:
        from agentnodes.foundation.llm.config import LLMConfig

        cfg = LLMConfig.load()
        resolved_provider = cfg.provider or ""
        resolved_model = cfg.model or ""
        if resolved_provider not in ("", "auto") and resolved_model not in ("", "unknown"):
            provider = resolved_provider
            model = resolved_model
            if not effective_api_key:
                effective_api_key = cfg.api_key or ""
                if effective_api_key and api_key_source == "none":
                    api_key_source = "config"
    except Exception:  # noqa: BLE001  读不到 llm.json 时保留已解析的 profile 值，不覆盖为未知
        pass
    return provider, model, effective_api_key, api_key_source


def check_llm_config() -> LLMConfigStatus:
    """检测用户数据目录（默认 ``~/.agentnodes/``）的配置状态。

    Returns:
        LLMConfigStatus: 包含所有检测字段。``configured=True`` 表示
        至少有 provider + model + api_key 三件套可用。
    """
    # 1. 文件存在性
    quantnodes_dir_exists = QUANTNODES_DIR.exists()
    llm_json_exists = LLM_JSON_PATH.exists()
    dotenv_exists = DOTENV_PATH.exists()

    # 2. llm.json 解析
    llm_section: dict = {}
    if llm_json_exists:
        data = _read_llm_json(LLM_JSON_PATH)
        section = data.get("llm")
        if isinstance(section, dict):
            llm_section = section

    llm_json_has_llm_section = bool(llm_section)

    # 3. api_key 来源探测（优先级：env var > .env > llm.json）
    env_var_value = (
        EnvConfig.current().get_str("OPENAI_API_KEY")
        or EnvConfig.current().get_str("LLM_API_KEY")
    )
    env_var_set = bool(env_var_value)

    dotenv_api_key = _read_dotenv_api_key(DOTENV_PATH) if dotenv_exists else ""
    dotenv_has_api_key = bool(dotenv_api_key)

    llm_json_api_key = llm_section.get("api_key", "") if llm_json_has_llm_section else ""
    # llm.json 中的 api_key 可能是 "env:LLM_API_KEY" 引用（wizard 写的形式）
    if isinstance(llm_json_api_key, str) and llm_json_api_key.startswith("env:"):
        llm_json_api_key = ""  # 需要 .env 配合才能用

    # 4. 优先级解析
    if env_var_set:
        api_key_source = "env"
        effective_api_key = env_var_value
    elif dotenv_has_api_key:
        api_key_source = "dotenv"
        effective_api_key = dotenv_api_key
    elif llm_json_api_key:
        api_key_source = "llm.json"
        effective_api_key = llm_json_api_key
    else:
        api_key_source = "none"
        effective_api_key = ""

    # 5. provider / model（profile 感知：生效配置优先于顶层字段）
    provider = llm_section.get("provider", "") if llm_section else ""
    model = llm_section.get("model", "") if llm_section else ""
    provider, model, effective_api_key, api_key_source = _profile_effective(
        llm_section, provider, model, effective_api_key, api_key_source,
    )

    # 6. 综合判断
    configured = bool(provider and model and effective_api_key)

    return LLMConfigStatus(
        configured=configured,
        quantnodes_dir_exists=quantnodes_dir_exists,
        llm_json_exists=llm_json_exists,
        llm_json_has_llm_section=llm_json_has_llm_section,
        dotenv_exists=dotenv_exists,
        dotenv_has_api_key=dotenv_has_api_key,
        env_var_set=env_var_set,
        api_key_source=api_key_source,
        model=model or "",
        provider=provider or "",
    )


def get_install_message(status: LLMConfigStatus) -> str:
    """生成安装时的 LLM 配置状态消息（多行）。"""
    lines = []

    if status["configured"]:
        lines.append(f"✓ 已检测到 LLM 配置：{status['provider']} / {status['model']}")
        lines.append(f"  api_key 来源：{status['api_key_source']}")
        lines.append("  → 跳过 LLM 设置步骤")
        return "\n".join(lines)

    # 未配置：提示原因（路径从实际解析结果渲染，不写死品牌目录名）
    if not status["quantnodes_dir_exists"]:
        lines.append(f"✗ {display_data_dir(QUANTNODES_DIR)}/ 目录不存在")
        lines.append("  → 需要运行 init 配置 LLM")
    elif not status["llm_json_has_llm_section"]:
        lines.append(f"✗ {display_data_file(LLM_JSON_PATH)} 缺少 [llm] 段")
        lines.append("  → 需要运行 init 配置 LLM")
    elif not status["env_var_set"] and not status["dotenv_has_api_key"]:
        lines.append("✗ 未找到 API key")
        lines.append("  1. 设置环境变量：export OPENAI_API_KEY=...")
        lines.append("  2. 或运行：agentnodes init")
    return "\n".join(lines)


if __name__ == "__main__":
    # CLI 测试入口
    import json as _json
    print(_json.dumps(check_llm_config(), indent=2, ensure_ascii=False))
