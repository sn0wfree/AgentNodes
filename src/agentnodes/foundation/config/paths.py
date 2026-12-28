"""默认数据路径的唯一来源（L4），支持品牌 profile 切换。

**为什么需要这个模块**（2026-11-09 路径统一）：

批次 9（2026-11-05）做过一次 ``~/.quantnodes`` → ``~/.agentnodes`` 的迁移，
但只覆盖了**主数据目录**。实测仍有 8 处在用旧品牌，而且分散在
``apps/goal`` / ``interfaces/cli`` / ``foundation/llm`` / ``kernel/gateway``
各处——其中 ``slash_goal.py`` 还把 ``workflow_config.py`` 的路径
**复制了一份**，典型的「改一处漏一处」结构。

**profile 而不是硬编码 brand**：用户明确指出「未来这个项目将会被
quantnodes 使用」。所以 brand 必须是可切换的：

- ``agentnodes``（默认）→ ``~/.agentnodes`` + ``.agentnodes_session.db``
- ``quantnodes``（显式指定）→ ``~/.quantnodes`` + 历史文件名

切换：``AN_DATA_PROFILE=quantnodes``（历史名，仍生效——见
``settings.LEGACY_LIVE_ENVS``）。**默认永远是 agentnodes**——满足
「默认使用 .agentnodes」。

**批 C（2026-11-11）勘误**：本 docstring 曾写"或 CLI ``--data-profile``"，
但 CLI 里从来没有这个 flag（实测 0 处）——删掉不存在的提法。
真要加 profile flag 是新功能，另立批。

**HTTP 无关、零外部依赖**：只 import stdlib，任何层都能用。

## 批次 4 · class 化（2026-12-11）

本模块原先是 **10 个模块级纯函数** + 模块级常量的**函数式**路径层。
批次 4 把路径推导收敛成 ``PathsConfig`` 类（规格：`docs/design/config-domain-classification-20261208.md`
§2 批次 4；施工计划：`docs/design/foundation-param-remaining-work-plan-20261210.md` §2.5）。

| 原形态 | 现形态 |
|---|---|
| ``模块级函数 ``data_dir()`` | ``PathsConfig.current().data_dir()`` |
| ``模块级函数 ``active_profile()`` | ``PathsConfig.current().active_profile()`` |
| 模块级 ``data_dir`` 等 10 个纯函数 | **彻底删除**（实例方法，不留转发壳——写入口唯一） |

**唯一推荐入口是共享实例** ``PathsConfig.current()``（进程级单例，对齐
``EnvConfig.current()`` / ``ModelCatalog`` 既有范式）。

**读取语义零变化**：每个方法仍在**调用时**读 env / 解析 profile，
不做实例级快照 ⇒ 实例可长期持有（env 改了立刻生效）。

**常量留模块级**：``PROFILES`` / ``DEFAULT_PROFILE`` / ``PROFILE_ENV`` /
``PROFILE_ENV_LEGACY`` / ``LEGACY_DIRS`` 是**数据快照与规则锚点**，不是功能——
R-005 规则文本钉的是「从 ``foundation/config/paths.py::PROFILES`` 取」，
``check_path_literals.py`` 的旧品牌字面量豁免名单也只认这一个文件。
搬进类会让规则文本与门禁豁免名单同时漂移（施工计划 §4.3 K5 的裁决：
常量留模块级）。批次 3 的 ``PROVIDER_DEFAULTS`` 同款处理。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

__all__ = [
    "DEFAULT_PROFILE",
    "LEGACY_DIRS",
    "PROFILES",
    "PROFILE_ENV",
    "PROFILE_ENV_LEGACY",
    "DataProfile",
    "PathsConfig",
]


@dataclass(frozen=True)
class DataProfile:
    """一套命名约定（home 目录名 + 会话库文件名）。

    Attributes:
        name: profile 标识（``agentnodes`` / ``quantnodes``）。
        home_dir_name: home 下的目录名（含前导点）。
        session_db_name: 会话库文件名（含前导点）。
    """

    name: str
    home_dir_name: str
    session_db_name: str


PROFILES: dict[str, DataProfile] = {
    # 默认：本项目自己的品牌
    "agentnodes": DataProfile(
        name="agentnodes",
        home_dir_name=".agentnodes",
        session_db_name=".agentnodes_session.db",
    ),
    # 未来 quantnodes 集成用：完整保留历史命名，零行为变化
    "quantnodes": DataProfile(
        name="quantnodes",
        home_dir_name=".quantnodes",
        session_db_name=".quantnodes_agentnodes_session.db",
    ),
}

DEFAULT_PROFILE = "agentnodes"

#: 迁移来源（**只读**；``ensure_data_dir`` 会在首次使用时做一次性 copytree）。
#: 硬切换后这些目录不再被读取，仅作为历史数据的备份保留。
LEGACY_DIRS: tuple[Path, ...] = (
    Path.home() / ".quantnodes",
    Path.home() / ".quantnodes-research",
)

#: 选择 profile 的环境变量名（规范名）。
PROFILE_ENV = "AGENTNODES_PROFILE"
#: 旧名（批次 B' 前），**仍然生效**——它决定的是"用户数据落在哪"，
#: 不是"配置改名兼容"。见 ``settings.LEGACY_LIVE_ENVS``。
PROFILE_ENV_LEGACY = "AN_DATA_PROFILE"


class PathsConfig:
    """路径配置域：profile 解析 + 全部路径推导。

    **唯一推荐入口是共享实例** ``PathsConfig.current()``——与
    ``EnvConfig.current()`` 同一范式（进程级单例，一次 import class
    来用），也是组合式 ``ConfigHub`` facade 组合本域时的取法。

    **profile 不绑实例**：``active_profile()`` / ``data_dir()``
    仍在**调用时**读 env（不缓存 profile 值）⇒ 实例可长期持有，
    env 改了立刻生效（与迁移前的模块级函数逐值一致）。

    **常量留模块级**：``PROFILES`` / ``DEFAULT_PROFILE`` /
    ``PROFILE_ENV`` / ``PROFILE_ENV_LEGACY`` / ``LEGACY_DIRS``
    是数据快照与规则锚点（R-005 + ``check_path_literals.py`` 豁免名单），
    不属「功能」，故不搬进类。
    """

    #: 三层配置归属（批 0）：路径/数据目录只由部署者/用户手改、启动期固定。
    LAYER: ClassVar[str] = "platform"

    #: 进程级共享实例（由 :meth:`current` 懒创建）。
    _current: ClassVar["PathsConfig | None"] = None

    def __init__(self) -> None:
        """新建一个实例。

        本类**无实例状态**（每次调用都重新读 env），所以
        ``PathsConfig()`` 与 ``PathsConfig.current()`` 行为等价——
        但**统一走 ``current()``**，与 ``EnvConfig.current()`` 对齐：
        将来本域若引入实例状态（或 facade 组合），不会分裂出第二套语义。
        """

    @classmethod
    def current(cls) -> "PathsConfig":
        """进程级共享实例（**唯一推荐入口**）。

        与 ``EnvConfig.current()`` 对齐：本仓的配置域统一是
        「一次 import class，走共享实例」。
        """
        if cls._current is None:
            cls._current = cls()
        return cls._current

    # ── profile ────────────────────────────────────────────────────

    def active_profile(self, name: str | None = None) -> DataProfile:
        """返回当前生效的 profile。

        优先级：显式 ``name`` > ``AGENTNODES_PROFILE``（旧名
        ``AN_DATA_PROFILE`` 仍生效）> :data:``DEFAULT_PROFILE``。

        **未知值抛错而不是降级**：用户拼错 ``AGENTNODES_PROFILE=quantnode``
        时必须立刻知道——静默用默认会让「我以为切到 quantnodes 了」的误解
        一直藏着，直到数据写到错误位置。
        """
        if name is not None:
            raw = name
        else:
            # 惰性 import：paths.py 承诺"零外部依赖"（只 import stdlib），
            # settings 是同包（config/）的 stdlib-only 模块，仍走惰性以免导入期成环。
            from agentnodes.foundation.config.settings import EnvConfig

            raw = (os.environ.get(PROFILE_ENV)
                   or EnvConfig.current().get_legacy(PROFILE_ENV_LEGACY, "")
                   or "")
        raw = raw.strip()
        if not raw:
            return PROFILES[DEFAULT_PROFILE]
        profile = PROFILES.get(raw)
        if profile is None:
            raise ValueError(
                f"unknown data profile: {raw!r} "
                f"(expected one of {sorted(PROFILES)}; "
                f"set via {PROFILE_ENV} or --data-profile)"
            )
        return profile

    # ── 路径推导 ───────────────────────────────────────────────────

    def data_dir(self, profile: DataProfile | str | None = None) -> Path:
        """数据根目录。

        优先级：``AGENTNODES_DATA_DIR`` > profile 的 home 目录名。

        注意它是「整个数据根」的覆盖，所以设了它就与 profile 无关——
        profile 只决定默认值。

        **批 E-2**：旧名 ``AGENTNODES_DATA_DIR`` **不再被读取**（兼容层已删）。
        设了它会被忽略——用 ``agentnodes config audit-legacy`` 可查。
        """
        from agentnodes.foundation.config.settings import EnvConfig

        override = (EnvConfig.current().get_str("AGENTNODES_DATA_DIR") or "").strip()
        if override:
            return Path(override).expanduser()
        prof = (profile if isinstance(profile, DataProfile)
                else self.active_profile(profile))
        return Path.home() / prof.home_dir_name

    def data_subdir(
        self,
        name: str,
        profile: DataProfile | str | None = None,
        *,
        env_var: str | None = None,
    ) -> Path:
        """数据根下的子目录，可被指定环境变量单独覆盖。

        :param name: 子目录名（如 ``"checkpoints"``）。
        :param profile: 可选 profile 覆盖（默认取 :meth:`active_profile`）。
        :param env_var: 该子目录专属的环境变量名（如 ``AGENTNODES_CHECKPOINTS_DIR``）。
            给了且非空时**直接返回它**（绝对路径覆盖，忽略 data_dir）。
        """
        if env_var:
            override = os.environ.get(env_var, "").strip()
            if override:
                return Path(override).expanduser()
        return self.data_dir(profile) / name

    def env_override(self, var: str, default: Path) -> Path:
        """通用「环境变量覆盖路径」助手。"""
        raw = os.environ.get(var, "").strip()
        return Path(raw).expanduser() if raw else default

    def session_db_filename(self, profile: DataProfile | str | None = None) -> str:
        """会话库文件名（随 profile 变化）。

        默认 ``.agentnodes_session.db``；``AN_DATA_PROFILE=quantnodes`` 时
        回到历史名 ``.quantnodes_agentnodes_session.db``（供 quantnodes 集成）。
        """
        prof = (profile if isinstance(profile, DataProfile)
                else self.active_profile(profile))
        return prof.session_db_name

    def llm_json_path(self, profile: DataProfile | str | None = None) -> Path:
        """LLM 配置文件（llm.json）路径（M9 单源，运行时求值）。

        此前 4 处游离副本（``api/routers/system.py``、``cli/llm_config_check.py``、
        ``cli/commands/llm.py``、``foundation/llm/config_audit.py``）各自硬编码
        ``Path.home() / ".agentnodes" / "llm.json"``——profile 切换时全部失灵
        （M9 审计）。读取链（config.yaml → llm.json → 旧品牌）仍在
        ``foundation.llm.quantnodes_bridge.CONFIG_PATHS``——其语义被
        test_llm_config_dual_path 锁定，本方法只提供叶子路径，不改链语义；
        ``AGENTNODES_LLM_CONFIG`` 单文件覆盖仍在读取方处理。
        """
        return self.data_dir(profile) / "llm.json"

    def dotenv_path(self, profile: DataProfile | str | None = None) -> Path:
        """用户级 dotenv（默认 ``~/.agentnodes/.env``）路径（M9 单源）。

        与 :meth:`llm_json_path`` 同理：公式单源到 data_dir，profile /
        ``AGENTNODES_DATA_DIR`` 感知；写语义（原子写、override 与否）由
        调用方决定——本方法只回答「文件在哪」。
        """
        return self.data_dir(profile) / ".env"

    # ── 用户可见渲染 ───────────────────────────────────────────────

    def display_data_dir(self, path: Path) -> str:
        """把用户数据目录渲染成用户可见文案里的形态（默认档 = ``~/.agentnodes``）。

        **为什么需要它**：未配置时的提示此前硬编码 ``~/.quantnodes/``，而实际
        检查的是 :meth:`data_dir` 解析出的目录（默认档 ``~/.agentnodes/``）——
        用户照着提示去 ``~/.quantnodes/`` 排查会白跑一趟。

        **为什么落在 foundation（L4）**：同一段文案要在两处渲染——L1 的 CLI
        banner 与 L3 的 gateway 错误提示。L3 不能上行引用 L1（会破层门禁
        H2），所以**渲染规则只有一份、放在两边都能向下依赖的 L4**。

        规则：
        - 点目录（profile 槽位名，如 ``.agentnodes`` / ``.quantnodes``）
          → ``~/`` + 目录名，与 profile 命名一致；
        - 其它名字（``AGENTNODES_DATA_DIR`` 覆盖等）→ 直接给绝对路径，
          提示里的路径必须能照着走。
        """
        name = path.name
        if name.startswith("."):
            return "~/" + name
        return str(path)

    def display_data_file(self, path: Path) -> str:
        """把数据目录下的文件渲染成用户可见文案里的形态（``~/.agentnodes/llm.json``）。

        与 :meth:`display_data_dir`` 同规则：父目录是点目录时按 home 相对写法，
        否则给绝对路径。
        """
        parent = path.parent
        if parent.name.startswith("."):
            return f"~/{parent.name}/{path.name}"
        return str(path)

    def display_llm_json_path(self, profile: DataProfile | str | None = None) -> str:
        """当前 profile 下 ``llm.json`` 的路径文案（``~/.agentnodes/llm.json``）。

        **运行时求值**：随 ``AGENTNODES_PROFILE`` / ``AGENTNODES_DATA_DIR`` 变化，
        所以 CLI help 里的默认值与 gateway 的报错文案都不会与实际写入位置漂移。
        """
        return self.display_data_file(self.llm_json_path(profile))
