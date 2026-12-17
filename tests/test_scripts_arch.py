# -*- coding: utf-8 -*-
"""scripts/arch/ 三个架构守卫工具的单元测试。

测试策略：**合成仓库**——用 tmp_path 造 src/agentnodes 最小结构 +
monkeypatch 工具模块的 ROOT/PKG_DIR 指向它，隔离且可控；同时各保留一个
对真实仓库的端到端断言（真实仓库当前状态即基准）。

工具退出码契约（scripts/README.md）：arch/ = 0 通过 · 1 发现问题。
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        name, SCRIPTS / "arch" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    # 必须先登记 sys.modules 再 exec_module：模块级 @dataclass 在装饰期会
    # 通过 sys.modules[cls.__module__] 反查模块命名空间，未登记时取到 None，
    # 报 `AttributeError: 'NoneType' object has no attribute '__dict__'`。
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


# ── check_dangling_imports ───────────────────────────────────────────


@pytest.fixture
def dangling_mod(tmp_path, monkeypatch):
    mod = _load("check_dangling_imports")
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    monkeypatch.setattr(mod, "PKG_DIR", str(tmp_path / "src" / "agentnodes"))
    return mod


def _mk_repo(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")


@pytest.fixture
def doc_refs_mod(tmp_path, monkeypatch):
    mod = _load("check_doc_code_refs")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "DOCS", tmp_path / "docs")
    monkeypatch.setattr(mod, "BASELINE", tmp_path / "baseline.json")
    monkeypatch.setattr(sys, "argv", ["check_doc_code_refs.py"])
    _mk_repo(tmp_path, {
        "src/example.py": "def example():\n    pass\n",
        "docs/example.md": "`example.py:1` `example`\n",
    })
    return mod


def test_doc_refs_missing_or_invalid_baseline_fails_without_writing(doc_refs_mod, capsys):
    assert doc_refs_mod.main() == 1
    assert not doc_refs_mod.BASELINE.exists()
    assert "cannot load" in capsys.readouterr().err
    doc_refs_mod.BASELINE.write_text('{"known_drift": "bad"}', encoding="utf-8")
    assert doc_refs_mod.main() == 1
    assert "invalid" in capsys.readouterr().err


def test_doc_refs_baseline_write_rejects_missing_docs(doc_refs_mod, tmp_path, monkeypatch):
    monkeypatch.setattr(doc_refs_mod, "DOCS", tmp_path / "missing")
    monkeypatch.setattr(sys, "argv", ["check_doc_code_refs.py", "--write-baseline"])
    assert doc_refs_mod.main() == 1
    assert not doc_refs_mod.BASELINE.exists()


def test_doc_refs_detects_new_drift_but_allows_baselined_drift(doc_refs_mod, tmp_path):
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    assert doc_refs_mod.main() == 0
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:0` `example`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 1
    doc_refs_mod.BASELINE.write_text(
        '{"known_drift": ["docs/example.md|example.py:0"]}', encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def _write_callform_repo(root: Path) -> None:
    """造一个最小仓库：src/example.py 里 def target() 在第 4 行。"""
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "src" / "example.py").write_text(
        "import os\n\n\ndef target():\n    return os.getcwd()\n",
        encoding="utf-8",
    )


def test_doc_refs_callform_detects_moved_symbol(doc_refs_mod, tmp_path):
    """引用后紧跟 `target(...)`，但被引行不在定义体内 -> 判漂移。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:1` `target()`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 1


def test_doc_refs_callform_accepts_correct_line(doc_refs_mod, tmp_path):
    """被引行正落在定义体内 -> 不判漂移。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:4` `target()`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_doc_refs_callform_injection_goes_red(doc_refs_mod, tmp_path, capsys):
    """R-019：门禁的价值 = 注入违规后会不会红。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:1` `target()`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 1
    out = capsys.readouterr().out
    assert "symbol_drift" in out
    assert "target" in out


def test_doc_refs_callform_skips_cross_file_symbol(doc_refs_mod, tmp_path):
    """符号在被引文件内无定义 -> 跳过（不猜），不判漂移。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:1` `elsewhere()`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_doc_refs_callform_not_adjacent_is_skipped(doc_refs_mod, tmp_path):
    """引用与调用形态之间夹正文 -> 不是同一个断言，跳过。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:1` 这里说明 `target()` 的用法\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_doc_refs_callform_table_column_is_skipped(doc_refs_mod, tmp_path):
    """表格不同列的符号不归本引用 -> 跳过。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "| `example.py:1` | `target()` |\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_doc_refs_callform_renamed_symbol_is_drift(doc_refs_mod, tmp_path):
    """改名漂移：`_target` 已无定义，但 `target` 在同文件内唯一存在。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:1` `_target()`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 1


def test_doc_refs_prev_symbol_detects_moved_symbol(doc_refs_mod, tmp_path):
    """符号写在引用左侧（表格形态）且已移位 -> 判漂移。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "| `target` | `example.py:1` |\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 1


def test_doc_refs_prev_symbol_injection_goes_red(doc_refs_mod, tmp_path, capsys):
    """R-019：反向取符号路径也要能注入违规变红。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "| `target` | `example.py:1` |\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 1
    out = capsys.readouterr().out
    assert "symbol_drift" in out
    assert "target" in out


def test_doc_refs_prev_symbol_accepts_correct_line(doc_refs_mod, tmp_path):
    """左侧符号正落在被引行上 -> 不判漂移。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "| `target` | `example.py:4` |\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_doc_refs_prev_symbol_not_adjacent_is_skipped(doc_refs_mod, tmp_path):
    """左侧符号与引用之间夹正文 -> 不是同一个断言，跳过。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "| `target` 这里说明 | `example.py:1` |\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_doc_refs_prev_symbol_stops_at_next_citation(doc_refs_mod, tmp_path):
    """左侧紧邻的是另一处引用 -> 那个符号不归本引用，跳过。"""
    _write_callform_repo(tmp_path)
    doc_refs_mod.BASELINE.write_text('{"known_drift": []}', encoding="utf-8")
    (tmp_path / "docs" / "example.md").write_text(
        "`example.py:2` `example.py:1`\n", encoding="utf-8"
    )
    assert doc_refs_mod.main() == 0


def test_cluster_count_detects_modified_value():
    mod = _load("check_cluster_counts")
    problems = []
    mod._check_box("example", (1, 2), "2 文件 10", (2, 10), problems)
    assert problems == []
    mod._check_box("example", (1, 2), "2 文件 11", (2, 10), problems)
    assert len(problems) == 1


def test_dangling_module_exists_true_false(dangling_mod, tmp_path):
    _mk_repo(tmp_path, {
        "src/agentnodes/apps/db.py": "x = 1\n",
        "src/agentnodes/apps/pkg/__init__.py": "",
    })
    assert dangling_mod.module_exists("agentnodes.apps.db")
    assert dangling_mod.module_exists("agentnodes.apps.pkg")  # 目录形
    assert not dangling_mod.module_exists("agentnodes.apps.missing")
    # 第三方模块不在本门禁范围（恒 True）
    assert dangling_mod.module_exists("pandas")


def test_dangling_detects_relative_levels(dangling_mod, tmp_path):
    """level 1/2/3 相对导入解析：只有指向缺失模块的报悬空。

    importer 在 kernel/gateway/service.py（包 kernel.gateway）：
      ..agent.tools   -> kernel.agent.tools（存在）
      ...apps.db      -> apps.db（存在）
      .missing_mod    -> kernel.gateway.missing_mod（悬空）
      ..nope          -> kernel.gateway.nope（悬空）
    """
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/agent/tools.py": "x = 1\n",
        "src/agentnodes/apps/db.py": "x = 1\n",
        "src/agentnodes/kernel/gateway/service.py": (
            "from ..agent.tools import ok\n"
            "from ...apps.db import ok2\n"
            "from .missing_mod import bad\n"
            "from ..nope import bad2\n"
        ),
    })
    bad = dangling_mod.scan(["src"])
    assert len(bad) == 2, bad
    assert all("gateway" in b for b in bad)


def test_dangling_absolute_missing_detected(dangling_mod, tmp_path):
    """绝对 import 指向不存在模块（搬迁改写漏网的形态）必报。"""
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/loop.py":
            "from agentnodes.core.agent import gone\n",  # core/ 已删除
    })
    bad = dangling_mod.scan(["src"])
    assert len(bad) == 1
    assert "core.agent" in bad[0]


def test_dangling_real_repo_clean():
    """端到端：真实仓库当前零悬空（基线状态，坏了说明有人搬包未收口）。"""
    mod = _load("check_dangling_imports")
    assert mod.scan(["src", "tests"]) == []


def test_dangling_detects_plain_import_alias(dangling_mod, tmp_path):
    """``import a.b.c as x`` 形式的悬空也必须报出。

    背景（2026-11-05）：批次 2 删掉 ``interfaces/api/routers/workflow.py`` 后，
    两个测试文件用 ``import agentnodes.interfaces.api.routers.workflow
    as wf`` 继续引用它。旧的 scan() 只遍历 ``ast.ImportFrom``，**完全不看**
    ``ast.Import``，于是门禁是绿的，而这 24 个用例在 fixture setup 期才炸
    （收集期不报错，所以连 collection 都看不出问题）。
    """
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/loop.py": (
            "import agentnodes.apps.gone as g\n"
        ),
        "src/agentnodes/apps/kept.py": "x = 1\n",
        "tests/test_x.py": (
            "import agentnodes.kernel.loop\n"
            "import agentnodes.apps.kept as k\n"
        ),
    })
    bad = dangling_mod.scan(["src", "tests"])
    assert len(bad) == 1, bad
    assert "apps.gone" in bad[0]
    assert "test_x.py" not in bad[0]  # 存在的模块不报


def test_dangling_detects_from_package_import_missing_name(dangling_mod, tmp_path):
    """``from <包> import <名字>``：包在、名字不在 → 也要报。

    背景（2026-11-05）：批次 2 删掉 ``interfaces/api/routers/workflow.py`` 后，
    ``tests/test_workflow_control_api.py`` 仍写
    ``from agentnodes.interfaces.api.routers import workflow``。
    宿主包 ``routers/`` 还在，旧门禁只解析 ``node.module``（= routers），
    看不出被 import 的**名字**已经消失 → 又一批 fixture 期才炸的用例。
    """
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/__init__.py": "",
        "src/agentnodes/kernel/kept.py": "x = 1\n",
        # 没有 kernel/gone.py —— 名字既不是子模块、也不在 __init__ 里
        "tests/test_x.py": (
            "from agentnodes.kernel import kept\n"
            "from agentnodes.kernel import gone\n"
        ),
    })
    bad = dangling_mod.scan(["src", "tests"])
    assert len(bad) == 1, bad
    assert "kernel.gone" in bad[0]


def test_dangling_package_name_from_init_is_not_reported(dangling_mod, tmp_path):
    """包 ``__init__.py`` 里绑定的名字（def/class/import）不算悬空。"""
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/__init__.py": (
            "from .reg import Registry\n"
            "VERSION = '1'\n"
            "class Base: pass\n"
            "def helper(): pass\n"
        ),
        "src/agentnodes/kernel/reg.py": "class Registry: pass\n",
        "tests/test_x.py": (
            "from agentnodes.kernel import Registry, VERSION, Base, helper\n"
        ),
    })
    assert dangling_mod.scan(["src", "tests"]) == []


def test_dangling_exempt_marker_allows_expected_failure(dangling_mod, tmp_path):
    """``# dangling-import: ok`` 豁免：断言 import 会失败的测试不该被报。

    场景：``with pytest.raises(ImportError): from pkg import gone`` ——
    那个名字本就不该存在，门禁报它就是误报。
    """
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/__init__.py": "",
        "tests/test_x.py": (
            "from agentnodes.kernel import gone  # dangling-import: ok\n"
        ),
    })
    assert dangling_mod.scan(["src", "tests"]) == []


# ── check_dangling_imports --layers ──────────────────────────────────


def test_layer_matrix_module_is_importable():
    """共享层定义模块可独立加载（两个门禁的唯一事实源）。"""
    spec = importlib.util.spec_from_file_location(
        "layer_matrix", SCRIPTS / "arch" / "layer_matrix.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.ORDER == ["L1", "L2", "L3", "L4"]
    assert mod.layer_of("agentnodes.kernel.agent") == "L3"
    assert mod.layer_of("agentnodes.apps.study") == "L2"


def test_layers_output_matches_gate(tmp_path, monkeypatch, capsys):
    """``--layers`` 报的 L3→L2 必须与 test_layer_matrix 的 _collect 一致。

    这是本开关存在的全部意义：同一张表、同一套算法 → 两个门禁不可能
    给出不同的数字。若这条测试失败，说明有人复制了第二份层归属表。
    """
    # 不能假设 sys.path 已含 scripts/arch——单独跑本文件时并没有。
    sys.path.insert(0, str(SCRIPTS / "arch"))
    import layer_matrix as lm
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    import test_layer_matrix as tlm

    gate_viol, _ = tlm._collect()
    script_viol, _ = lm.collect(tlm.SRC)

    for cluster in ("L3>L2", "L4>L2", "L4>L3", "L3>L1", "L2>L1"):
        assert script_viol.get(cluster, 0) == gate_viol.get(cluster, 0), (
            f"{cluster} 两个门禁不一致：script={script_viol.get(cluster, 0)} "
            f"gate={gate_viol.get(cluster, 0)}"
        )


def test_layers_mode_reports_l3l2(tmp_path, monkeypatch, capsys):
    """合成仓库：L3 模块 import L2 → --layers 应报 L3→L2 = 1。"""
    _mk_repo(tmp_path, {
        "src/agentnodes/__init__.py": "",
        "src/agentnodes/kernel/__init__.py": "",
        "src/agentnodes/kernel/agent/__init__.py": "",
        "src/agentnodes/kernel/agent/tool.py": (
            "from agentnodes.apps.db import get_conn\n"
        ),
        "src/agentnodes/apps/__init__.py": "",
        "src/agentnodes/apps/db.py": "def get_conn(): pass\n",
    })
    mod = _load("check_dangling_imports")
    mod.PKG_DIR = str(tmp_path / "src" / "agentnodes")

    # 直接驱动共享实现，避免依赖 ROOT 的全局状态
    sys.path.insert(0, str(SCRIPTS / "arch"))
    import layer_matrix as lm
    viol, _ = lm.collect(Path(mod.PKG_DIR))
    assert viol.get("L3>L2", 0) == 1, f"实测 {dict(viol)}"


def test_layers_mode_exit_code_on_real_repo():
    """真实仓库 --layers 出口：L3→L2=0 但有 3 条别的上行（seam 触点）。"""
    mod = _load("check_dangling_imports")
    rc = mod.report_layers()
    # 上行总数 > 0（L2>L1=1 + L3>L1=2），故 exit 1；但 L3→L2 必须是 0。
    import layer_matrix as lm
    viol, _ = lm.collect(Path(mod.PKG_DIR))
    assert viol.get("L3>L2", 0) == 0
    assert rc == (1 if sum(viol.values()) else 0)


# ── sync_architecture_diagram ────────────────────────────────────────
#
# 用户要求「每次大的修改后自动更新架构图」。手工记得更新不可靠——本仓库
# 出现过「图上写 46 条违规、实际 0」这种过时 6 个版本的情况。这条测试把
# 「图与代码一致」变成 CI 断言：任何增删包、搬模块的改动若没同步图，
# 这里就会红。


def test_architecture_diagram_matches_code():
    """架构图上的层体量与跨层边数必须与 AST 实测一致。"""
    mod = _load("sync_architecture_diagram")
    ok, report = mod.check()
    assert ok, (
        "架构图已过时，请更新 docs/architecture-diagram.html：\n"
        + "\n".join(report)
    )


def test_architecture_diagram_structurally_valid():
    """图本身的结构问题（标签错配 / 未转义 & / rect 越界）单独断言。

    与上一测试分开：那条测「数据是否过时」（更新图就能修），这条测
    「图是否坏掉」（手误改坏 HTML 才会红），失败含义不同。
    """
    mod = _load("sync_architecture_diagram")
    _ok, report = mod.check()
    text = "\n".join(report)
    assert "[X] HTML 结构" not in text, text
    assert "[X] 未转义 &" not in text, text
    assert "[X] rect 越界" not in text, text


def test_architecture_diagram_write_is_idempotent(monkeypatch):
    """``--write`` 回写后图必须与代码一致，且**再写一次不改任何字节**。

    幂等是 --write 可信的前提：每次大改后无脑跑一次即可，不该越写越乱。
    """
    mod = _load("sync_architecture_diagram")
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])
    before = mod.DIAGRAM.read_text(encoding="utf-8")
    try:
        ok, report = mod.write()
        assert ok, "\n".join(report)
        after = mod.DIAGRAM.read_text(encoding="utf-8")
        # 幂等：第二次写入不应产生任何变化
        ok2, report2 = mod.write()
        assert ok2, "\n".join(report2)
        assert mod.DIAGRAM.read_text(encoding="utf-8") == after
        # 回写后必须与代码一致
        ok3, report3 = mod.check()
        assert ok3, "\n".join(report3)
    finally:
        mod.DIAGRAM.write_text(before, encoding="utf-8")


def test_architecture_diagram_write_fixes_stale_numbers(tmp_path, monkeypatch):
    """合成一张**过时**的图：--write 应把数字改成 AST 实测值。

    这条把「用户要求每次大改后自动更新架构图」变成可执行断言 ——
    以前这一步靠人记得手改数字（错过一次就红一次）。
    """
    mod = _load("sync_architecture_diagram")
    real = mod.DIAGRAM.read_text(encoding="utf-8")
    stale = real.replace("466 文件", "999 文件").replace(
        "L1→L2 91", "L1→L2 7").replace("104,185", "1,234")
    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_text(stale, encoding="utf-8")
    monkeypatch.setattr(mod, "DIAGRAM", tmp)
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])

    ok, report = mod.write()
    assert ok, "\n".join(report)
    fixed = tmp.read_text(encoding="utf-8")
    assert "999 文件" not in fixed
    assert "L1→L2 7 " not in fixed
    ok2, report2 = mod.check(text=fixed)
    assert ok2, "\n".join(report2)


def test_sync_write_refuses_when_src_dirty(tmp_path, monkeypatch):
    """src/ 有未提交改动时，架构图 --write 必须**拒写**：图一个字节都不许动。

    **回归锁**：--write 的实测口径取自当前工作树。若 src/ 脏着还照写，
    写进图里的数字含并行会话尚未提交的改动 —— 随后只提交图、不提交 src，
    图就会比提交树多出若干行（bd93747a 那次 6 行漂移的同族问题）。
    """
    mod = _load("sync_architecture_diagram")
    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_text(
        mod.DIAGRAM.read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(mod, "DIAGRAM", tmp)
    monkeypatch.setattr(
        mod, "_dirty_src_files",
        lambda: ["src/agentnodes/kernel/agent/loop/core.py"],
    )

    before = tmp.read_bytes()
    ok, report = mod.write()
    assert not ok, "src/ 脏却报告写成功"
    text = "\n".join(report)
    assert "拒绝回写" in text, text
    assert "src/agentnodes/kernel/agent/loop/core.py" in text, (
        f"报错未点名脏文件：{text}"
    )
    assert tmp.read_bytes() == before, "拒写却动了架构图"


def test_sync_check_mode_still_reports_when_src_dirty(monkeypatch, capsys):
    """src/ 脏时，只读检查仍要**照常报告**（那是事实），只多一行提示。

    退出码语义不变；提示只是提醒读者「实测」含在途改动，别把它当成提交树的值。
    """
    mod = _load("sync_architecture_diagram")
    monkeypatch.setattr(
        mod, "_dirty_src_files",
        lambda: ["src/agentnodes/kernel/agent/loop/core.py"],
    )

    rc = mod.main([])
    out = capsys.readouterr().out
    assert "src/ 有未提交改动" in out, f"缺脏树提示：{out}"
    assert "src/agentnodes/kernel/agent/loop/core.py" in out, out
    # 退出码语义不变：图与代码是否一致仍由 check() 决定
    expected = 0 if mod.check()[0] else 1
    assert rc == expected, f"退出码语义变了：rc={rc} 期望 {expected}"


# ── check_path_literals ──────────────────────────────────────────────


@pytest.fixture
def literals_mod(tmp_path, monkeypatch):
    mod = _load("check_path_literals")
    monkeypatch.setattr(mod, "ROOT", str(tmp_path))
    return mod


def test_literals_core_segment_detected(literals_mod, tmp_path):
    _mk_repo(tmp_path, {
        "src/agentnodes/kernel/swarm.py":
            # 合成内容含原始 pattern——本文件行加豁免（扫描器只看测试文件物理行）
            'presets = Path(__file__).parent / "core" / "swarm" / "presets"\n'  # path-literal: ok
            ,
    })
    bad = literals_mod.scan(set())
    assert len(bad) == 1
    assert "core" in bad[0]


def test_literals_invalid_layer_detected(literals_mod, tmp_path):
    _mk_repo(tmp_path, {
        "tests/test_x.py":
            'p = Path(__file__).parent / "src" / "agentnodes" / "api" / "routers"\n'  # path-literal: ok
            ,
    })
    bad = literals_mod.scan(set())
    assert len(bad) == 1
    assert '层段 "api"' in bad[0]


def test_literals_valid_layer_and_exempt_mark(literals_mod, tmp_path):
    _mk_repo(tmp_path, {
        # templates 是合法层段；core 行有豁免标记
        "tests/test_ok.py": (
            't = base / "agentnodes" / "templates"\n'
            'c = base / "core" / "swarm"  # path-literal: ok\n'
        ),
    })
    assert literals_mod.scan(set()) == []


def test_literals_allow_flag(literals_mod, tmp_path):
    # 豁免标记必须进入"被写入合成仓库的文件内容"——扫描器扫物理文件的行为
    _mk_repo(tmp_path, {
        "tests/test_x.py":
            'p = base / "agentnodes" / "api"  # path-literal: ok\n',
    })
    assert literals_mod.scan({"api"}) == []
    assert literals_mod.scan(set()) == []


def test_literals_real_repo_clean():
    mod = _load("check_path_literals")
    assert mod.scan(set()) == []


# ── check_kernel_nouns ───────────────────────────────────────────────
#
# 为什么必须在这里也钉一道：该门禁原来只在 scripts/batch_gate.cmd 里跑，
# 而 batch_gate 是**手动**的、CI 也不调用它。2026-11-14 的 6f3e727c 把
# 量化算法放进 kernel/algo（51 处业务名词），红线潜伏 2 天无人发现——
# 全量 pytest 一直全绿，因为没有任何用例扫过 kernel 名词。
# 这组用例补的就是那条防线的②（R-019：门禁的价值 = 违反时会不会红）。


def test_kernel_nouns_selftest_passes():
    """门禁自带的 5 条自检必须过（含驼峰切词 / 注释豁免 / 字面量命中）。"""
    mod = _load("check_kernel_nouns")
    assert mod._selftest() == 0


def test_kernel_nouns_real_repo_clean():
    """真实仓库的 kernel/ **必须**零业务名词命中。

    失败意味着有人往 kernel 里加入了量化域名词（factor / backtest /
    sharpe / calmar / drawdown / portfolio / ohlcv / ticker ...）。
    正确处置是把它迁到 apps/（业务层），而不是往 EXEMPT_FILES 里加豁免。
    """
    mod = _load("check_kernel_nouns")
    hits = mod.scan_tree(mod.KERNEL, mod.BUSINESS_NOUNS,
                         exempt_files=mod.EXEMPT_FILES,
                         exempt_lines=mod.EXEMPT_LINES)
    detail = "\n".join(str(h) for h in hits[:20])
    assert hits == [], (
        f"kernel/ 出现 {len(hits)} 处业务名词（门禁红）：\n{detail}\n"
        f"→ 迁到 apps/，不要加豁免"
    )


def test_kernel_nouns_scan_detects_injected_violation(tmp_path):
    """R-019 反向检验：注入一条违规，门禁**必须**命中。

    没有这条，`test_kernel_nouns_real_repo_clean` 可能因为扫描器静默失效
    而变成恒真的空断言（R-009「禁止空集合通过」）。
    """
    mod = _load("check_kernel_nouns")
    (tmp_path / "bad_module.py").write_text(
        "def _validate_backtest(x):\n    return x\n", encoding="utf-8")
    hits = mod.scan_tree(tmp_path, mod.BUSINESS_NOUNS,
                         exempt_files={}, exempt_lines={})
    assert hits, "注入 backtest 后门禁未命中——扫描器已失效"
    assert any(h.noun == "backtest" for h in hits)


# ── check_framework_numbers ──────────────────────────────────────────
#
# 为什么需要：docs/框架与理念 · v1.1.html 里 4 处体量快照（L1 108 / L2 15 /
# L3 189 / L4 59 文件）在 3 周内全部被现实推翻，而**没有任何脚本或 CI 校验
# 它** —— 没人发现。这个门禁把 v1.2 的体量数字钉在代码上。


def test_framework_numbers_real_repo_consistent():
    """框架文档（v1.2）的层体量数字必须与代码实测一致。

    失败时不要改数字凑绿——先判断是「代码真的变了」还是「文档写错了」，
    然后两者对齐（`check_framework_numbers.py` 会打印两列供对照）。
    """
    mod = _load("check_framework_numbers")
    assert mod.DOC.exists(), f"缺少框架文档 {mod.DOC}"
    # 必须显式 --strict：脚本默认口径是 warn（有偏差也返回 0），
    # 用默认口径断言等于把「数字钉在代码上」这道断言悄悄放空。
    assert mod.main(["--strict"]) == 0


def test_framework_numbers_parses_layer_rows():
    """解析器本身要能读出 4 层 + 合计（否则上一条会退化成空断言）。"""
    mod = _load("check_framework_numbers")
    text = mod.DOC.read_text(encoding="utf-8", errors="replace")
    rows = mod._doc_rows(text)
    assert rows is not None, "解析不出层体量表"
    assert set(rows) == {"L1", "L2", "L3", "L4"}, f"层不全: {sorted(rows)}"
    for layer, (files, lines) in rows.items():
        assert files > 0 and lines > 0, f"{layer} 读到了 0：{files}/{lines}"


def test_framework_numbers_html_anchors_present():
    """HTML 侧必须存在 5 个 data-fw 锚点（md 与 HTML 是同一批数字的两种呈现）。"""
    mod = _load("check_framework_numbers")
    assert mod.HTML.exists(), f"缺少 {mod.HTML}"
    text = mod.HTML.read_text(encoding="utf-8", errors="replace")
    rows = mod._html_rows(text)
    assert set(rows) == {"L1", "L2", "L3", "L4", "total"}, (
        f"HTML 锚点不全: {sorted(rows)}（期望 4 层 + total）"
    )
    for key, (files, lines) in rows.items():
        assert files > 0 and lines > 0, f"HTML {key} 读到了 0：{files}/{lines}"


def test_framework_numbers_html_cross_layer_edges_match_measured():
    """框架 HTML 的跨层边数必须与实测一致。

    **回归锁**：这一行与 `data-fw="total"` 在同一句里，total 由脚本同步、
    边数却既无人回写也无人校验 —— 于是它静默停在 2026-12-07 的快照
    （L1→L3 152 / L1→L4 75 / L2→L4 21 / L3→L4 109，实测 153/86/23/121）。
    本条把它钉在代码上。
    """
    mod = _load("check_framework_numbers")
    assert mod.HTML.exists(), f"缺少 {mod.HTML}"
    text = mod.HTML.read_text(encoding="utf-8", errors="replace")
    got = mod._html_edges(text)
    assert got is not None, "解析不出「跨层边：…」行"
    measured = mod._cross_layer_edges()
    assert set(got) == set(mod.EDGE_PAIRS), (
        f"跨层边对不全：{sorted(got)}（期望 {sorted(mod.EDGE_PAIRS)}）"
    )
    for src, dst in mod.EDGE_PAIRS:
        want = measured.get((src, dst), 0)
        assert got[(src, dst)] > 0, f"{src}→{dst} 读到了 0"
        assert got[(src, dst)] == want, (
            f"{src}→{dst}：文档写 {got[(src, dst)]}，实测 {want}"
        )


def test_framework_numbers_detects_cross_layer_edge_drift():
    """注入一条过期边数，门禁必须报出来（否则这行还能继续静默腐烂）。

    门禁的价值 = 注入违规后会不会红，不是「当前 0 违规」。
    """
    mod = _load("check_framework_numbers")
    text = mod.HTML.read_text(encoding="utf-8", errors="replace")
    got = mod._html_edges(text)
    assert got is not None, "解析不出「跨层边：…」行"
    measured = mod._cross_layer_edges()
    src, dst = "L1", "L3"
    old = f"{src}→{dst} {got[(src, dst)]}"
    new = f"{src}→{dst} {measured.get((src, dst), 0) + 1}"
    tampered = text.replace(old, new)
    assert tampered != text, f"注入失败：没找到要篡改的那条边数（{old}）"
    problems = mod._check_html_edges(tampered, measured)
    assert any(f"{src}→{dst}" in p for p in problems), (
        f"篡改后门禁没报：{problems}"
    )


# ── check_framework_numbers --write（仓内回写路径）──────────────────────────
#
# 为什么需要：框架 md + 框架 html 的体量数字原先**只查不修** —— 仓内没有任何
# 写回工具，能改这两个文件的脚本在 gitignore 的 tmp/ 下（不在版本控制内，
# 且多数带硬编码旧数字，误跑会静默写坏文档）。数字因此只能靠人手改，
# 而人改的数字没有任何口径保证：上一提交 bd93747a 就是「在探针代码仍在树上
# 时」同步的数字，提交前移除探针 ⇒ tip 上文档比提交树多 6 行。
#
# 本组把「仓内有可复现的写回路径」钉成可执行断言。


def _framework_md_fixture() -> str:
    """合成一份层体量表（数字是错的，等 --write 改成实测值）。"""
    return (
        "| L1 | `interfaces/` | 1 | 1,000 | a|\n"
        "| L2 | `apps/` | 1 | 1,000 | b|\n"
        "| L3 | `kernel/` | 1 | 1,000 | c|\n"
        "| L4 | `foundation/` | 1 | 1,000 | d|\n"
        "| — | **合计** | **4** | **4000** | e|\n"
    )


def _framework_html_fixture() -> str:
    """合成 5 个 data-fw 锚点 + 一行跨层边（数字都是错的）。"""
    rows = "".join(
        f'<span class="st" data-fw="{k}">1 文件 · 1000 行</span>\n'
        for k in ("L1", "L2", "L3", "L4")
    )
    edges = " · ".join(
        f"{a}→{b} 1"
        for a, b in (
            ("L1", "L2"), ("L1", "L3"), ("L1", "L4"),
            ("L2", "L3"), ("L2", "L4"), ("L3", "L4"),
        )
    )
    return (
        rows
        + '<b data-fw="total">4 文件 · 4000 行</b>\n'
        + f"跨层边：{edges} ·\n"
    )


def _digits_only(s: str) -> str:
    """去掉所有数字 —— 用于证明两个版本只差在数字上。"""
    return "".join(ch for ch in s if not ch.isdigit())


def test_framework_numbers_write_refreshes_stale_numbers(tmp_path, monkeypatch):
    """--write 必须把 md 表格行、md 合计行、HTML 5 个锚点全部刷成实测值。

    **回归锁**：写回路径存在之前，这 9 处数字只能人手改 —— 手改没有口径保证
    （bd93747a 那次 6 行漂移就是这么来的）。本条断言「写完 = 实测」。
    """
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])


    ok, report = mod.write()
    assert ok, "\n".join(report)

    actual = mod._layer_totals()
    total_files = sum(v["files"] for v in actual.values())
    total_lines = sum(v["lines"] for v in actual.values())
    expect = {k: (v["files"], v["lines"]) for k, v in actual.items()}

    rows = mod._doc_rows(doc.read_text(encoding="utf-8"))
    assert rows is not None
    assert {k: rows[k] for k in expect} == expect, (
        f"md 层体量行未刷成实测值：{rows}"
    )

    text = doc.read_text(encoding="utf-8")
    assert f"**{total_files}**" in text and f"**{total_lines}**" in text, (
        "md 合计行未刷成实测值"
    )

    anchors = mod._html_rows(html.read_text(encoding="utf-8"))
    assert anchors["total"] == (total_files, total_lines), (
        f"HTML total 锚点未刷成实测值：{anchors['total']}"
    )
    assert {k: anchors[k] for k in expect} == expect, (
        f"HTML 层锚点未刷成实测值：{anchors}"
    )

    measured = mod._cross_layer_edges()
    edges = mod._html_edges(html.read_text(encoding="utf-8"))
    assert edges is not None, "回写后 HTML 里的跨层边行不见了"
    for src, dst in mod.EDGE_PAIRS:
        want = measured.get((src, dst), 0)
        assert edges[(src, dst)] == want, (
            f"HTML 跨层边 {src}→{dst} 未刷成实测值：{edges[(src, dst)]}"
        )


def test_framework_numbers_write_changes_only_digits(tmp_path, monkeypatch):
    """--write 只许换数字：版式、文案、其它表格行一字不动。"""
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])


    before_doc = doc.read_text(encoding="utf-8")
    before_html = html.read_text(encoding="utf-8")
    ok, report = mod.write()
    assert ok, "\n".join(report)

    after_doc = doc.read_text(encoding="utf-8")
    after_html = html.read_text(encoding="utf-8")

    assert len(before_doc.splitlines()) == len(after_doc.splitlines())
    assert len(before_html.splitlines()) == len(after_html.splitlines())
    for old, new in zip(before_doc.splitlines(), after_doc.splitlines()):
        if old != new:
            assert _digits_only(old) == _digits_only(new), (
                f"md 改动不只涉及数字：\n  旧 {old}\n  新 {new}"
            )
    for old, new in zip(before_html.splitlines(), after_html.splitlines()):
        if old != new:
            assert _digits_only(old) == _digits_only(new), (
                f"HTML 改动不只涉及数字：\n  旧 {old}\n  新 {new}"
            )


def test_framework_numbers_write_is_idempotent(tmp_path, monkeypatch):
    """连续两次 --write，第二次必须零改动（幂等）。"""
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])


    ok, _ = mod.write()
    assert ok
    doc_once = doc.read_bytes()
    html_once = html.read_bytes()

    ok2, report2 = mod.write()
    assert ok2, "\n".join(report2)
    assert doc.read_bytes() == doc_once, "第二次 --write 又改了 md"
    assert html.read_bytes() == html_once, "第二次 --write 又改了 html"


def test_framework_numbers_write_preserves_crlf(tmp_path, monkeypatch):
    """写回不得把文件的换行风格改掉（整文件行尾 diff = 污染）。"""
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_bytes(_framework_md_fixture().replace("\n", "\r\n").encode("utf-8"))
    html.write_bytes(_framework_html_fixture().replace("\n", "\r\n").encode("utf-8"))
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])


    ok, report = mod.write()
    assert ok, "\n".join(report)
    for path in (doc, html):
        raw = path.read_bytes()
        assert raw.count(b"\n") - raw.count(b"\r\n") == 0, (
            f"{path.name} 出现了 lone LF —— 换行风格被写坏了"
        )


def test_framework_numbers_write_refuses_when_row_shape_changed(tmp_path, monkeypatch):
    """层体量行的形态变了（改过版式）时，--write 必须**拒写**，不能写半路坏文件。

    数字改不动时最容易的下场是「写了一半」：一半是新的、一半还是旧的，
    门禁照样判红，还白改一版。本条要求：形态不符 ⇒ 不写、报错。
    """
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    # L3 行的目录名带连字符 ⇒ 不再是 `[a-z_]+/` 形态 ⇒ 这一行改不动
    doc.write_text(
        _framework_md_fixture().replace("`kernel/`", "`kernel-core/`"),
        encoding="utf-8",
    )
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])


    before = doc.read_bytes()
    before_html = html.read_bytes()
    ok, report = mod.write()
    assert not ok, "形态不符却报告写成功"
    assert any("复核" in line for line in report), "\n".join(report)
    assert doc.read_bytes() == before, "拒写却动了 md"
    assert html.read_bytes() == before_html, "拒写却动了 html"


def test_framework_numbers_check_mode_is_read_only(tmp_path, monkeypatch):
    """默认（无 --write）必须是只读的：数字有偏差也不许改文档。"""
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    # 脏树护栏由独立用例覆盖；这里固定成「干净」，
    # 免得本用例的结果取决于跑测试时工作树的状态。
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])


    before = doc.read_bytes()
    before_html = html.read_bytes()
    # 默认口径 = warn：数字错也返回 0，但偏差必须照常报出来。
    rc = mod.main()
    assert rc == 0, "默认 warn 口径不该失败"
    assert doc.read_bytes() == before, "检查模式竟改了 md"
    assert html.read_bytes() == before_html, "检查模式竟改了 html"
    # --strict 口径 = 硬失败；两种口径都必须只读。
    rc = mod.main(["--strict"])
    assert rc == 1, "数字明显是错的，--strict 口径却判绿"
    assert doc.read_bytes() == before, "--strict 检查模式竟改了 md"
    assert html.read_bytes() == before_html, "--strict 检查模式竟改了 html"

def test_framework_numbers_write_refuses_when_src_dirty(tmp_path, monkeypatch):
    """src/ 有未提交改动时，--write 必须**拒写**：一个文件都不许动。

    **回归锁**：--write 的实测口径取自当前工作树。若 src/ 脏着还照写，
    写进去的数字含并行会话尚未提交的改动 —— 随后只提交文档、不提交 src，
    文档就会比提交树多出若干行（bd93747a 那次 6 行漂移的同族问题）。
    """
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    monkeypatch.setattr(
        mod, "_dirty_src_files",
        lambda: ["src/agentnodes/kernel/agent/loop/core.py"],
    )

    before = doc.read_bytes()
    before_html = html.read_bytes()
    ok, report = mod.write()
    assert not ok, "src/ 脏却报告写成功"
    text = "\n".join(report)
    assert "拒绝回写" in text, text
    assert "src/agentnodes/kernel/agent/loop/core.py" in text, (
        f"报错未点名脏文件：{text}"
    )
    assert doc.read_bytes() == before, "拒写却动了 md"
    assert html.read_bytes() == before_html, "拒写却动了 html"


def test_framework_numbers_check_mode_still_reports_when_src_dirty(
    tmp_path, monkeypatch, capsys
):
    """src/ 脏时，只读检查仍要**照常报告偏差**（那是事实），只多一行提示。

    退出码按口径分：默认 warn 返回 0（偏差照报），--strict 才返回 1；
    提示只是提醒读者「实测」列含在途改动，别把它当成提交树的值。
    """
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    monkeypatch.setattr(
        mod, "_dirty_src_files",
        lambda: ["src/agentnodes/kernel/agent/loop/core.py"],
    )

    before = doc.read_bytes()
    before_html = html.read_bytes()
    rc = mod.main()
    out = capsys.readouterr().out
    assert rc == 0, "默认 warn 口径不该失败"
    assert "体量数字与代码不一致" in out, out
    assert "src/ 有未提交改动" in out, f"缺脏树提示：{out}"
    assert doc.read_bytes() == before, "检查模式竟改了 md"
    assert html.read_bytes() == before_html, "检查模式竟改了 html"
    # --strict 口径：同样的偏差 + 同样的脏树提示，但失败。
    rc = mod.main(["--strict"])
    out = capsys.readouterr().out
    assert rc == 1, "数字明显是错的，--strict 口径却判绿"
    assert "体量数字与代码不一致" in out, out
    assert "src/ 有未提交改动" in out, f"缺脏树提示：{out}"
    assert doc.read_bytes() == before, "--strict 检查模式竟改了 md"
    assert html.read_bytes() == before_html, "--strict 检查模式竟改了 html"


def test_framework_numbers_strict_and_warn_report_same_drift(
    tmp_path, monkeypatch, capsys
):
    """注入验证（R-019）：默认 warn 与 --strict 报的是**同一批偏差**，只差退出码。

    **为什么要两种口径**：体量数字在并行窗口必然漂（别的会话正在改 `src/`），
    此时硬失败会把整条流水线卡死；但提交前 / CI 又必须硬失败。所以两种口径
    跑**同一套比对**、都照常打印偏差，只在退出码上分道：默认 0，--strict 1。

    **回归锁**：若有人把 --strict 实现成「另一套比对逻辑」，两边报的偏差就会
    不一致 ⇒ 门禁与 CI 会看到不同的世界。
    """
    mod = _load("check_framework_numbers")
    doc = tmp_path / "framework.md"
    html = tmp_path / "framework.html"
    doc.write_text(_framework_md_fixture(), encoding="utf-8")
    html.write_text(_framework_html_fixture(), encoding="utf-8")
    monkeypatch.setattr(mod, "DOC", doc)
    monkeypatch.setattr(mod, "HTML", html)
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])

    before = doc.read_bytes()
    before_html = html.read_bytes()

    rc_warn = mod.main()
    out_warn = capsys.readouterr().out
    rc_strict = mod.main(["--strict"])
    out_strict = capsys.readouterr().out

    assert rc_warn == 0, "默认 warn 口径不该失败"
    assert rc_strict == 1, "--strict 口径必须失败"
    # 两种口径报的偏差条数一致（同一套比对逻辑）。
    n_warn = out_warn.count("    · ")
    n_strict = out_strict.count("    · ")
    assert n_warn > 0, f"注入的数字错误没被报出来：{out_warn}"
    assert n_warn == n_strict, f"两种口径报的偏差条数不同：{n_warn} vs {n_strict}"
    # 偏差要指出位置（哪一层、文档写了多少、实测多少）。
    assert "L1" in out_strict, out_strict
    assert "interfaces/" in out_strict, out_strict
    # warn 口径要明说「不失败」，并给出提交前的复核命令。
    assert "不失败" in out_warn, out_warn
    assert "--strict" in out_warn, out_warn
    # 两种口径都必须只读。
    assert doc.read_bytes() == before, "检查模式竟改了 md"
    assert html.read_bytes() == before_html, "检查模式竟改了 html"


# ── graph_layer_audit ────────────────────────────────────────────────


@pytest.fixture
def graph_mod():
    return _load("graph_layer_audit")


def _edge(rel, src_id, tgt_id, src_file, **kw):
    e = {"relation": rel, "source": src_id, "target": tgt_id,
         "source_file": src_file}
    e.update(kw)
    return e


def test_graph_audit_matrix_and_residual(graph_mod):
    """合成图：矩阵按符号定义层统计；core/ 边进残留；import 无关边不计数。"""
    g = {
        "nodes": [
            {"id": "s1", "source_file": "src/agentnodes/kernel/agent/loop.py"},
            {"id": "t1", "source_file": "src/agentnodes/apps/study/runner.py"},
            {"id": "t2", "source_file": "src/agentnodes/core/legacy.py"},
            {"id": "t3", "source_file": "src/agentnodes/foundation/llm/config.py"},
            {"id": "noise", "source_file": "src/agentnodes/kernel/x.py"},
        ],
        "edges": [
            # kernel -> apps：一条 import 符号级边
            _edge("imports", "s1", "t1", "src/agentnodes/kernel/agent/loop.py"),
            # foundation -> apps：另一条
            _edge("imports_from", "t3", "t1", "src/agentnodes/foundation/llm/config.py"),
            # core 残留：无论方向
            _edge("imports", "s1", "t2", "src/agentnodes/kernel/agent/loop.py"),
            # 非 import 关系：不进矩阵
            _edge("calls", "s1", "t1", "src/agentnodes/kernel/agent/loop.py"),
            # 同层：不计
            _edge("imports", "t3", "t3", "src/agentnodes/foundation/llm/config.py"),
        ],
    }
    matrix, residual, indeg, nodes = graph_mod.audit(g)
    assert matrix[("L3", "L2")] == 1
    assert matrix[("L4", "L2")] == 1
    assert matrix[("L3", "L4")] == 0  # calls 边不进 import 矩阵
    assert sum(residual.values()) == 1
    # residual 按 source 端文件记账（谁 import 了 core/ 里的东西，谁被点名）
    assert "src/agentnodes/kernel/agent/loop.py" in residual
    # indeg 含 calls：imports + imports_from + calls 都指向 t1
    assert indeg["t1"] == 3


def test_graph_audit_layer_of_boundaries(graph_mod):
    f = graph_mod.layer_of
    assert f("src/agentnodes/interfaces/api/app.py") == "L1"
    assert f("src\\agentnodes\\apps\\db.py") == "L2"   # Windows 分隔符
    assert f("src/agentnodes/kernel/gateway/x.py") == "L3"
    assert f("src/agentnodes/foundation/llm/config.py") == "L4"
    assert f("src/agentnodes/core/anything.py") == "CORE!"
    assert f("docs/x.md") is None

# ── batch_gate 步号分母与 OpenAPI 漂移检查接线 ───────────────────────────
#
# 2026-12-08：OpenAPI 漂移检查只在 CI 跑，本地 batch_gate 不含它 ⇒ 本地
# 全绿时仓里可能已存在契约漂移（实测：改一处端点 docstring 后本地门禁无
# 提示，CI 才红）。本组用例把步数 / 分母 / 接线钉住。


def _batch_gate_text() -> str:
    return (SCRIPTS / "batch_gate.cmd").read_text(encoding="utf-8")


def test_batch_gate_step_numbers_are_contiguous_with_matching_denominator():
    """编号步骤必须 1..N 连续，且 echo 与 REM 头的分母都等于 N。

    步号与分母分两处书写（REM 头 + echo 行）——改一处忘另一处就会出现
    "[9/17]" 这种对不上的输出，这里把两者钉在一起。
    """
    text = _batch_gate_text()
    echo = re.findall(r"(?m)^echo \[(\d+)/(\d+)\]", text)
    assert echo, "batch_gate.cmd 里找不到编号步骤的 echo 行"
    nums = [int(a) for a, _ in echo]
    assert nums == list(range(1, len(nums) + 1)), f"步号不连续: {nums}"
    n = len(nums)
    assert {b for _, b in echo} == {str(n)}, "echo 分母与步骤数不一致"
    for a, b in re.findall(r"(?m)^REM --- step (\d+)/(\d+):", text):
        assert b == str(n), f"REM 头分母 {b} 与步骤数 {n} 不一致"
        assert 1 <= int(a) <= n


def test_batch_gate_wires_openapi_drift_check():
    """OpenAPI 快照漂移检查必须接进本地门禁。

    CI 跑它（tests.yml 的 architecture-gates）；本地不跑 ⇒ 改一处端点
    docstring 就能让 webui/frontend/openapi.json 过期而本地门禁全绿。
    """
    text = _batch_gate_text()
    assert "export_openapi.py --check" in text
    assert ":step_openapi" in text


def test_openapi_export_is_independent_of_frontend_build(tmp_path):
    """导出的 API 面不得随「前端是否已构建」而变。

    **回归锁**：else 分支（无 webui/static，即 CI 的条件）的根路由曾缺少
    @@include_in_schema=False@@，于是「无前端构建」比「前端已构建」多一条
    @@"/"@@；committed openapi.json 是「前端已构建」时生成的，于是 openapi
    门禁（batch_gate 第 18 步 / CI）在 CI 上必红。

    本条把两条分支都导一遍，断言：
    1. 两条分支导出的 paths 完全相同（与构建状态无关）；
    2. 且与 committed 快照的 paths 相同。

    注意 static_dir 要**显式**指向临时目录，不能依赖仓库里有没有前端产物 ——
    否则这条测试只在本机构建过前端时才绿，在 CI 上反而测不到目标分支。
    """
    from agentnodes.interfaces.api.app import create_app

    committed = json.loads(
        (SCRIPTS.parent / "webui" / "frontend" / "openapi.json").read_text(
            encoding="utf-8"
        )
    )
    committed_paths = set(committed["paths"])

    # 无前端构建（CI 条件）：static_dir 指向不存在的目录 ⇒ 走 else 分支
    no_frontend = create_app(static_dir=str(tmp_path / "absent"))
    # 前端已构建：static_dir 指向一个存在的目录 ⇒ 走 SPA 分支
    built = tmp_path / "static"
    built.mkdir()
    (built / "index.html").write_text("<html></html>", encoding="utf-8")
    with_frontend = create_app(static_dir=str(built))

    paths_no_frontend = set(no_frontend.openapi()["paths"])
    paths_with_frontend = set(with_frontend.openapi()["paths"])

    assert paths_no_frontend == paths_with_frontend, (
        "导出的 API 面随「前端是否已构建」而变："
        f"仅无前端时多 {sorted(paths_no_frontend - paths_with_frontend)}，"
        f"仅前端时多 {sorted(paths_with_frontend - paths_no_frontend)}"
    )
    assert paths_no_frontend == committed_paths, (
        "导出的 paths 与 committed openapi.json 不一致："
        f"多 {sorted(paths_no_frontend - committed_paths)}，"
        f"少 {sorted(committed_paths - paths_no_frontend)}"
    )


def test_batch_gate_referenced_scripts_exist():
    """步骤里引用的脚本必须真实存在（路径写错 = 该步静默跳过）。"""
    root = SCRIPTS.parent
    missing = []
    for rel in re.findall(r'"%PROBE_PI%" (scripts[\\/][^\s"]+\.py)', _batch_gate_text()):
        if not (root / rel.replace("\\", "/")).exists():
            missing.append(rel)
    assert not missing, f"batch_gate 引用了不存在的脚本: {missing}"


def test_rules_doc_step_table_matches_batch_gate():
    """rules.md §2.2 的步表必须与 .cmd 的实际步数一致。

    分母改了、表没改 ⇒ 规则文档写的步数与真正跑的步数不符。
    """
    text = _batch_gate_text()
    n = len(re.findall(r"(?m)^echo \[(\d+)/(\d+)\]", text))
    rules = (SCRIPTS.parent / ".rules" / "rules.md").read_text(encoding="utf-8")
    section = rules.split("### 2.2 batch_gate", 1)[1].split("### ", 1)[0]
    rows = re.findall(r"(?m)^\| (\d+) \|", section)
    assert [int(x) for x in rows] == list(range(1, n + 1)), (
        f"rules.md 步表与 batch_gate 步数 {n} 不一致"
    )


# ── sync_architecture_diagram 覆盖簇内计数 ────────────────────────────


def test_sync_write_also_refreshes_cluster_bucket_counts(tmp_path, monkeypatch):
    """``--write`` 必须同时回写 **L4 六桶**（不只是层体量）。

    **回归锁**：sync 原先只回写层体量徽标 / 跨层边数 / 违规矩阵，
    L4 六个桶的 k 值完全不管 —— 于是 check_cluster_counts 永远判红，
    桶值只能靠人手改 HTML（2026-12-08 实测：sync --write 跑完，
    桶值一字未变）。

    本条把「sync 的覆盖面包含六桶」钉成可执行断言：
    1. 合成一张桶值过时的图；
    2. --write 应把桶值改成实测值；
    3. 同一张图过 check_cluster_counts 应判 [OK]。
    """
    mod = _load("sync_architecture_diagram")
    cl = _load("cluster_layout")
    real = mod.DIAGRAM.read_text(encoding="utf-8")

    # 挑一个桶，把图上它的 k 值改成错的
    label, at, _include, _exclude = cl.L4_BUCKETS[0]
    x, y = at
    stale = re.sub(
        rf'(<text\b[^>]*\bx="{x}"[^>]*\by="{y}"[^>]*>)[^<]*(</text>)',
        r"\g<1>9.9k\g<2>",
        real,
        count=1,
    )
    assert stale != real, "合成失败：图上没找到该桶的坐标锚点"

    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_text(stale, encoding="utf-8")
    monkeypatch.setattr(mod, "DIAGRAM", tmp)
    monkeypatch.setattr(mod, "_dirty_src_files", lambda: [])

    ok, report = mod.write()
    assert ok, "\n".join(report)

    fixed = tmp.read_text(encoding="utf-8")
    # 桶值必须被改成实测值（不再是 9.9k）
    _, n_lines = cl.count(cl.source_lines(), *_include_and_exclude(cl.L4_BUCKETS[0]))
    assert "9.9k" not in fixed, "sync --write 没有回写 L4 桶的 k 值"
    assert cl.k(n_lines) in fixed, f"桶值应被改成实测 {cl.k(n_lines)}"

    # 同一张图过簇内门禁 ⇒ [OK]
    gate = _load("check_cluster_counts")
    assert gate.main(["--diagram", str(tmp)]) == 0, (
        "sync --write 写完的图仍被簇内门禁判红"
    )


def _include_and_exclude(bucket) -> tuple:
    """取 L4_BUCKETS 一项的 (include, exclude)。"""
    _label, _at, include, exclude = bucket
    return include, exclude


# ── check_cluster_counts --write（簇内计数自动回写）────────────────────


def _drifted_files(cl, module: str):
    """合成「某个 L3 簇多了一个文件」的漂移（不改真实 src/）。

    把该簇里的某个文件**再计一次** ⇒ 文件数 +1、行数 +1 —— 与真实提交里
    多写一个文件的形态等价，且不碰仓库里的任何文件。
    """
    files = cl.source_lines()
    victim = next(p for p, _n in files if module in p.as_posix())
    return list(files) + [(victim, 1)]


def test_cluster_write_repairs_drifted_counts(tmp_path, monkeypatch):
    """注入验证：代码漂移 ⇒ 门禁红 ⇒ --write ⇒ 门禁绿。

    **规划 §2.3 的验收口径**：改一处代码行数 ⇒ 门禁红 → `--write` ⇒ 门禁绿。
    """
    gate = _load("check_cluster_counts")
    cl = _load("cluster_layout")

    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_bytes(gate.DIAGRAM.read_bytes())

    monkeypatch.setattr(gate, "_source_lines", lambda: _drifted_files(cl, "kernel/session"))
    monkeypatch.setattr(gate, "_dirty_src_files", lambda: [])

    assert gate.main(["--diagram", str(tmp)]) == 1, "注入漂移后门禁应判红"

    ok, report = gate.write(tmp)
    assert ok, "\n".join(report)

    assert gate.main(["--diagram", str(tmp)]) == 0, "回写后门禁应判绿"


def test_cluster_write_repairs_manually_broken_diagram(tmp_path, monkeypatch):
    """手工改坏 ⇒ --write 能修回；且字节级写回不产生行尾 diff。"""
    gate = _load("check_cluster_counts")
    cl = _load("cluster_layout")

    raw = gate.DIAGRAM.read_bytes()
    real = raw.decode("utf-8")
    _label, at, _include, _exclude = cl.L3_STRIPS[0]["boxes"][0]
    x, y = at
    broken = re.sub(
        rf'(<text\b[^>]*\bx="{x}"[^>]*\by="{y}"[^>]*>[^<]*?)'
        rf'([0-9]+ 文件 [0-9,]+)',
        r"\g<1>999 文件 999,999",
        real,
        count=1,
    )
    assert broken != real, "合成失败：图上没找到该子框的坐标锚点"

    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_bytes(broken.encode("utf-8"))
    monkeypatch.setattr(gate, "_dirty_src_files", lambda: [])

    assert gate.main(["--diagram", str(tmp)]) == 1, "手工改坏后门禁应判红"

    ok, report = gate.write(tmp)
    assert ok, "\n".join(report)

    fixed = tmp.read_bytes().decode("utf-8")
    assert "999 文件 999,999" not in fixed, "--write 没有把改坏的数字修回"
    assert gate.main(["--diagram", str(tmp)]) == 0, "修回后门禁应判绿"

    # 字节级写回：CRLF 风格原样保留（不产生整文件行尾 diff）
    out = tmp.read_bytes()
    assert out.count(b"\r\n") == raw.count(b"\r\n")
    # 裸 LF 数量**不变**（不是「没有裸 LF」）：原图是 CRLF 还是 LF 取决于检出
    # 平台（Linux 检出是 LF）⇒ 断言必须比「风格是否被改写」，而不是「风格是 CRLF」。
    assert out.count(b"\n") - out.count(b"\r\n") == raw.count(b"\n") - raw.count(b"\r\n"), (
        "回写改变了行尾风格（裸 LF 数量变了）"
    )


def test_cluster_write_refuses_when_src_dirty(tmp_path, monkeypatch):
    """src/ 脏 ⇒ 拒写，一个字节都不动（实测口径含在途改动）。"""
    gate = _load("check_cluster_counts")

    raw = gate.DIAGRAM.read_bytes()
    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_bytes(raw)
    monkeypatch.setattr(
        gate, "_dirty_src_files", lambda: ["src/agentnodes/kernel/session/x.py"]
    )

    ok, report = gate.write(tmp)
    assert not ok
    assert "拒绝回写" in "\n".join(report)
    assert tmp.read_bytes() == raw, "src/ 脏时不该动图"


def test_cluster_write_restores_when_post_check_fails(tmp_path, monkeypatch):
    """落盘后复核不过 ⇒ 还原原图（宁可不动，也不能留下写坏的文件）。"""
    gate = _load("check_cluster_counts")

    raw = gate.DIAGRAM.read_bytes()
    tmp = tmp_path / "architecture-diagram.html"
    tmp.write_bytes(raw)
    monkeypatch.setattr(gate, "_dirty_src_files", lambda: [])

    calls = {"n": 0}
    real_check = gate._check_text

    def flaky(text, files, quiet: bool = False) -> list[str]:
        calls["n"] += 1
        if calls["n"] == 1:
            return real_check(text, files, quiet=quiet)  # 写前复核：真的过
        return ["合成故障：写后复核不过"]

    monkeypatch.setattr(gate, "_check_text", flaky)

    ok, report = gate.write(tmp)
    assert not ok
    assert "已还原原图" in "\n".join(report)
    assert tmp.read_bytes() == raw, "复核不过必须还原原图"
