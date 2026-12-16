"""ResumeOrNewModal 在 Textual 8 下的导入契约与真实挂载回归测试。

背景（缺陷）：widgets/resume_dialog.py::compose 曾写
    from textual.widgets import Container
Textual 8 把容器类从 textual.widgets 搬到了 textual.containers，widgets 不再
导出 Container，于是 compose() 一执行就 ImportError。触发条件是**存在历史会话**
——app.on_mount 探测到历史会话才 push 该弹窗（app.py:181-188），所以无历史会话
的启动测试与 skip_resume=True 的测试全都发现不了它。

为什么这些用例能防回归：

1. 模块级导入——直接钉住 resume_dialog 可导入；
2. compose() 求值——生成器体内那条坏导入就是崩点，list(...) 会执行它；
3. 真实挂载——独立临时会话库里造一条历史会话，run_test 跑完整 on_mount ->
   push_screen -> compose 渲染链，断言弹窗真的在屏上。3 是当初漏掉的路径。

会话库隔离：全部走 AGENTNODES_SESSION_DB env 指向 tmp_path，不碰共享测试库。
"""
from __future__ import annotations

import importlib
import time

import pytest

from agentnodes.interfaces.cli.tui.app import ResearchApp
from agentnodes.interfaces.cli.tui.widgets.resume_dialog import ResumeOrNewModal
from agentnodes.kernel.session import db as kdb


def _seed_history_session(db_path, session_id: str, title: str) -> None:
    """在给定库里造一条历史会话（走生产的 _get_db_at：建 schema + 连接复用）。"""
    conn = kdb._get_db_at(db_path)
    now = time.time()
    conn.execute(
        "INSERT INTO sessions (id, user_id, title, created_at, updated_at) "
        "VALUES (?, 'u', ?, ?, ?)",
        (session_id, title, now, now),
    )
    conn.commit()


def test_resume_dialog_module_and_compose_are_import_clean():
    """模块可导入，且 compose() 在当前 Textual 下能求值（不再 ImportError）。

    生成器体在迭代时才执行——list() 才是真正碰到那条导入的地方。
    """
    importlib.import_module("agentnodes.interfaces.cli.tui.widgets.resume_dialog")

    modal = ResumeOrNewModal(latest_session="上一次的策略研究")
    composed = list(modal.compose())

    assert len(composed) == 1, "compose() 应只产出一个根容器"
    # 根容器必须是 textual.containers.Container，而不是某个 widgets 里的同名替身。
    from textual.containers import Container

    assert isinstance(composed[0], Container)


def test_container_is_importable_from_textual_containers():
    """取法契约：Container 住在 textual.containers（Textual 8 实测）。

    这条与上一条互补——上一条证明代码没写坏，这条证明本机 Textual 的取法确实在
    containers 下，将来 Textual 再搬家时这里会先红。
    """
    containers = importlib.import_module("textual.containers")
    assert hasattr(containers, "Container")

    widgets = importlib.import_module("textual.widgets")
    # Textual 8 的 textual.widgets 不导出 Container；若将来又导出，说明上游回头了，
    # 这条断言会红并提示重审 resume_dialog 的取法。
    assert not hasattr(widgets, "Container"), (
        "textual.widgets 重新导出了 Container——请复核 resume_dialog 的导入来源"
    )


@pytest.mark.asyncio
async def test_tui_with_history_pushes_resume_modal(tmp_path, monkeypatch):
    """有历史会话时，TUI 启动会真的把恢复/新建弹窗挂上屏。

    这是缺陷报告里的真实崩点路径：无历史 -> 不弹；有历史 -> 弹窗 compose 崩。
    库是独立临时库（env 覆盖），不影响共享测试库。
    """
    db_path = tmp_path / "sessions.db"
    monkeypatch.setenv("AGENTNODES_SESSION_DB", str(db_path))
    _seed_history_session(db_path, "sess-history-0001", "上次的策略研究")

    app = ResearchApp(
        model="gpt-4o",
        version="0.0.0-test",
        session_db_path=str(db_path),
        skip_resume=False,
    )
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        await pilot.pause()

        # 探测确实看到了历史会话（否则弹窗不弹，这条用例就没测到崩点）。
        assert app._probe_latest_session_title() == "上次的策略研究"

        screen = app.screen
        assert isinstance(screen, ResumeOrNewModal), (
            "有历史会话时应挂上恢复弹窗，实际屏是 " + type(screen).__name__
        )
        # 弹窗内部子件真渲染出来了：证明 compose() 整条链跑通。
        from textual.widgets import Button

        assert len(screen.query(Button)) == 2
