# -*- coding: utf-8 -*-
"""用户库路径解析（L4）—— 单一事实源。

**为什么在 L4**：路径解析是「文件放哪」的技术决策。放在
``interfaces/api/user_db.py`` 里会让 kernel 层的脚本（backfill 等）反向
依赖 L3 接口层（破层门禁），与 ``session_paths.py`` 并列——
「会话库路径」与「用户库路径」是同一类问题。

**历史包袱**：用户库文件历史上叫 ``quantnodes_agentnodes_user.db``
（旧品牌前缀，与项目名不符）。既有部署的数据**不能因为改名而丢**，
所以这里给的是「兼容打开」而不是「自动改名」——理由见
:func:`resolve_user_db_path`。
"""
from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

#: 用户库规范文件名（与项目名一致）。
USER_DB_FILENAME = "agentnodes_user.db"

#: 历史文件名（旧品牌前缀）——**保留兼容**：既有部署的用户库文件就叫这个
#: 名字，改名不能丢数据，见 :func:`resolve_user_db_path`。
LEGACY_USER_DB_FILENAME = "quantnodes_agentnodes_user.db"


def resolve_user_db_path(db_dir: Path) -> Path:
    """解析用户库文件路径（唯一事实源）。

    **兼容优先、原地打开、不搬数据**：老库文件存在且规范名文件不存在
    → 直接用老文件。理由：

    - **零拷贝**：没有「拷一半断电 / 跨设备拷贝失败 → 半库」的风险；
    - **幂等**：反复调用不改变磁盘状态；
    - **不打断在跑的进程**：Windows 上文件被占用时改名会失败，自动改名
      等于让 API 起不来；
    - **一致**：API 与脚本走同一规则，不会各读各的库（孤儿库）。

    新部署（目录里没有老库）→ 用规范名 ``agentnodes_user.db``。
    """
    legacy = db_dir / LEGACY_USER_DB_FILENAME
    canonical = db_dir / USER_DB_FILENAME
    if legacy.exists() and not canonical.exists():
        return legacy
    return canonical


def migrate_legacy_user_db(db_dir: Path) -> Path:
    """把历史文件重命名为规范名（一次性、显式、幂等）。

    返回重命名后的路径；目录里没有历史文件时返回规范名路径（已是目标态）。

    **不覆盖**：规范名文件已存在时**不动**历史文件（宁可两份并存，也不
    丢数据）。迁移前请确认没有进程正在使用该库。
    """
    legacy = db_dir / LEGACY_USER_DB_FILENAME
    canonical = db_dir / USER_DB_FILENAME
    if not legacy.exists():
        return canonical
    if canonical.exists():
        logger.warning(
            "user DB migration skipped: %s and %s both exist — keeping both",
            legacy, canonical,
        )
        return canonical
    legacy.replace(canonical)
    logger.info("user DB renamed: %s → %s", legacy, canonical)
    return canonical
