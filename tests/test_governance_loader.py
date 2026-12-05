"""AGENTS.md 治理加载器测试（设计文档 N1/N5/N6/N7）。"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from agentnodes.kernel.agent.prompt.governance import (
    GOVERNANCE_MARKER,
    apply_governance_block,
    load_governance_block,
    reset_warnings,
)


@pytest.fixture(autouse=True)
def _clean_warnings():
    reset_warnings()
    yield
    reset_warnings()


def _write_agents(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "AGENTS.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_disabled_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", raising=False)
    assert load_governance_block(workspace=tmp_path) is None


def test_loads_full_file_with_marker_and_hash(monkeypatch, tmp_path):
    text = "# 项目规则\n\n- 先跑测试\n- 不要改 .env\n"
    path = _write_agents(tmp_path, text)
    monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", str(path))
    monkeypatch.delenv("AGENTNODES_GOVERNANCE_MAX_BYTES", raising=False)

    block = load_governance_block(workspace=tmp_path)
    assert block is not None
    assert GOVERNANCE_MARKER in block
    assert text.strip() in block
    assert hashlib.sha256(path.read_bytes()).hexdigest() in block
    assert "status: FULL" in block


def test_relative_path_resolves_against_workspace(monkeypatch, tmp_path):
    text = "来自 workspace 根的相对路径规则"
    _write_agents(tmp_path, text)
    monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", "AGENTS.md")
    monkeypatch.delenv("AGENTNODES_GOVERNANCE_MAX_BYTES", raising=False)

    block = load_governance_block(workspace=tmp_path)
    assert block is not None
    assert text in block
    assert str(tmp_path / "AGENTS.md") in block


def test_missing_file_fails_soft(monkeypatch, tmp_path, caplog):
    monkeypatch.setenv(
        "AGENTNODES_GOVERNANCE_AGENTS_PATH", str(tmp_path / "missing.md")
    )
    assert load_governance_block(workspace=tmp_path) is None
    assert "injection skipped" in caplog.text


def test_cap_marks_truncation_explicitly(monkeypatch, tmp_path, caplog):
    text = "规则一：先跑测试\n" + ("很长的规则内容\n" * 20)
    path = _write_agents(tmp_path, text)
    monkeypatch.setenv("AGENTNODES_GOVERNANCE_AGENTS_PATH", str(path))
    monkeypatch.setenv("AGENTNODES_GOVERNANCE_MAX_BYTES", "60")

    block = load_governance_block(workspace=tmp_path)
    assert block is not None
    assert "status: TRUNCATED" in block
    assert hashlib.sha256(path.read_bytes()).hexdigest() in block
    assert text not in block
    assert "exceeds" in caplog.text


def test_apply_appends_once_and_dedupes(monkeypatch, tmp_path):
    text = "去重规则"
    _write_agents(tmp_path, text)
    monkeypatch.setenv(
        "AGENTNODES_GOVERNANCE_AGENTS_PATH", str(tmp_path / "AGENTS.md")
    )
    monkeypatch.delenv("AGENTNODES_GOVERNANCE_MAX_BYTES", raising=False)

    first = apply_governance_block("基础提示词", workspace=tmp_path)
    assert first is not None
    assert first.startswith("基础提示词\n\n")
    assert text in first
    assert first.count(GOVERNANCE_MARKER) == 1

    second = apply_governance_block(first, workspace=tmp_path)
    assert second is first
    assert second is not None
    assert second.count(GOVERNANCE_MARKER) == 1
