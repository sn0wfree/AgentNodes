"""G7 真浏览器验收：变更集审阅 UI（Playwright + 真后端 + 真端点）。

为什么单独成一个模块：设计 §9 R11 要求「审阅界面必须真浏览器验收，不能只跑
vitest」。vitest 用的是 jsdom + mock 的 api client，验不到真实契约：

- **渲染链路是真的**：真 Chromium 加载 VITE_E2E 构建的产物，part 经
  ``stores/chat`` → ``MessageList`` → ``AssistantMessage`` → ``ChangeSetBlock``
  渲染；part 形状取自后端投影 ``_change_set_part_data``（与 DB 落库同形）。
- **提交与回退是真端点**：POST /api/chat/changeset/{id}/respond 与 /revert
  都打到真 uvicorn，落盘语义由后端 ``revert.py`` 执行（断言磁盘内容变化）。

诚实边界：

- 变更集与历史消息由测试**在服务进程之外造数据**（``ChangeSetStore`` +
  ``edit_backups`` + ``__chatStore.addMessage``）。后端工具侧的 ``change_set``
  事件发射链路由 pytest 单测覆盖（test_changeset_review_gate /
  test_changeset_events）；这里不假造一次真实的 LLM 回合。
- 没有挂起的审阅 future（真审批要人在环），所以 /respond 返回 ``expired``
  ——这正是「超时不放行」的既有语义，UI 如实显示，不做假成功。
"""

# pytest_plugins 必须顶部
pytest_plugins = ["conftest_e2e"]

import os
import time
import uuid
from pathlib import Path
from typing import Iterator

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("AN_RUN_BROWSER_TESTS", "0") != "1",
    reason="Browser E2E; set AN_RUN_BROWSER_TESTS=1 (or run via e2e.yml)",
)
pytest.importorskip("playwright")
from playwright.sync_api import BrowserContext, Page  # noqa: E402


@pytest.fixture
def context(browser) -> Iterator[BrowserContext]:
    ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    yield ctx
    ctx.close()


def _register(app_url: str) -> tuple[str, str]:
    """注册临时用户 → (token, username)。"""
    import requests

    username = f"cs_{uuid.uuid4().hex[:8]}"
    res = requests.post(
        f"{app_url}/api/auth/register",
        json={"username": username, "password": "p"},
        timeout=10,
    )
    assert res.status_code == 200, res.text
    return res.json()["access_token"], username


def _create_session(app_url: str, token: str) -> str:
    import requests

    res = requests.post(
        f"{app_url}/api/chat/session",
        json={"title": "G7 changeset"},
        headers={"Authorization": f"Bearer {token}"},
        timeout=10,
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


def _seed_pending(workspace: Path, session_id: str) -> str:
    """落一个待审阅变更集（两个文件，一个带 diff）。"""
    from agentnodes.kernel.agent.changeset.model import (
        SET_PENDING_REVIEW,
        ChangeSet,
        FileChange,
        new_set_id,
        workspace_fingerprint,
    )
    from agentnodes.kernel.agent.changeset.store import ChangeSetStore

    change_set = ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="patch",
        status=SET_PENDING_REVIEW,
        created_at=time.time(),
        changes=(
            FileChange(path="a.txt", op="update",
                       diff_text="--- a.txt\n+++ a.txt\n-a0\n+a1\n"),
            FileChange(path="b.txt", op="update",
                       diff_text="--- b.txt\n+++ b.txt\n-b0\n+b1\n"),
        ),
        session_id=session_id,
    )
    ChangeSetStore(workspace).create(change_set)
    return change_set.set_id


def _seed_applied(workspace: Path, session_id: str) -> str:
    """落一个「已应用」变更集：磁盘上是 a1，版本链里留着 a0（回退目标）。"""
    from agentnodes.kernel.agent.builtin_tools import edit_backups
    from agentnodes.kernel.agent.changeset.model import (
        FILE_APPLIED,
        SET_APPLIED,
        ChangeSet,
        FileChange,
        new_set_id,
        workspace_fingerprint,
    )
    from agentnodes.kernel.agent.changeset.store import ChangeSetStore

    target = workspace / "revert_me.txt"
    target.write_text("a1\n", encoding="utf-8")
    backups = edit_backups.EditBackupStore(workspace)
    staged = backups.stage(
        "revert_me.txt", "a0\n", after_hash=edit_backups.sha1_text("a1\n")
    )
    backups.confirm("revert_me.txt", staged["version_id"])

    change_set = ChangeSet(
        set_id=new_set_id(),
        workspace_id=workspace_fingerprint(workspace),
        source="patch",
        status=SET_APPLIED,
        created_at=time.time(),
        changes=(
            FileChange(
                path="revert_me.txt",
                op="update",
                status=FILE_APPLIED,
                before_content="a0\n",
                after_content="a1\n",
                after_hash=edit_backups.sha1_text("a1\n"),
                diff_text="--- revert_me.txt\n+++ revert_me.txt\n-a0\n+a1\n",
                backup_version_id=staged["version_id"],
            ),
        ),
        session_id=session_id,
    )
    ChangeSetStore(workspace).create(change_set)
    return change_set.set_id


def _open_chat_with_part(
    page: Page, app_url: str, token: str, username: str, session_id: str, part: dict
) -> None:
    """登录态注入 → /chat → 把变更集 part 灌进 chat store（真 React 渲染路径）。"""
    page.goto(f"{app_url}/login", wait_until="domcontentloaded")
    page.evaluate(
        """({token, username}) => {
            localStorage.setItem('sr-auth', JSON.stringify({
                state: { token, user: { username, role: 'user' } }, version: 0
            }));
        }""",
        {"token": token, "username": username},
    )
    page.goto(f"{app_url}/chat", wait_until="domcontentloaded")
    page.wait_for_function("() => !!window.__chatStore && !!window.__sessionStore")
    page.evaluate(
        """([sid, part]) => {
            window.__sessionStore.setState({ currentSessionId: sid })
            window.__chatStore.getState().addMessage({
                id: 'e2e-cs-msg',
                session_id: sid,
                role: 'assistant',
                parts: [part],
                created_at: Date.now() / 1000,
                message_type: 'assistant',
            })
        }""",
        [session_id, part],
    )
    page.wait_for_selector("text=变更集", timeout=15_000)


class TestChangeSetReviewBrowser:
    def test_pending_change_set_posts_per_file_decisions(
        self, context, app_url: str, backend_server: dict
    ):
        token, username = _register(app_url)
        session_id = _create_session(app_url, token)
        workspace = Path(backend_server["workspace"])
        set_id = _seed_pending(workspace, session_id)

        part = {
            "type": "change_set",
            "set_id": set_id,
            "source": "patch",
            "status": "pending_review",
            "files": [
                {"path": "a.txt", "op": "update", "status": "pending",
                 "diff_text": "--- a.txt\n+++ a.txt\n-a0\n+a1\n"},
                {"path": "b.txt", "op": "update", "status": "pending",
                 "diff_text": "--- b.txt\n+++ b.txt\n-b0\n+b1\n"},
            ],
        }

        page = context.new_page()
        try:
            _open_chat_with_part(page, app_url, token, username, session_id, part)
            assert page.locator("text=a.txt").count() >= 1
            assert page.locator("text=b.txt").count() >= 1
            assert page.locator("[data-testid='cs-status']").inner_text() == "待审阅"

            page.get_by_label("批准 a.txt").click()
            with page.expect_request(
                lambda r: "/api/chat/changeset/" in r.url
                and r.url.endswith("/respond")
                and r.method == "POST"
            ) as info:
                page.locator("button:has-text('提交裁决')").click()
            body = info.value.post_data_json
            assert body == {
                "decisions": [
                    {"path": "a.txt", "action": "approve"},
                    {"path": "b.txt", "action": "reject"},
                ]
            }
            # 真端点回答：没有挂起的审阅 ⇒ expired（超时不放行），UI 如实显示
            notice = page.locator("[data-testid='cs-notice']")
            notice.wait_for(timeout=10_000)
            assert "expired" in notice.inner_text()
        finally:
            page.close()

    def test_applied_change_set_reverts_through_real_endpoint(
        self, context, app_url: str, backend_server: dict
    ):
        token, username = _register(app_url)
        session_id = _create_session(app_url, token)
        workspace = Path(backend_server["workspace"])
        set_id = _seed_applied(workspace, session_id)
        assert (workspace / "revert_me.txt").read_text(encoding="utf-8") == "a1\n"

        part = {
            "type": "change_set",
            "set_id": set_id,
            "source": "patch",
            "status": "applied",
            "files": [
                {"path": "revert_me.txt", "op": "update", "status": "applied",
                 "diff_text": "--- revert_me.txt\n+++ revert_me.txt\n-a0\n+a1\n"},
            ],
        }

        page = context.new_page()
        try:
            _open_chat_with_part(page, app_url, token, username, session_id, part)
            assert page.locator("[data-testid='cs-status']").inner_text() == "已应用"
            with page.expect_request(
                lambda r: r.url.endswith("/revert") and r.method == "POST"
            ) as info:
                page.locator("button:has-text('回退本变更集')").click()
            assert info.value.post_data_json == {"force": False}

            notice = page.locator("[data-testid='cs-notice']")
            notice.wait_for(timeout=15_000)
            assert "已回退 1 个文件" in notice.inner_text()
            # 回退真的落盘了（不是前端假象）
            assert (workspace / "revert_me.txt").read_text(encoding="utf-8") == "a0\n"
        finally:
            page.close()
