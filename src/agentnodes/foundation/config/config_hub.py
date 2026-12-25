"""宿主/平台侧参数域（E1 段：gateway / mailbox 两节）。

**「ConfigHub」一名两义**（2026-12-13 订正）——本模块**不是** facade：

- 本模块装的是**平台域值对象**（``PlatformConfig`` / ``GatewayConfig`` /
  ``MailboxConfig``）+ 装载 / 校验 / 指纹。旧 docstring 把它称作「ConfigHub
  骨架」——那是 2026-10 E1 时期的叫法，**已订正**。
- 另有**同名不同义**的组合式 facade：``agentnodes.foundation.config.hub`` 里的
  ``ConfigHub``（2026-12-13 S6 施工）= 三层配置体系的五域统一入口
  （env / paths / llm / compact / platform）。facade **组合**本模块的
  ``PlatformConfig``，不替代它。

两者同在 foundation（L4），同层，无循环依赖。

**位置**：宿主/平台侧参数域的载体，物理归属 foundation（L4）。
2026-12-07 裁决 5：由 kernel/orchestration 下沉至此（kernel→foundation
是合法向下依赖）。对外公开名仍从 ``agentnodes.kernel.orchestration`` 转出。

依据决策 17（配置中心）与 roadmap 1b：
- 分层装载：代码默认 < 配置文件 < 环境变量
- 启动校验 fail-fast：未知键、错误类型直接拒启
- 脱敏指纹：canonical JSON 的 sha256（本模块两节无敏感项；
  provider/密钥节加入后必须在指纹前剔除，见 SENSITIVE_KEYS）

实现刻意零依赖（不用 pydantic）：两节共 ~10 个字段，手工类型表
比引入依赖更便宜，且 fail-fast 语义可以完全自定义。
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any, ClassVar, Mapping


@dataclass(frozen=True)
class GatewayConfig:
    """Gateway 宿主段。workers 恒为 1（多 worker=多 Gateway，mailbox 分裂）。

    workers 在 `__post_init__` 中强制校验——**结构性钉死**，不是约定：
    任何构造路径（直接构造、文件层、env 层、replace()）传入非 1 值都会
    立即失败。``PlatformConfig`` 的文件/env 层另有前置检查给出更友好的错误信息。
    """

    #: 三层配置归属（批 0）：宿主/平台侧，启动期固定。
    LAYER: ClassVar[str] = "platform"

    workers: int = 1
    auto_resume: bool = False
    grace_seconds: float = 300.0
    no_http: bool = False

    def __post_init__(self) -> None:
        if self.workers != 1:
            raise ValueError(
                f"gateway.workers 必须为 1（得到 {self.workers}）——"
                "多 worker = 多 Gateway = mailbox/状态机分裂"
            )


@dataclass(frozen=True)
class MailboxConfig:
    """mailbox 段：cap / 溢出策略（契约 §5 不变量 9）/ 优先级老化（R2.3）。"""

    #: 三层配置归属（批 0）：宿主/平台侧，启动期固定。
    LAYER: ClassVar[str] = "platform"

    cap: int = 20
    steer_cap: int = 5  # steer 队上限；溢出最旧一条转主队（不丢弃）
    overflow: str = "summarize"  # summarize / old / new（v1 仅 summarize 实装）
    expire_on_poll: bool = True
    aging_s: float = 15.0  # 普通项等待超过此秒数后不再被 interrupt 无限插队；0=禁用


@dataclass(frozen=True)
class PlatformConfig:
    """宿主/平台侧参数域的**值对象 + 唯一入口**（2026-12-08 class 化）。

    **类承载参数与功能**：参数是 ``gateway`` / ``mailbox`` 两节；
    功能是「装载（文件 + env 分层）」「校验」「脱敏指纹」——
    三件事以前是三个模块级函数（``load_platform_config`` /
    ``config_fingerprint``），现在收进类里。

    **为什么这样收**：

    - 写入口唯一（P5：两个可写入口 = 不算中枢化）——
      装载只有 ``PlatformConfig.load()`` 一条路径。
    - 装载与被装载的对象同属一类 ⇒「这个值从哪来」不用跨模块查。
    - 指纹是**实例**的事（依赖本实例的字段），不该是接受外部对象的自由函数。

    旧的两个模块级函数已按 2026-12-08 裁决**彻底删除**（不留转发）。
    """

    #: 三层配置归属（批 0）：宿主/平台侧，启动期固定。
    LAYER: ClassVar[str] = "platform"
    #: 两节容器映射（盘点用；容器字段本身不计项，按叶子字段计 9 项）。
    SECTIONS: ClassVar[dict[str, type]] = {
        "gateway": GatewayConfig,
        "mailbox": MailboxConfig,
    }
    #: 容器字段：只算一次（不展开重复计数），盘点按 SECTIONS 叶子字段计。
    CONTAINER_FIELDS: ClassVar[frozenset[str]] = frozenset({"gateway", "mailbox"})

    gateway: GatewayConfig = field(default_factory=GatewayConfig)
    mailbox: MailboxConfig = field(default_factory=MailboxConfig)

    @classmethod
    def load(
        cls,
        *,
        file_path: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> "PlatformConfig":
        """分层装载：默认 < 文件（yaml/json，按扩展名） < 环境变量（``QNODES_<节>__<键>``）。

        **fail-fast**：未知键、错误类型、非法取值一律抛 ``ConfigError``
        （配错不能静默按默认跑）。
        """
        import yaml

        config = cls()

        if file_path:
            if not os.path.exists(file_path):
                raise ConfigError(f"配置文件不存在: {file_path}")
            with open(file_path, "r", encoding="utf-8") as fh:
                if file_path.endswith((".yaml", ".yml")):
                    raw = yaml.safe_load(fh) or {}
                elif file_path.endswith(".json"):
                    raw = json.load(fh)
                else:
                    raise ConfigError(f"不支持的配置文件格式: {file_path}")
            if not isinstance(raw, dict):
                raise ConfigError("配置文件顶层必须是映射")
            for section_name, section_cls in _SECTIONS.items():
                if section_name in raw:
                    overrides = raw[section_name]
                    if not isinstance(overrides, dict):
                        raise ConfigError(f"{section_name}: 节必须是映射")
                    current = getattr(config, section_name)
                    config = _apply_section(config, section_name, section_cls, current, overrides)

        env_map = env if env is not None else os.environ
        for section_name, section_cls in _SECTIONS.items():
            overrides: dict[str, Any] = {}
            prefix = f"{_ENV_PREFIX}{section_name.upper()}__"
            for env_key, env_val in env_map.items():
                if not env_key.startswith(prefix):
                    continue
                field_name = env_key[len(prefix):].lower()
                overrides[field_name] = env_val
            if overrides:
                current = getattr(config, section_name)
                config = _apply_section(config, section_name, section_cls, current, overrides)

        return _finalize(config)

    def fingerprint(self) -> str:
        """脱敏指纹：canonical JSON（排序键）的 sha256（16 位）。进事件流用于审计与对账。

        指纹前剔除 ``SENSITIVE_KEYS``（本模块两节无敏感项；
        provider/密钥节加入后机制已在）。
        """
        payload = asdict(self)
        for key in SENSITIVE_KEYS:
            payload.pop(key, None)
        canonical = json.dumps(payload, sort_keys=True, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


# 指纹前必须剔除的键（本骨架两节暂无；provider 密钥节加入时登记于此）
SENSITIVE_KEYS: frozenset[str] = frozenset()

_SECTIONS: dict[str, type] = PlatformConfig.SECTIONS
_ENV_PREFIX = "QNODES_"


#: 配置装载/校验失败 —— 复用 `foundation.errors.ConfigError`（2026-12-10 收敛；本模块此前自立的同名类已删）。
from agentnodes.foundation.errors import ConfigError


def _coerce(value: Any, target_type: type, where: str) -> Any:
    """类型收敛。env 层的值恒为 str，按目标类型转换；转换失败 fail-fast。"""
    if target_type is bool:
        return _coerce_bool(value, where)
    if target_type is int:
        return _coerce_int(value, where)
    if target_type is float:
        return _coerce_float(value, where)
    if target_type is str:
        return _coerce_str(value, where)
    raise ConfigError(f"{where}: 不支持的类型 {target_type}")


def _coerce_bool(value: Any, where: str) -> bool:
    """bool 收敛：env 文本按 true/1/yes/on ↔ false/0/no/off 解析，或原生 bool。"""
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "yes", "on"):
            return True
        if lowered in ("false", "0", "no", "off"):
            return False
        raise ConfigError(f"{where}: 无法把 {value!r} 读成 bool")
    if isinstance(value, bool):
        return value
    raise ConfigError(f"{where}: 需要 bool，得到 {value!r}")


def _coerce_int(value: Any, where: str) -> int:
    """int 收敛：env 文本按十进制解析；bool 不算 int（fail-fast）。"""
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError as exc:
            raise ConfigError(f"{where}: 无法把 {value!r} 读成 int") from exc
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where}: 需要 int，得到 {value!r}")
    return value


def _coerce_float(value: Any, where: str) -> float:
    """float 收敛：env 文本按浮点解析；bool 不算 float（fail-fast）。"""
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError as exc:
            raise ConfigError(f"{where}: 无法把 {value!r} 读成 float") from exc
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}: 需要 float，得到 {value!r}")
    return float(value)


def _coerce_str(value: Any, where: str) -> str:
    """str 收敛：只接受 str（**不 strip**，原样返回）。"""
    if not isinstance(value, str):
        raise ConfigError(f"{where}: 需要 str，得到 {value!r}")
    return value


def _apply_section(
    config: PlatformConfig, section_name: str, section_cls: type,
    current: Any, overrides: Mapping[str, Any],
) -> PlatformConfig:
    known = {f.name for f in fields(section_cls)}
    for key in overrides:
        if key not in known:
            raise ConfigError(f"{section_name}: 未知配置键 {key!r}")
        if section_name == "gateway" and key == "workers":
            raise ConfigError("gateway.workers 不可配置（恒为 1）")
    coerced = {
        key: _coerce(val, type(getattr(current, key)), f"{section_name}.{key}")
        for key, val in overrides.items()
    }
    new_section = replace(current, **coerced)
    return replace(config, **{section_name: new_section})


def _finalize(config: PlatformConfig) -> PlatformConfig:
    if config.gateway.workers != 1:
        raise ConfigError("gateway.workers 恒为 1（分库与 mailbox 的单写者前提）")
    if config.mailbox.overflow not in ("summarize", "old", "new"):
        raise ConfigError(f"mailbox.overflow 非法: {config.mailbox.overflow!r}")
    if config.mailbox.cap < 2:
        raise ConfigError("mailbox.cap 必须 >= 2（摘要合并按两条一组，cap<2 无法收缩）")
    if config.mailbox.aging_s < 0:
        raise ConfigError("mailbox.aging_s 必须 >= 0（0 = 禁用老化）")
    return config

