"""构建产物卫生的回归钉（2026-12-09）。

**这个缺陷是什么**：setuptools 的 `build_py` 把 `src/` 拷进 `build/lib/`，
但**不清理**上一次构建留下的文件 ⇒ 源码里已删除的模块会以「幽灵条目」留在
wheel-from-tree 的产物里（实测多 2 个已删除模块）。

**为什么要有这个测试**：污染只在**构建产物**里现形，源码树与全量 pytest
完全看不出来。而且它会**静默扭曲测量**——本地实测曾因此把 wheel 条目数
误报成 591（干净树 589），差点让两个批次的对照数字失真。

**注入法（R-019）**：门禁的价值 = 注入违规后会不会红，不是「当前 0 违规」。
本文件在**临时树**里注入幽灵文件，断言检测脚本与构建入口都真的拦得住。
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
PUBLISH_WORKFLOW = ROOT / ".github" / "workflows" / "python-publish.yml"

#: 已从源码删除、但会残留在 build/lib 里的模块（历史真实路径）。
GHOST_MODULES = (
    "agentnodes/kernel/orchestration/config_hub.py",
    "agentnodes/kernel/workflow/orchestrate_guard.py",
)


def _load_module(name: str, rel_path: str):
    """按文件路径加载 scripts/ 下的模块（不靠 import 副作用污染 sys.path）。"""
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def hygiene():
    return _load_module("hygiene_mod", "scripts/arch/check_packaging_hygiene.py")


@pytest.fixture()
def builder_mod():
    return _load_module("builder_mod", "scripts/dev/build_package.py")


def _make_tree(tmp_path: Path) -> Path:
    """构造一棵带**陈旧残留**的树：源码干净，build/lib 里躺着已删除的模块。"""
    tree = tmp_path / "tree"
    (tree / "src" / "agentnodes").mkdir(parents=True)
    (tree / "src" / "agentnodes" / "__init__.py").write_text("# real\n", encoding="utf-8")
    (tree / "src" / "agentnodes" / "live.py").write_text("# live\n", encoding="utf-8")
    for rel in GHOST_MODULES:
        p = tree / "build" / "lib" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# STALE GHOST\n", encoding="utf-8")
    return tree


def _run_hygiene(tree: Path, *args: str) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(tree / "scripts" / "arch" / "check_packaging_hygiene.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(tree),
    )


def test_hygiene_check_detects_stale_residue(hygiene, tmp_path, monkeypatch):
    """**注入法**：build/lib 里有源码已不存在的模块 ⇒ 检测必须报出来。

    没有这条，主断言可能因检测器失效而恒真（R-009：禁止空集合通过）。
    """
    tree = _make_tree(tmp_path)
    for rel in ("scripts/arch/check_packaging_hygiene.py", "scripts/dev/build_package.py"):
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tree / rel)

    monkeypatch.setattr(hygiene, "ROOT", tree)
    monkeypatch.setattr(hygiene, "SRC", tree / "src")
    monkeypatch.setattr(hygiene, "BUILD_LIB", tree / "build" / "lib")
    monkeypatch.setattr(hygiene, "DIST", tree / "dist")

    stale = hygiene.find_stale_build_residue()
    assert stale, "注入的幽灵残留没被检出——检测器失效"
    assert any("config_hub.py" in item for item in stale)
    assert any("orchestrate_guard.py" in item for item in stale)


def test_hygiene_check_is_quiet_on_clean_tree(hygiene, tmp_path, monkeypatch):
    """**正向前提**：没有残留时不得误报（否则门禁永远红，没人敢看）。"""
    tree = tmp_path / "clean"
    (tree / "src" / "agentnodes").mkdir(parents=True)
    (tree / "src" / "agentnodes" / "live.py").write_text("# live\n", encoding="utf-8")
    build_lib = tree / "build" / "lib" / "agentnodes"
    build_lib.mkdir(parents=True)
    (build_lib / "live.py").write_text("# live\n", encoding="utf-8")

    monkeypatch.setattr(hygiene, "SRC", tree / "src")
    monkeypatch.setattr(hygiene, "BUILD_LIB", tree / "build" / "lib")
    monkeypatch.setattr(hygiene, "DIST", tree / "dist")

    assert hygiene.find_stale_build_residue() == []
    assert hygiene.find_ghost_entries_in_wheels() == []


def test_hygiene_check_detects_ghost_entries_in_built_wheel(hygiene, tmp_path, monkeypatch):
    """**注入法**：已构建的 wheel 里有源码已不存在的模块 ⇒ 必须报出来。

    这是「产物已经脏了」的方向：残留检查管的是**构建前**，幽灵条目检查管的是
    **构建后**。两者都要能抓到，否则「本地构建产物不可信」仍无法发现。
    """
    tree = tmp_path / "withdist"
    (tree / "src" / "agentnodes").mkdir(parents=True)
    (tree / "src" / "agentnodes" / "live.py").write_text("# live\n", encoding="utf-8")
    dist = tree / "dist"
    dist.mkdir()
    wheel = dist / "agentnodes-0.7.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("agentnodes/__init__.py", "# real\n")
        zf.writestr("agentnodes/live.py", "# live\n")
        zf.writestr("agentnodes/kernel/orchestration/config_hub.py", "# GHOST\n")

    monkeypatch.setattr(hygiene, "SRC", tree / "src")
    monkeypatch.setattr(hygiene, "BUILD_LIB", tree / "build" / "lib")
    monkeypatch.setattr(hygiene, "DIST", dist)

    ghosts = hygiene.find_ghost_entries_in_wheels()
    assert ghosts, "注入的幽灵条目没被检出——检测器失效"
    assert any("config_hub.py" in item for item in ghosts)


def test_hygiene_check_detects_ghost_data_file_in_built_wheel(hygiene, tmp_path, monkeypatch):
    """**注入法**：wheel 里有源码已不存在的**数据文件**（非 .py）⇒ 必须报出来。

    实测（2026-12-09）：注入 `build/lib/agentnodes/interfaces/cli/tui/ghost_styles.tcss`
    后，该 `.tcss` 确实会出现在 wheel 里。而初版 ghost 扫描**只查 `.py`**
    ⇒ 数据文件幽灵逃过检测，脚本报绿（假绿）。

    本仓随包数据文件占比很高（yaml/json/toml/tcss/md），只查 `.py` 是不够的。
    """
    tree = tmp_path / "datadist"
    (tree / "src" / "agentnodes").mkdir(parents=True)
    (tree / "src" / "agentnodes" / "__init__.py").write_text("# real\n", encoding="utf-8")
    dist = tree / "dist"
    dist.mkdir()
    wheel = dist / "agentnodes-0.7.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("agentnodes/__init__.py", "# real\n")
        zf.writestr("agentnodes/interfaces/cli/tui/ghost_styles.tcss", "/* GHOST */\n")

    monkeypatch.setattr(hygiene, "SRC", tree / "src")
    monkeypatch.setattr(hygiene, "BUILD_LIB", tree / "build" / "lib")
    monkeypatch.setattr(hygiene, "DIST", dist)

    ghosts = hygiene.find_ghost_entries_in_wheels()
    assert ghosts, "注入的数据文件幽灵没被检出——检测器失效"
    assert any("ghost_styles.tcss" in item for item in ghosts)


def test_hygiene_check_is_quiet_on_data_files_present_in_source(hygiene, tmp_path, monkeypatch):
    """**正向前提**：wheel 里的数据文件在源码中存在 ⇒ 不得误报。

    扩展扫描范围到「所有包内文件」后，数据文件必须也在核对范围内，
    否则要么漏报（假绿）要么误报（恒红）。
    """
    tree = tmp_path / "dataclean"
    src_pkg = tree / "src" / "agentnodes" / "interfaces" / "cli" / "tui"
    src_pkg.mkdir(parents=True)
    (src_pkg / "styles.tcss").write_text("/* real */\n", encoding="utf-8")
    dist = tree / "dist"
    dist.mkdir()
    wheel = dist / "agentnodes-0.7.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as zf:
        zf.writestr("agentnodes/interfaces/cli/tui/styles.tcss", "/* real */\n")
        zf.writestr("agentnodes/interfaces/cli/tui/__pycache__/x.cpython-312.pyc", "junk")

    monkeypatch.setattr(hygiene, "SRC", tree / "src")
    monkeypatch.setattr(hygiene, "BUILD_LIB", tree / "build" / "lib")
    monkeypatch.setattr(hygiene, "DIST", dist)

    assert hygiene.find_ghost_entries_in_wheels() == [], (
        "源码中存在的 tcss 被误报成幽灵——扩展扫描范围引入了误报"
    )


def test_clean_removes_only_stale_residue(hygiene, tmp_path, monkeypatch):
    """**注入法**：`--clean` 只删幽灵残留，**不碰**仍在源码里的文件。"""
    tree = _make_tree(tmp_path)
    build_lib = tree / "build" / "lib"
    (build_lib / "agentnodes" / "live.py").parent.mkdir(parents=True, exist_ok=True)
    (build_lib / "agentnodes" / "live.py").write_text("# live\n", encoding="utf-8")

    monkeypatch.setattr(hygiene, "SRC", tree / "src")
    monkeypatch.setattr(hygiene, "BUILD_LIB", build_lib)
    monkeypatch.setattr(hygiene, "DIST", tree / "dist")

    assert hygiene.clean_stale_build_residue() == 0
    assert hygiene.find_stale_build_residue() == []
    assert (build_lib / "agentnodes" / "live.py").is_file(), (
        "clean 误删了源码里仍存在的文件"
    )


def test_build_entry_cleans_only_own_artifacts(builder_mod, tmp_path):
    """**安全前提**：构建入口清理输出目录时，**只删本项目的产物**。

    原实现清掉输出目录里的**所有**文件 ⇒ `--out-dir` 指错（比如指到有别的
    文件的目录）就会把无辜文件删掉。收紧成只删 `agentnodes-*.whl` /
    `agentnodes-*.tar.gz` 这类本项目产物。
    """
    out_dir = tmp_path / "dist"
    out_dir.mkdir()
    stale_wheel = out_dir / "agentnodes-0.6.0-py3-none-any.whl"
    stale_wheel.write_bytes(b"old")
    bystander = out_dir / "notes.md"
    bystander.write_text("keep me", encoding="utf-8")
    other_project = out_dir / "otherpkg-1.0.0-py3-none-any.whl"
    other_project.write_bytes(b"not ours")

    stale = builder_mod.find_stale_output_artifacts(out_dir)
    assert stale == [stale_wheel], f"只应认出自己的陈旧产物，实际：{stale}"

    for path in stale:
        path.unlink()
    assert not stale_wheel.exists()
    assert bystander.is_file(), "清理误删了输出目录里的无关文件"
    assert other_project.is_file(), "清理误删了别的项目的产物"


def test_build_entry_builds_wheel_from_sdist(builder_mod, tmp_path):
    """**核心契约**：构建入口的 wheel 是**从 sdist 解包目录**构建的。

    这才是「结构性免疫」：sdist 不含 `build/` 成员 ⇒ 解包出来的树里没有
    陈旧残留 ⇒ 即使工作树脏，产物也不含幽灵模块。

    用**假 builder** 断言调用现场：build_wheel 必须在**解包目录**里跑，
    而不是在源码树里跑。
    """
    calls: list[tuple[str, str]] = []

    class FakeBuilder:
        """记录调用现场；build_sdist 产出一个含源码树的 sdist。"""

        def build_sdist(self, out_dir: str) -> str:
            calls.append(("sdist", os.getcwd()))
            name = "agentnodes-0.7.0.tar.gz"
            src_tree = tmp_path / "sdist_src" / "agentnodes"
            src_tree.mkdir(parents=True, exist_ok=True)
            (src_tree / "__init__.py").write_text("# real\n", encoding="utf-8")
            with tarfile.open(Path(out_dir) / name, "w:gz") as tf:
                tf.add(str(tmp_path / "sdist_src"), arcname="agentnodes-0.7.0")
            return name

        def build_wheel(self, out_dir: str) -> str:
            calls.append(("wheel", os.getcwd()))
            name = "agentnodes-0.7.0-py3-none-any.whl"
            with zipfile.ZipFile(Path(out_dir) / name, "w") as zf:
                zf.writestr("agentnodes/__init__.py", "# real\n")
            return name

    out_dir = tmp_path / "dist"
    assert builder_mod.build(out_dir, builder=FakeBuilder()) == 0

    kinds = [kind for kind, _ in calls]
    assert kinds == ["sdist", "wheel"], f"构建顺序异常：{kinds}"
    wheel_cwd = Path(next(cwd for kind, cwd in calls if kind == "wheel"))
    # wheel 必须在 **sdist 解包目录**里构建（不是源码树）：那里没有 build/lib
    # 残留 ⇒ 结构性免疫。用「是否在源码树内」判定，而不是字符串前缀
    # （临时目录与仓库可能同盘，前缀会误判）。
    assert not wheel_cwd.is_relative_to(ROOT), (
        f"wheel 仍在源码树里构建（cwd={wheel_cwd}）——不免疫陈旧残留"
    )
    # 免疫前提：解包目录里没有 build/lib
    assert not (wheel_cwd / "build" / "lib").exists(), (
        f"解包目录里出现了 build/lib——免疫前提不成立（cwd={wheel_cwd}）"
    )


# ══════════════════════════════════════════════════════════════════
# 发布路径（CI）：构建必须走仓库自己的入口
# ══════════════════════════════════════════════════════════════════


def _workflow_run_commands(text: str) -> list[str]:
    """workflow 里每个 step 的 `run:` 命令行（逐行，剥掉注释行）。"""
    data = yaml.safe_load(text) or {}
    commands: list[str] = []
    for job in (data.get("jobs") or {}).values():
        for step in job.get("steps") or []:
            run = str(step.get("run") or "")
            for line in run.splitlines():
                cmd = line.strip()
                if cmd and not cmd.startswith("#"):
                    commands.append(cmd)
    return commands


def _publish_workflow_violations(text: str) -> list[str]:
    """发布 workflow 的违规项（空列表 = 合规）。

    **为什么不能只做字符串包含**：workflow 的注释里会提到 `python -m build`
    （说明为什么不用它）⇒ 字符串包含会把自己写的说明当成违规。
    ⇒ 解析 YAML，只看 step 真正要执行的 `run:` 命令。
    """
    pattern = re.compile(r"\bpython(?:3(?:\.\d+)?)?\s+-m\s+build\b")
    return [cmd for cmd in _workflow_run_commands(text) if pattern.search(cmd)]


def test_publish_workflow_builds_via_repo_entry():
    """**发布路径断言**：CI 必须走仓库自己的构建入口。

    `python -m build` **不清理输出目录** ⇒ `dist/` 里的陈旧产物会被
    `twine upload dist/*` 一并发到 PyPI（实测见设计文档 §1.1）。
    构建入口会清陈旧产物 + 从 sdist 构建 + 复核产物 ⇒ 发布路径与本地路径同源。
    """
    text = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    violations = _publish_workflow_violations(text)
    assert not violations, f"发布 workflow 又用上了 python -m build：{violations}"
    commands = _workflow_run_commands(text)
    assert any("scripts/dev/build_package.py" in cmd for cmd in commands), (
        f"发布 workflow 没有调用仓库构建入口，实际命令：{commands}"
    )


def test_publish_workflow_check_detects_reintroduced_python_m_build():
    """**注入法（R-019）**：把构建步骤改回 `python -m build` ⇒ 检查必须报出来。

    没有这条，上面的断言可能因检查器失效而恒真（R-009：禁止空集合通过）。
    """
    text = PUBLISH_WORKFLOW.read_text(encoding="utf-8")
    mutated = text.replace(
        "run: python scripts/dev/build_package.py",
        "run: python -m build",
    )
    assert mutated != text, "注入失败：workflow 里没找到构建入口那行"
    violations = _publish_workflow_violations(mutated)
    assert violations, "注入的 python -m build 没被检出——检查器失效"


def test_build_entry_rejects_extra_distribution_files(builder_mod, tmp_path):
    """**注入法**：构建后输出目录里多出**本次构建之外**的可分发文件 ⇒ 必须失败。

    这就是「陈旧 dist/ 产物会被 `twine upload dist/*` 一并上传」的最后一道闸。
    注入方式：假 builder 在**构建过程中**往输出目录写一个额外的 wheel——
    对应真实时序「清理发生在构建前，之后又有东西落进 dist/」。

    没有这条，主断言可能因检测器失效而恒真（R-009：禁止空集合通过）。
    """
    out_dir = tmp_path / "dist"

    class LeakyBuilder:
        """构建过程中往输出目录落进一个陈旧 wheel。"""

        def build_sdist(self, out_dir_arg: str) -> str:
            name = "agentnodes-0.7.0.tar.gz"
            src_tree = tmp_path / "sdist_src" / "agentnodes"
            src_tree.mkdir(parents=True, exist_ok=True)
            (src_tree / "__init__.py").write_text("# real\n", encoding="utf-8")
            with tarfile.open(Path(out_dir_arg) / name, "w:gz") as tf:
                tf.add(str(tmp_path / "sdist_src"), arcname="agentnodes-0.7.0")
            # 注入：构建期间落进输出目录的陈旧产物
            (Path(out_dir_arg) / "agentnodes-0.6.0-py3-none-any.whl").write_bytes(b"old")
            return name

        def build_wheel(self, out_dir_arg: str) -> str:
            name = "agentnodes-0.7.0-py3-none-any.whl"
            with zipfile.ZipFile(Path(out_dir_arg) / name, "w") as zf:
                zf.writestr("agentnodes/__init__.py", "# real\n")
            return name

    rc = builder_mod.build(out_dir, builder=LeakyBuilder())
    assert rc != 0, "输出目录里多出陈旧产物时，构建入口竟然成功了"


def test_build_entry_output_dir_holds_only_current_artifacts(builder_mod, tmp_path):
    """**正向前提**：正常构建后，输出目录里**恰好**只有本次的 sdist + wheel。

    反过来也说明「多一个就失败」不是恒红：干净情况下必须放行。
    """
    out_dir = tmp_path / "dist"

    class CleanBuilder:
        def build_sdist(self, out_dir_arg: str) -> str:
            name = "agentnodes-0.7.0.tar.gz"
            src_tree = tmp_path / "sdist_src" / "agentnodes"
            src_tree.mkdir(parents=True, exist_ok=True)
            (src_tree / "__init__.py").write_text("# real\n", encoding="utf-8")
            with tarfile.open(Path(out_dir_arg) / name, "w:gz") as tf:
                tf.add(str(tmp_path / "sdist_src"), arcname="agentnodes-0.7.0")
            return name

        def build_wheel(self, out_dir_arg: str) -> str:
            name = "agentnodes-0.7.0-py3-none-any.whl"
            with zipfile.ZipFile(Path(out_dir_arg) / name, "w") as zf:
                zf.writestr("agentnodes/__init__.py", "# real\n")
            return name

    assert builder_mod.build(out_dir, builder=CleanBuilder()) == 0
    files = sorted(p.name for p in out_dir.iterdir() if p.is_file())
    assert files == ["agentnodes-0.7.0-py3-none-any.whl", "agentnodes-0.7.0.tar.gz"], (
        f"输出目录内容不符合预期：{files}"
    )
