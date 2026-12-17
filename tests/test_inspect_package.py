"""scripts/dev/inspect_package.py 的单元测试。

**它替代什么**：本会话曾为打包测量写过 25 个一次性探针脚本（`_probe_*.py`），
每个都在重复「构建 -> 解包 -> 列举 -> 比对」。本脚本把那套盘点动作固化下来，
探针各归其位（已归档到 tmp/）。

**为什么要测**：普查脚本的判据若失效，会**静默报绿**（漏打包候选 0 个），
而这正是本仓打包缺陷最常见的形态（源码树全绿、装包后失效）。
"""
from __future__ import annotations

import importlib.util
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "inspect_package.py"


def _load():
    spec = importlib.util.spec_from_file_location("inspect_package", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["inspect_package"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def inspect_mod():
    return _load()


def _make_wheel(path: Path, entries: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in entries.items():
            zf.writestr(name, content)
    return path


def _make_src_tree(tmp_path: Path, data_files: list) -> Path:
    """造一棵源码树：src/agentnodes/ 下有若干数据文件 + 一个 .py。"""
    pkg = tmp_path / "src" / "agentnodes"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("# real" + chr(10), encoding="utf-8")
    for rel in data_files:
        target = pkg / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}" + chr(10), encoding="utf-8")
    return tmp_path / "src"


def test_census_reports_ghost_data_file(inspect_mod, tmp_path):
    """**注入法**：wheel 里有源码树已无的数据文件 ⇒ 必须被报成幽灵。

    这正是陈旧 build/ 残留的形态（实测：残留的 .tcss 会进 wheel）。
    """
    src = _make_src_tree(tmp_path, ["live.yaml"])
    wheel = _make_wheel(
        tmp_path / "w.whl",
        {
            "agentnodes/__init__.py": "# real",
            "agentnodes/live.yaml": "{}",
            "agentnodes/ghost_styles.tcss": "/* GHOST */",
        },
    )

    report = inspect_mod.census(wheel, src)

    assert report["ghosts"] == ["agentnodes/ghost_styles.tcss"], report["ghosts"]
    assert "agentnodes/live.yaml" not in report["ghosts"]


def test_census_reports_missing_candidate(inspect_mod, tmp_path):
    """源码树里有、wheel 里没有的数据文件 ⇒ 报成漏打包候选。

    「该不该进包」由测试的资产清单判；本脚本只报事实。
    """
    src = _make_src_tree(tmp_path, ["live.yaml", "missing.json"])
    wheel = _make_wheel(
        tmp_path / "w.whl",
        {
            "agentnodes/__init__.py": "# real",
            "agentnodes/live.yaml": "{}",
        },
    )

    report = inspect_mod.census(wheel, src)

    assert "missing.json" in report["missing_candidates"]
    assert "live.yaml" not in report["missing_candidates"]


def test_census_is_quiet_on_clean_wheel(inspect_mod, tmp_path):
    """**正向前提**：干净 wheel ⇒ 两个方向都不报（否则门禁永远红，没人敢看）。"""
    src = _make_src_tree(tmp_path, ["live.yaml"])
    wheel = _make_wheel(
        tmp_path / "w.whl",
        {
            "agentnodes/__init__.py": "# real",
            "agentnodes/live.yaml": "{}",
        },
    )

    report = inspect_mod.census(wheel, src)

    assert report["ghosts"] == []
    assert report["missing_candidates"] == []
    assert report["entries"] == 2
    assert report["by_ext"] == {".py": 1, ".yaml": 1}


def test_census_ignores_pycache_and_pyc(inspect_mod, tmp_path):
    """构建期产物（__pycache__/.pyc）不算包内文件。"""
    src = _make_src_tree(tmp_path, [])
    wheel = _make_wheel(
        tmp_path / "w.whl",
        {
            "agentnodes/__init__.py": "# real",
            "agentnodes/__pycache__/x.cpython-312.pyc": "junk",
        },
    )

    report = inspect_mod.census(wheel, src)

    assert report["ghosts"] == [], report["ghosts"]
    assert report["package_files"] == 1


def test_main_exit_code_signals_ghosts(inspect_mod, tmp_path, capsys):
    """有幽灵 ⇒ 退出码 1；干净 ⇒ 0。

    退出码是**脚本契约**（scripts/README.md：dev/ 常规退出码），
    门禁与 CI 靠它判定成败。
    """
    src = _make_src_tree(tmp_path, ["live.yaml"])
    clean = _make_wheel(
        tmp_path / "clean.whl",
        {
            "agentnodes/__init__.py": "# real",
            "agentnodes/live.yaml": "{}",
        },
    )
    dirty = _make_wheel(
        tmp_path / "dirty.whl",
        {
            "agentnodes/__init__.py": "# real",
            "agentnodes/live.yaml": "{}",
            "agentnodes/ghost.tcss": "/* GHOST */",
        },
    )

    # --src 指向本测试造的临时树（否则默认对照真实仓库 src/，差集无意义）
    # 干净 wheel：源码树与 wheel 一致 ⇒ 0
    assert inspect_mod.main(["--wheel", str(clean), "--src", str(src)]) == 0
    # 幽灵 wheel：源码树里没有 ghost.tcss ⇒ 1
    assert inspect_mod.main(["--wheel", str(dirty), "--src", str(src)]) == 1
    out = capsys.readouterr().out
    assert "幽灵条目" in out
