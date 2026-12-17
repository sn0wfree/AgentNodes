"""``agentnodes gene migrate-compaction``（M2）的测试。

M2 把 llm.json ``compact`` 段的**行为轴 4 项**迁进当前 workspace 的基因域版本链
（``tier1_active["compaction"]``），此后这 4 项的生效值只由基因域给出。

这里钉住四件事：迁移真的落地、重复执行不产生重复版本、已有不同的基因域值不覆盖、
以及审计可追溯（来源文件 + 时间 + 键）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentnodes.interfaces.cli.commands.gene import (
    AUDIT_FILE,
    _genome_root,
    cmd_gene_migrate_compaction,
)


def _args(workspace, dry_run=False):
    return type("Args", (), {"workspace": str(workspace), "dry_run": dry_run})()


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """独立 workspace + 一份把 AGENTNODES_LLM_CONFIG 指过去的 llm.json。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    cfg = tmp_path / "llm.json"
    monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(cfg))
    return ws, cfg


def _chromosomes(ws):
    """读回基因域版本链（与迁移命令同一落盘位置）。"""
    from agentnodes.foundation.storage.genome_store import GenomeStore
    from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore

    return GenomeVersionStore(store=GenomeStore(_genome_root(ws)))


def _chain_length(ws) -> int:
    """磁盘上已落盘的版本条数（load_chain 在 L4 的 GenomeStore 上）。"""
    from agentnodes.foundation.storage.genome_store import GenomeStore

    return len(GenomeStore(_genome_root(ws)).load_chain())


def test_migrates_behavior_axis_into_genome(workspace, capsys):
    """行为轴 4 项写进 tier1_active["compaction"]，资源轴不迁。"""
    ws, cfg = workspace
    cfg.write_text(json.dumps({
        "llm": {"compact": {
            "tail_turns": 5,
            "summary_template": "自定义摘要",
            "threshold_tokens": 80000,   # 资源轴，不该被迁
        }},
    }), encoding="utf-8")

    assert cmd_gene_migrate_compaction(_args(ws)) == 0

    store = _chromosomes(ws)
    compaction = store.current().tier1_active.get("compaction")
    assert compaction == {"tail_turns": 5, "summary_template": "自定义摘要"}
    assert "threshold_tokens" not in compaction
    assert "已迁移到基因域" in capsys.readouterr().out


def test_migrates_keys_the_loader_now_ignores(workspace, capsys):
    """M3 后装载层不再直供行为轴，但迁移入口仍读这份原始段（它正是迁移来源）。"""
    ws, cfg = workspace
    cfg.write_text(
        json.dumps({"llm": {"compact": {"tail_turns": 5}}}),
        encoding="utf-8",
    )

    assert cmd_gene_migrate_compaction(_args(ws)) == 0

    compaction = _chromosomes(ws).current().tier1_active.get("compaction")
    assert compaction == {"tail_turns": 5}
    out = capsys.readouterr().out
    # M3 退役提示 + 人工清理提示（系统不自动改用户文件）
    assert "已退役" in out
    assert "删除" in out


def test_repeat_is_idempotent(workspace):
    """重复执行不产生重复版本。"""
    ws, cfg = workspace
    cfg.write_text(json.dumps({"llm": {"compact": {"tail_turns": 7}}}), encoding="utf-8")

    assert cmd_gene_migrate_compaction(_args(ws)) == 0
    first = _chain_length(ws)
    assert first >= 1
    assert cmd_gene_migrate_compaction(_args(ws)) == 0
    assert _chain_length(ws) == first


def test_refuses_to_overwrite_existing_gene_value(workspace, capsys):
    """基因域已有不同的 compaction（提案已落地）-> 拒绝覆盖，退出 1。"""
    ws, cfg = workspace
    cfg.write_text(json.dumps({"llm": {"compact": {"tail_turns": 7}}}), encoding="utf-8")
    store = _chromosomes(ws)
    store.activate("proposal-x", {"compaction": {"tail_turns": 3}})

    assert cmd_gene_migrate_compaction(_args(ws)) == 1
    assert store.current().tier1_active["compaction"] == {"tail_turns": 3}
    assert "拒绝覆盖" in capsys.readouterr().out


def test_dry_run_writes_nothing(workspace, capsys):
    """dry-run 只打印，不建版本、不写审计。"""
    ws, cfg = workspace
    cfg.write_text(json.dumps({"llm": {"compact": {"tail_turns": 7}}}), encoding="utf-8")

    assert cmd_gene_migrate_compaction(_args(ws, dry_run=True)) == 0
    assert not (_genome_root(ws) / AUDIT_FILE).exists()
    assert "drop" not in capsys.readouterr().out


def test_no_behavior_axis_reports_nothing_to_do(workspace, capsys):
    """llm.json 没有行为轴键 -> 无需迁移，且不建版本。"""
    ws, cfg = workspace
    cfg.write_text(json.dumps({"llm": {"compact": {"threshold_tokens": 80000}}}), encoding="utf-8")

    assert cmd_gene_migrate_compaction(_args(ws)) == 0
    assert not (_genome_root(ws) / AUDIT_FILE).exists()
    assert "无需迁移" in capsys.readouterr().out


def test_audit_records_source_file_and_keys(workspace):
    """审计含来源文件、迁移时间、迁了哪些键。"""
    ws, cfg = workspace
    cfg.write_text(json.dumps({"llm": {"compact": {"tail_turns": 7}}}), encoding="utf-8")
    assert cmd_gene_migrate_compaction(_args(ws)) == 0

    lines = (_genome_root(ws) / AUDIT_FILE).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["source_file"] == "llm.json"
    assert record["keys"] == ["tail_turns"]
    assert record["version_id"].startswith("gv-")
    assert record["migrated_at"].endswith("Z")
    assert Path(record["workspace"]) == ws.resolve()
