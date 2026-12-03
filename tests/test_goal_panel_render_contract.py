"""GoalPanel 渲染契约回归（P1-4 附带发现 · 2026-12-03）。

**背景**：全量覆盖跑批（``-n 12`` + coverage 插桩）下
``tests/test_goal_workflow_v052.py::TestGoalPanelReceivesEvents::
test_panel_handles_agent_complete_event`` **连续两轮间歇红**，串行
20/20 全绿。定位到的根因**不是**测试问题，而是一处产品缺陷：

``GoalPanel`` 定义了 ``_render(self) -> None``，**覆盖**了 Textual 的
``Widget._render() -> Visual``——后者是框架内部契约（被
``_render_content`` 与 ``get_content_height`` 调用）。被覆盖后返回
``None`` → Textual 量内容高度时 ``visual.get_height(...)`` 拿到 None
→ ``AttributeError: 'NoneType' object has no attribute 'get_height'``。

**为什么是间歇的**：只有当面板可见（``no-goal`` 类被移除）且 Textual
需要重算内容高度（缓存未命中）时才会走到那条路径 → 取决于布局刷新
时机 → 负载相关。真机上 goal 面板显示后触发布局重算同样会崩。

本文件把契约钉死：**不得覆盖** ``Widget._render``；面板可见 + 布局
重算不得抛异常。
"""

from __future__ import annotations

import pytest
from textual.app import App, ComposeResult
from textual.widget import Widget

from agentnodes.interfaces.cli.tui.widgets.goal_panel import GoalPanel


class _PanelApp(App):
    """最小宿主：只放一个 GoalPanel。"""

    def compose(self) -> ComposeResult:
        yield GoalPanel()


class TestGoalPanelRenderContract:
    def test_does_not_override_textual_render(self):
        """``GoalPanel._render`` 必须是 Textual 的那个（不能被覆盖成返回 None）。"""
        assert GoalPanel._render is Widget._render, (
            "GoalPanel 覆盖了 Textual 的 Widget._render() —— 框架量内容高度"
            "时会拿到 None 并抛 AttributeError"
        )

    def test_textual_render_returns_visual(self):
        """框架自己的 ``_render()`` 必须返回可渲染对象（不是 None）。"""
        panel = GoalPanel()
        visual = panel._render()
        assert visual is not None
        assert hasattr(visual, "get_height")

    async def test_visible_panel_layout_does_not_crash(self):
        """面板从隐藏切到可见 + 布局重算 → 不得抛异常（这是原来的崩点）。"""
        app = _PanelApp()
        async with app.run_test() as pilot:
            panel = app.query_one(GoalPanel)
            # 初始隐藏（no-goal → display: none）
            assert panel.has_class("no-goal")
            # 切到可见并更新内容 → 触发 Textual 重算内容高度
            panel.update_goal(
                objective="目标", status="active", progress=42.0,
                criteria=[{"text": "判据一", "status": "pending"}],
                evidence_count=1,
            )
            assert not panel.has_class("no-goal")
            await pilot.pause()
            # 再来一次显式布局刷新（旧代码在这里崩）
            app.refresh(layout=True)
            await pilot.pause()

    async def test_toggle_panel_layout_does_not_crash(self):
        """折叠/展开同样会走内容高度重算路径。"""
        app = _PanelApp()
        async with app.run_test() as pilot:
            panel = app.query_one(GoalPanel)
            panel.update_goal(objective="目标", status="active", progress=10.0)
            await pilot.pause()
            panel.toggle_panel()
            await pilot.pause()
            panel.toggle_panel()
            await pilot.pause()


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
