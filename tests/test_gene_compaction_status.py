"""``agentnodes gene compaction-status``（S5 · workspace 迁移状态只读枚举）的测试。

这里钉住四件事：

1. **集合来源** = 显式 ``--an-workspace`` 列表 ∪ 当前 workspace（env / cwd），
   **零扫盘**；
2. **判定口径** = 基因域版本链里存在 ``activated_by_proposal ==
   "migrate-compaction"`` 的版本 ⇒ 已迁移（审计文件只作旁证）；
3. **零写状态** = 枚举前后 workspace 目录树文件数不变，且**不给不存在的
   workspace 建目录**（``GenomeStore.__init__` 会 mkdir ⇒ 枚举不得构造它）；
4. **退化语义** = 未给 workspace / 读取失败 ⇒ 文字警告 + **成功退出**，
   绝不把「集合为空」当成「没有未迁移的 workspace」。
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentnodes.interfaces.cli import _ALIAS_WARNED, _build_parser, _dispatch_gene
from agentnodes.interfaces.cli.commands.gene import (
    AUDIT_FILE,
    MIGRATION_PROPOSAL_ID,
    _genome_root,
)
from agentnodes.interfaces.cli.commands.gene_status import (
    cmd_gene_compaction_status,
    collect_workspaces,
    inspect_workspace,
)


def _args(*workspaces: str):
    return SimpleNamespace(workspace=list(workspaces) or None)


def _tree_files(root: Path) -> list[Path]:
    """目录树下的全部文件（排序）——用于「枚举前后文件数不变」的对照。"""
    if not root.exists():
        return []
    return sorted(p for p in root.rglob("*") if p.is_file())


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    """把 workspace 相关的 env 清干净：集合来源只由测试显式控制。"""
    monkeypatch.delenv("AGENTNODES_WORKSPACE", raising=False)
    monkeypatch.delenv("AN_WORKSPACE_PATH", raising=False)
    monkeypatch.delenv("SR_WORKSPACE_PATH", raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture(autouse=True)
def _reset_alias_warnings():
    """进程级告警去重集合在每个测试前清空（否则告警只出现一次）。

    CLI 的 hidden alias 告警按「每个旧 flag 整个进程只喊一次」去重
    （agentnodes.interfaces.cli._ALIAS_WARNED）。同进程内若前一个用例已经
    消费过 --workspace 的告警，后一个用例就再也拿不到 stderr —— 断言
    "[deprecated] in err" 会随用例顺序随机失败。逐例清空即可让每个用例
    都观察到一次告警。
    """
    _ALIAS_WARNED.clear()
    yield
    _ALIAS_WARNED.clear()


def _write_chain(ws: Path, *, proposal: str | None = None) -> None:
    """在 ws 下落一条真实的基因域版本链（可选带 proposal 标记）。"""
    from agentnodes.foundation.storage.genome_store import GenomeStore
    from agentnodes.kernel.orchestration.genome_version import GenomeVersionStore

    store = GenomeVersionStore(store=GenomeStore(_genome_root(ws)))
    if proposal is not None:
        store.activate(proposal, {"compaction": {"tail_turns": 5}})


# ── 1. 集合来源 ──────────────────────────────────────────────────────


def test_collection_is_explicit_plus_current(monkeypatch, tmp_path):
    """集合 = 显式列表 ∪ 当前 workspace（env / cwd），不扫盘。"""
    env_ws = tmp_path / "env-ws"
    env_ws.mkdir()
    monkeypatch.setenv("AGENTNODES_WORKSPACE", str(env_ws))
    explicit = tmp_path / "explicit-ws"
    explicit.mkdir()

    entries = collect_workspaces([str(explicit)])

    paths = [str(p) for p, _ in entries]
    assert str(explicit.resolve()) in paths
    assert str(env_ws.resolve()) in paths
    assert str(Path.cwd().resolve()) in paths
    labels = {str(p): src for p, src in entries}
    assert labels[str(explicit.resolve())] == "显式"
    assert labels[str(env_ws.resolve())] == "env"


def test_collection_dedupes_same_path(monkeypatch, tmp_path):
    """同一路径重复出现只留一条（来源标签合并）。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("AGENTNODES_WORKSPACE", str(ws))

    entries = collect_workspaces([str(ws)])

    matched = [(path, src) for path, src in entries
               if str(path) == str(ws.resolve())]
    assert len(matched) == 1
    assert matched[0][1] == "显式+env"


def test_no_workspace_degrades_with_warning_and_exits_zero(tmp_path, capsys):
    """未给 --workspace ⇒ 集合退化为「仅当前 workspace」+ 文字警告 + 退出码 0。"""
    assert cmd_gene_compaction_status(_args()) == 0
    out = capsys.readouterr().out
    assert "退化为「仅当前 workspace」" in out
    assert "不等于" in out
    # 不得把「集合为空 / 未给列表」说成「没有未迁移的 workspace」
    assert "没有未迁移的 workspace" not in out
    assert "迁移:" in out


# ── 2. 判定口径 ──────────────────────────────────────────────────────


def test_migrated_detected_by_proposal_marker(tmp_path):
    """版本链里有 migrate-compaction 版本 ⇒ 已迁移。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    _write_chain(ws, proposal=MIGRATION_PROPOSAL_ID)

    info = inspect_workspace(ws)

    assert info["migrated"] is True
    assert info["migration_versions"]
    assert info["has_chain"] is True


def test_base_version_only_is_not_migrated(tmp_path):
    """只有基础版本（无 migrate-compaction 标记）⇒ 未迁移。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    _write_chain(ws)

    info = inspect_workspace(ws)

    assert info["has_chain"] is True
    assert info["migrated"] is False
    assert info["migration_versions"] == []


def test_other_proposal_is_not_a_migration(tmp_path):
    """别的提案版本不算「行为轴迁移」。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    _write_chain(ws, proposal="some-other-proposal")

    assert inspect_workspace(ws)["migrated"] is False


def test_missing_genome_store_is_not_migrated(tmp_path):
    """没有基因域存储 ⇒ 未迁移（依据：从未建过版本链）。"""
    ws = tmp_path / "ws"
    ws.mkdir()

    info = inspect_workspace(ws)

    assert info["migrated"] is False
    assert info["has_chain"] is False


def test_audit_without_chain_version_is_flagged_as_conflict(tmp_path, capsys):
    """审计有记录但链上没有迁移版本 ⇒ 不判已迁移，并显式提示矛盾。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    root = _genome_root(ws)
    root.mkdir(parents=True, exist_ok=True)
    (root / AUDIT_FILE).write_text(
        json.dumps({
            "migrated_at": "2026-12-10T00:00:00Z",
            "workspace": str(ws),
            "source_file": "llm.json",
            "keys": ["tail_turns"],
            "values": {"tail_turns": 5},
            "version_id": "gv-deadbeef",
        }) + "\n",
        encoding="utf-8",
    )

    assert cmd_gene_compaction_status(_args(str(ws))) == 0

    out = capsys.readouterr().out
    assert "未迁移" in out
    assert "矛盾" in out


# ── 3. 零写状态 ──────────────────────────────────────────────────────


def test_enumeration_creates_no_directory_and_writes_nothing(tmp_path, capsys):
    """枚举不存在的 workspace：不建目录、不写文件。"""
    ws = tmp_path / "never-existed"

    assert cmd_gene_compaction_status(_args(str(ws))) == 0

    assert not ws.exists()
    assert "未迁移" in capsys.readouterr().out


def test_enumeration_leaves_workspace_tree_untouched(tmp_path):
    """枚举前后 workspace 目录树的文件集合完全一致（零写状态）。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    _write_chain(ws, proposal=MIGRATION_PROPOSAL_ID)
    before = _tree_files(ws)

    assert cmd_gene_compaction_status(_args(str(ws))) == 0

    assert _tree_files(ws) == before


def test_readonly_primitives_do_not_create_root(tmp_path):
    """L4 只读原语：根目录不存在时返回空，且不建目录。"""
    from agentnodes.foundation.storage.genome_store import (
        read_active_version_id,
        read_chain_versions,
    )

    root = tmp_path / "no-such-root"

    assert read_chain_versions(root) == []
    assert read_active_version_id(root) is None
    assert not root.exists()


# ── 4. 退化语义：读取失败 ────────────────────────────────────────────


def test_corrupt_chain_is_reported_not_crashed(tmp_path, capsys):
    """链损坏 ⇒ 文字警告「读取失败」，不抛栈、退出码仍是 0。"""
    ws = tmp_path / "ws"
    ws.mkdir()
    root = _genome_root(ws)
    root.mkdir(parents=True, exist_ok=True)
    (root / "chain.jsonl").write_text("{not json}\n", encoding="utf-8")

    assert cmd_gene_compaction_status(_args(str(ws))) == 0

    out = capsys.readouterr().out
    assert "读取失败" in out
    assert "未知" in out
    assert "不是「未迁移」" in out


# ── 5. CLI 接线 ──────────────────────────────────────────────────────


def test_cli_accepts_repeated_canonical_flag():
    """--an-workspace 可重复：给几次就是几个值。"""
    parser, _ = _build_parser()

    ns = parser.parse_args([
        "gene", "compaction-status",
        "--an-workspace", "A", "--an-workspace", "B",
    ])

    assert ns.workspace == ["A", "B"]


def test_cli_accepts_old_alias_and_keeps_both(capsys):
    """旧名 --workspace 仍可用、可重复，并给一次性弃用告警。"""
    parser, _ = _build_parser()

    ns = parser.parse_args([
        "gene", "compaction-status",
        "--workspace", "A", "--workspace", "B",
    ])

    assert ns.workspace == ["A", "B"]
    assert "[deprecated]" in capsys.readouterr().err


def test_cli_canonical_and_alias_accumulate():
    """新旧名混给时累积（append 语义，不互相覆盖）。"""
    parser, _ = _build_parser()

    ns = parser.parse_args([
        "gene", "compaction-status",
        "--an-workspace", "A", "--workspace", "B",
    ])

    assert ns.workspace == ["A", "B"]


def test_cli_help_hides_old_alias(capsys):
    """help 里只见 canonical，旧名不可见（hidden alias 契约）。"""
    parser, _ = _build_parser()

    with pytest.raises(SystemExit):
        parser.parse_args(["gene", "compaction-status", "--help"])

    out = capsys.readouterr().out
    assert "--an-workspace" in out
    assert "--workspace" not in out


def test_dispatch_routes_compaction_status(monkeypatch):
    """派发表把 compaction-status 派给 gene_status 的命令函数。"""
    import agentnodes.interfaces.cli.commands.gene_status as gs

    calls = []

    def _fake(args):
        calls.append(args)
        return 0

    monkeypatch.setattr(gs, "cmd_gene_compaction_status", _fake)
    args = SimpleNamespace(gene_command="compaction-status")

    assert _dispatch_gene(args, _build_parser()[1]) == 0
    assert calls and calls[0] is args


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
