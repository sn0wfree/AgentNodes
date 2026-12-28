"""组合式 ``ConfigHub`` facade —— 三层配置体系的统一入口（S6 施工 · 2026-12-13）。

**为什么有它**：三层参数体系（批 0 盘点快照：platform **103** · agent **39** ·
gene **5**，合计 **147** 项；以 ``tests/baselines/config_layers.json`` 为唯一口径，
见 ``foundation/config/layers.py``）按「配置域 class 化」拆成五个**各有真值源**的域类之后，
剩下的问题是**入口分散**——调用方要记住「哪一域在哪个模块、走哪个类方法」。
facade 把这件事收成一次 import：

.. code-block:: python

    from agentnodes.foundation.config.hub import ConfigHub

    hub = ConfigHub.current()
    hub.env.get_bool("AGENTNODES_COMPACT_KEEP_ALL")
    hub.paths.data_dir()
    hub.llm.provider
    hub.compact.tail_turns
    hub.platform.mailbox.cap

======================  ==========================================  ==========================
域属性                 域类                                       真值源
======================  ==========================================  ==========================
``hub.env``            ``EnvConfig``（``config/settings.py``）       环境变量（ENV_TABLE）
``hub.paths``          ``PathsConfig``（``config/paths.py``）       profile + env
``hub.llm``            ``LLMConfig``（``llm/config.py``）           llm.json 四层合并
``hub.compact``        ``CompactConfig``（``compact_config.py``）   llm.json 的 ``compact`` 段
``hub.platform``       ``PlatformConfig``（``config/config_hub.py``）平台配置文件 + env
======================  ==========================================  ==========================

**import 走完整路径，不在本包 ``__init__.py`` 做 re-export**：R-014 的教训是
re-export 会让 monkeypatch 静默失效（打到包属性上的替身不是被消费方真正引用的
那个符号）。``foundation/config/__init__.py`` 明写「本包不做 re-export」。

## 缓存语义（硬约束）：``llm`` / ``compact`` **不缓存**

``hub.llm`` 每次取用都重新 ``LLMConfig.load()``（重读 llm.json），``hub.compact``
随同一次装载得出。**原因**：admin 端 ``PUT /system/llm`` 写完 llm.json 后，
``GET /system/info`` 必须**立即**读到新值。facade 若把 llm/compact 缓存在单例里，
就是一处明确的「改了配置不生效」回归。facade 的价值是**统一入口**，不是缓存层。

``hub.platform`` 同理**不缓存**（``PlatformConfig.load()`` 每次重读配置层）——
同一条纪律：facade 不持有任何「从盘/从环境读出来的值」。

只有 ``env`` / ``paths`` 走**进程级共享实例**，因为它们的**告警去重状态**
（``EnvConfig`` 的 ``_warned_legacy`` / ``_warned_unknown``）是进程级的：
每次 new 一个实例等于把去重集重置 ⇒ 同一条旧名被反复告警（告警疲劳）。
``PathsConfig`` 无实例状态，与 ``EnvConfig.current()`` 同一范式对齐。

## 三条边界（不要往 facade 里加东西）

1. **``hub.compact`` 是基线，不是生效值。** 行为轴 4 项
   （``PROPOSABLE_COMPACTION_FIELDS``）的真值源在**基因域版本链**（M3 已迁）；
   llm.json 的同名字段读到即告警且**不参与判定**。生效值要 ``task_signature``
   + workspace 才能由装配点（``kernel/agent/loop/core.py::_effective_compact_config``
   消费 ``harness_resolver.assemble()`` 的结果）解析 ⇒ facade 拿不到，
   也**不该假装拿得到**。
2. **facade 不接管预算域。** 旧文档里「ConfigHub 管缺省预算」的说法是早期设计残留：
   仓内**没有**任何「缺省预算提供方」实现，缺省仍是
   ``kernel/orchestration/budget_gate.py`` 的 ``DEFAULT_SESSION_BUDGET`` 常量。
   该常量已按批 0 登记为三层配置盘点的 **Agent 运行层**静态项
   （``static:DEFAULT_SESSION_BUDGET``），本批不开放 env 覆盖；facade 仍不接管预算域；
   （见 ``foundation-param-remaining-work-plan-20261210.md`` §6 Q5）。
3. **facade 不改全仓调用点。** 本轮只提供入口；``LLMConfig.load()``
   （42 处 / 23 文件）与 ``PlatformConfig.load()``（2 处）保持原样——
   切调用点会改掉 monkeypatch 的目标，超出「剩余施工项」范围。

## 与 ``foundation/config/config_hub.py`` 的区别（同名不同义）

本模块的 ``ConfigHub`` = **五域组合入口**（facade）。
``foundation/config/config_hub.py`` 的 ``PlatformConfig`` = **平台域值对象**
（gateway / mailbox 两节 + 装载/校验/指纹）。前者**组合**后者，不替代后者。
旧文档把后者称作「ConfigHub 骨架」，该说法已于 2026-12-13 订正。
"""
from __future__ import annotations

from typing import ClassVar

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.config.config_hub import PlatformConfig
from agentnodes.foundation.config.paths import PathsConfig
from agentnodes.foundation.config.settings import EnvConfig
from agentnodes.foundation.llm.config import LLMConfig


class ConfigHub:
    """五域配置的统一入口（**组合式**，不是继承式）。

    **为什么组合而不是继承**（实测否决，见
    ``docs/design/config-domain-classification-20261208.md`` §3.1）：
    dataclass 继承只认 MRO 首个基类的字段，其余基类字段**静默丢弃**；
    ``__post_init__`` 只跑 MRO 首个 ⇒ 各域校验互相遮蔽；同名字段按 MRO
    静默取第一个。组合则各域是独立属性，**永不撞名**。

    **进程级单例**（:meth:``current``）：与仓内既有范式
    （``EnvConfig.current()`` / ``PathsConfig.current()`` / ``ModelCatalog``）
    一致。facade 自身不持有状态，但单例保证「入口只有一个」，
    且将来 facade 若持有状态（快照 / 告警去重）时不会分裂出第二套语义。

    **不缓存 llm / compact**：见模块 docstring 的「缓存语义」节。
    """

    #: 进程级共享实例（由 :meth:``current`` 懒创建）。
    _current: ClassVar["ConfigHub | None"] = None

    def __init__(self) -> None:
        """新建一个 facade 实例。

        facade **自身不持有任何配置值**——五个域各自按上面的规则取用。
        日常使用请走 :meth:``current``（统一入口）。
        """

    @classmethod
    def current(cls) -> "ConfigHub":
        """进程级共享实例（**唯一推荐入口**）。

        与 ``EnvConfig.current()`` / ``PathsConfig.current()`` 同一范式：
        一次 import class，走共享实例。
        """
        if cls._current is None:
            cls._current = cls()
        return cls._current

    # ── 五域 ────────────────────────────────────────────────────────

    @property
    def env(self) -> EnvConfig:
        """环境变量域（**共享实例**）。

        告警去重状态是进程级的 ⇒ 必须共享同一实例，否则同一条旧名被反复告警。
        读取本身仍在**调用时**读 ``os.environ``，不做实例级快照。
        """
        return EnvConfig.current()

    @property
    def paths(self) -> PathsConfig:
        """路径域（**共享实例**）。

        profile **不绑实例**——每次调用重读 env ⇒ env 改了立刻生效。
        """
        return PathsConfig.current()

    @property
    def llm(self) -> LLMConfig:
        """LLM 域（**不缓存**：每次取用重新 ``LLMConfig.load()``）。

        admin 端 ``PUT /system/llm`` 写完 llm.json 后必须立即生效 ⇒
        这里不做任何缓存；``hub.llm is hub.llm`` 为 False 是**预期行为**。
        """
        return LLMConfig.load()

    @property
    def compact(self) -> CompactConfig:
        """压缩域（**不缓存**：随一次新的 llm 装载得出）。

        这是**基线**（llm.json 的 ``compact`` 段），不是**生效值**：
        行为轴 4 项的真值源在基因域版本链，生效值由装配点解析
        （见模块 docstring 边界 1）。

        llm.json 没有 ``compact`` 段时回落 dataclass 默认值。
        """
        loaded = self.llm.compact_config
        return loaded if loaded is not None else CompactConfig()

    @property
    def platform(self) -> PlatformConfig:
        """宿主/平台域（**不缓存**：每次取用重新 ``PlatformConfig.load()``）。

        走与生产调用点同一条装载路径（配置层 + ``QNODES_<节>__<键>`` 环境层），
        未知键 / 非法值 fail-fast（``ConfigError``）。
        """
        return PlatformConfig.load()


__all__ = ["ConfigHub"]
