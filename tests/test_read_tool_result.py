"""Tests for the read_tool_result builtin tool (first-step spill read-back)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from agentnodes.kernel.agent.builtin_tools import build_default_registry
from agentnodes.kernel.agent.builtin_tools.tool_result_tools import (
    READ_TOOL_RESULT_MAX_CHARS,
    ReadToolResultTool,
)
from agentnodes.kernel.agent.tools.core import ToolContext
from agentnodes.kernel.agent.tools.toolsets import TOOLSETS
from agentnodes.kernel.permission.evaluator import _is_auto_allowed

SPILL_NAME = "c1-0123456789abcdef.txt"


@pytest.fixture
def spill_root(tmp_path, monkeypatch):
    import agentnodes.kernel.agent.compact.overflow as ov

    root = tmp_path / "tool-results"
    monkeypatch.setattr(ov, "tool_results_root", lambda: root)
    return root


def _session_dir(session_id: str) -> Path:
    import agentnodes.kernel.agent.compact.overflow as ov

    d = ov.default_spill_dir(session_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _make_dir_link(link: Path, target: Path) -> None:
    """Create a directory symlink or (Windows, no privilege) junction."""
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            check=True, capture_output=True, text=True,
        )
    else:
        os.symlink(target, link, target_is_directory=True)


def _remove_dir_link(link: Path) -> None:
    if not link.exists():
        return
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "rmdir", str(link)], check=False, capture_output=True,
        )
    else:
        link.unlink()


def test_reads_own_session_spilled_file(spill_root):
    d = _session_dir("sess-a")
    (d / SPILL_NAME).write_text("hello spilled result", encoding="utf-8")
    tool = ReadToolResultTool()
    payload = json.loads(tool.execute(
        ctx=ToolContext(session_id="sess-a"), path=SPILL_NAME,
    ))
    assert payload["status"] == "ok"
    assert payload["content"] == "hello spilled result"
    assert payload["truncated"] is False
    assert payload["chars"] == len("hello spilled result")
    assert payload["max_chars"] == READ_TOOL_RESULT_MAX_CHARS == 4_000


def test_invoke_dispatch_with_ctx(spill_root):
    d = _session_dir("sess-a")
    (d / SPILL_NAME).write_text("via invoke", encoding="utf-8")
    tool = ReadToolResultTool()
    payload = json.loads(tool.invoke({
        "ctx": ToolContext(session_id="sess-a"), "path": SPILL_NAME,
    }))
    assert payload["status"] == "ok"
    assert payload["content"] == "via invoke"


def test_truncates_at_4000_chars(spill_root):
    d = _session_dir("sess-a")
    big = "x" * 5_500
    (d / SPILL_NAME).write_text(big, encoding="utf-8")
    payload = json.loads(ReadToolResultTool().execute(
        ctx=ToolContext(session_id="sess-a"), path=SPILL_NAME,
    ))
    assert payload["status"] == "ok"
    assert payload["truncated"] is True
    assert payload["chars"] == 4_000
    assert payload["content"] == big[:4_000]
    assert payload["file_bytes"] == 5_500


def test_session_id_dot_and_dotdot_cannot_escape_root(spill_root):
    """Bypass regression: session_id '.'/'..' must stay a direct child of root."""
    import agentnodes.kernel.agent.compact.overflow as ov

    root = spill_root
    # 真实其他会话落盘文件 + 根目录外层的数据文件（旧实现可利用 '.'/'..' 读到）
    b = _session_dir("sess-b")
    (b / "secret-0123456789abcdef.txt").write_text("TOPSECRET_B", encoding="utf-8")
    (root.parent / "llm.json").write_text("TOPSECRET_LLM", encoding="utf-8")
    rel_other = (b / "secret-0123456789abcdef.txt").relative_to(root).as_posix()

    for bad_sid, rel in (
        (".", rel_other),
        (".", "sess-b/secret-0123456789abcdef.txt"),
        (".", "secret-0123456789abcdef.txt"),
        ("..", "llm.json"),
        ("..", "tool-results/" + rel_other),
    ):
        d = ov.default_spill_dir(bad_sid)
        assert d.resolve().parent == root.resolve(), (bad_sid, d)
        assert d.resolve() != root.resolve()
        payload = json.loads(ReadToolResultTool().execute(
            ctx=ToolContext(session_id=bad_sid), path=rel,
        ))
        assert payload["status"] == "error", (bad_sid, rel, payload)
        dumped = json.dumps(payload, ensure_ascii=False)
        assert "TOPSECRET_B" not in dumped and "TOPSECRET_LLM" not in dumped


def test_session_dir_mapping_is_injective_and_safe(tmp_path, spill_root):
    import agentnodes.kernel.agent.compact.overflow as ov

    session_ids = [
        ".", "..", "x:y", "x_y", "a/b", "a\\b", " ", "  ", "a" * 500,
        "", None, "anonymous", "a", "A", "sess-a", "sess-b",
        "a-b-c", "a_b_c", "a.b.c",
    ]
    dirs = [ov.default_spill_dir(sid) for sid in session_ids]
    resolved = [d.resolve() for d in dirs]
    assert len(set(resolved)) == len(session_ids), "不同 session_id 不得映射到同一目录"
    for sid, d in zip(session_ids, dirs):
        assert d.parent == spill_root
        assert d.name not in ("", ".", "..")
        assert d.resolve().parent == spill_root.resolve()


def test_colon_underscore_session_ids_do_not_collide(spill_root):
    """Bypass regression: x:y and x_y must not share a directory."""
    d_colon = _session_dir("x:y")
    d_under = _session_dir("x_y")
    assert d_colon != d_under
    (d_under / SPILL_NAME).write_text("SECRET_UNDER", encoding="utf-8")
    (d_colon / SPILL_NAME).write_text("SECRET_COLON", encoding="utf-8")
    tool = ReadToolResultTool()
    got_colon = json.loads(tool.execute(
        ctx=ToolContext(session_id="x:y"), path=SPILL_NAME,
    ))
    got_under = json.loads(tool.execute(
        ctx=ToolContext(session_id="x_y"), path=SPILL_NAME,
    ))
    assert got_colon["status"] == "ok" and got_colon["content"] == "SECRET_COLON"
    assert got_under["status"] == "ok" and got_under["content"] == "SECRET_UNDER"
    # x:y 读不到 x_y 独有的文件名
    (d_under / "only-under-0123456789abcdef.txt").write_text("ONLY_UNDER", encoding="utf-8")
    cross = json.loads(tool.execute(
        ctx=ToolContext(session_id="x:y"), path="only-under-0123456789abcdef.txt",
    ))
    assert cross["status"] == "error"
    assert "ONLY_UNDER" not in json.dumps(cross, ensure_ascii=False)


def test_junction_inside_session_dir_pointing_outside_is_rejected(spill_root, tmp_path):
    """Symlink/reparse escape: a junction inside the session dir must be refused."""
    d = _session_dir("sess-a")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("TOPSECRET_LINK", encoding="utf-8")
    link = d / "escape"
    _make_dir_link(link, outside)
    try:
        payload = json.loads(ReadToolResultTool().execute(
            ctx=ToolContext(session_id="sess-a"), path="escape/secret.txt",
        ))
        assert payload["status"] == "error"
        assert "TOPSECRET_LINK" not in json.dumps(payload, ensure_ascii=False)
    finally:
        _remove_dir_link(link)
        shutil.rmtree(outside, ignore_errors=True)


def test_session_dir_junction_to_outside_is_rejected(spill_root, tmp_path):
    """Symlink/reparse escape: the session directory itself linked outside is refused."""
    import agentnodes.kernel.agent.compact.overflow as ov

    outside = tmp_path / "outside_session"
    outside.mkdir()
    (outside / "secret.txt").write_text("TOPSECRET_SESSIONLINK", encoding="utf-8")
    session_dir = ov.default_spill_dir("sess-a")
    session_dir.parent.mkdir(parents=True, exist_ok=True)
    _make_dir_link(session_dir, outside)
    try:
        payload = json.loads(ReadToolResultTool().execute(
            ctx=ToolContext(session_id="sess-a"), path="secret.txt",
        ))
        assert payload["status"] == "error"
        assert "TOPSECRET_SESSIONLINK" not in json.dumps(payload, ensure_ascii=False)
    finally:
        _remove_dir_link(session_dir)
        shutil.rmtree(outside, ignore_errors=True)


@pytest.mark.parametrize(
    "bad_path",
    [
        "../sess-b/secret-0123456789abcdef.txt",
        "..\\sess-b\\secret-0123456789abcdef.txt",
        "sub/../../sess-b/secret-0123456789abcdef.txt",
        "/etc/passwd",
        "\\\\server\\share\\file.txt",
        "C:\\Windows\\win.ini",
        "C:relative.txt",
        "~/secret.txt",
        "sub/~user/file.txt",
        "",
        ".",
    ],
)
def test_rejects_absolute_escape_and_special_paths(spill_root, bad_path):
    _session_dir("sess-a")
    b = _session_dir("sess-b")
    (b / "secret-0123456789abcdef.txt").write_text("TOPSECRET", encoding="utf-8")
    payload = json.loads(ReadToolResultTool().execute(
        ctx=ToolContext(session_id="sess-a"), path=bad_path,
    ))
    assert payload["status"] == "error"
    assert "TOPSECRET" not in json.dumps(payload, ensure_ascii=False)


def test_rejects_absolute_path_string_to_other_session(spill_root):
    _session_dir("sess-a")
    b = _session_dir("sess-b")
    target = b / "secret-0123456789abcdef.txt"
    target.write_text("TOPSECRET", encoding="utf-8")
    payload = json.loads(ReadToolResultTool().execute(
        ctx=ToolContext(session_id="sess-a"), path=str(target),
    ))
    assert payload["status"] == "error"
    assert "TOPSECRET" not in json.dumps(payload, ensure_ascii=False)


def test_other_session_file_not_visible_by_name(spill_root):
    _session_dir("sess-a")
    b = _session_dir("sess-b")
    (b / SPILL_NAME).write_text("TOPSECRET", encoding="utf-8")
    payload = json.loads(ReadToolResultTool().execute(
        ctx=ToolContext(session_id="sess-a"), path=SPILL_NAME,
    ))
    assert payload["status"] == "error"
    assert "not found" in payload["error"]


def test_missing_session_context_errors(spill_root):
    payload = json.loads(ReadToolResultTool().execute(
        ctx=ToolContext(session_id=None), path=SPILL_NAME,
    ))
    assert payload["status"] == "error"
    assert "session context" in payload["error"]
    payload2 = json.loads(ReadToolResultTool().execute(ctx=None, path=SPILL_NAME))
    assert payload2["status"] == "error"


def test_registered_readonly_auto_allowed_and_in_all_toolsets():
    reg = build_default_registry()
    tool = reg.get("read_tool_result")
    assert isinstance(tool, ReadToolResultTool)
    assert tool.is_readonly is True
    assert tool.path_params == ("path",)
    assert _is_auto_allowed("read_tool_result") is True
    for name, tools in TOOLSETS.items():
        assert tools.count("read_tool_result") == 1, name


def test_docstring_has_full_manual_sections():
    doc = ReadToolResultTool.__doc__ or ""
    for section in (
        "版本:",
        "变更:",
        "## 用途",
        "## 参数",
        "## 示例",
        "## 边界",
        "## 错误处理范式",
        "## 相关工具",
    ):
        assert section in doc, section
