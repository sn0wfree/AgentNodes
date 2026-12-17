"""位点清单的**装包可达性**回归钉（2026-12-08）。

**这个缺陷是什么**：清单 JSON 原先放在 `docs/design/`（人读目录），
而 `locus_registry` 用「仓库根相对路径」定位它。源码树布局下恰好成立，
**装包布局下不成立**——向上 4 层落到 `site-packages` 的上一级 ⇒
清单找不到 ⇒ `RuleObserver()` 抛 `FileNotFoundError`。
更糟的是该异常被两处挂载点的 `except Exception` 吞成 warning ⇒
**静默失效**：开关开着，用户以为观测在工作，实际一条 rule_check 都不产生。

**为什么要有这个测试**：缺陷在源码树下**完全看不出来**（全量 pytest 全绿），
只在装包后才现形。所以本文件不复用源码树布局，而是**模拟 site-packages**
（把包复制到临时目录、只留包、不留仓根）来复现真实安装形态。

**注入法（R-019）**：门禁的价值 = 注入违规后会不会红。
`test_manifest_packaging_declares_the_json` 用「删掉打包声明即红」的方式证明
它真的在守这条规则，而不是恒真断言（R-009：禁止空集合通过）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "agentnodes"

#: 清单 JSON 相对**包目录**的路径（消费方同目录 ⇒ 源码树与装包布局同义）。
MANIFEST_PACKAGE_REL = Path("kernel") / "evolution" / "gene-locus-manifest-20261206.json"


# ── 装包布局：清单必须可达 ────────────────────────────────────────────

def _installed_layout(tmp_path: Path) -> Path:
    """把包复制成 site-packages 布局（**只留包，不留仓根**）。

    这是本文件的关键：模拟真实安装形态。若保留仓根，旧的「仓库根相对」
    口径仍能解析到清单 → 缺陷被掩盖 → 测试恒绿。
    """
    site = tmp_path / "site-packages"
    pkg = site / "agentnodes"
    shutil.copytree(SRC, pkg, ignore=shutil.ignore_patterns("__pycache__"))
    return site


def _child_env(site: Path) -> dict[str, str]:
    """子进程环境：

    - `PYTHONPATH` 指向临时 site-packages ⇒ 装包布局（PYTHONPATH 优先于
      site-packages 里的 editable 安装路径，临时那份胜出）；
    - 其余环境**沿用当前进程**（HOME 等）：清空会让被导入的模块在
      「找不到 home 目录」处炸掉，那是环境问题，不是本缺陷。
    """
    env = dict(os.environ)
    env["PYTHONPATH"] = str(site)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


#: 子进程里必须打印这个，才说明真的在用临时那份包（而非 editable 安装的那份）。
_PROBE = (
    "import agentnodes, pathlib\n"
    "print('AT', pathlib.Path(agentnodes.__file__).resolve().parent)\n"
)


def test_manifest_is_present_inside_the_package():
    """**正向前提**：清单就在包内、与消费方同目录（不是靠仓根兜底）。

    断言用「包目录相对」而非绝对路径：装包后包目录位置会变，
    但**包内相对位置**不变——那才是随包分发的契约。
    """
    manifest = SRC / MANIFEST_PACKAGE_REL
    assert manifest.is_file(), (
        f"清单不在包内 {MANIFEST_PACKAGE_REL}——装包后 RuleObserver 会找不到它"
    )
    raw = json.loads(manifest.read_text(encoding="utf-8"))
    assert raw["schema"] == "gene-locus-manifest/v1"
    assert len(raw["loci"]) == 30


def test_installed_layout_can_construct_rule_observer(tmp_path: Path):
    """**回归**：装包布局（无仓根）下 `RuleObserver()` 必须能构造。

    旧口径（仓库根相对）在这种布局下会解析到
    `<tmp>/docs/design/...` ⇒ `FileNotFoundError`。
    这里用**子进程**跑，避免已导入的 `agentnodes` 缓存干扰（同一解释器里
    先 import 过源码树的包，再换 sys.path 拿到的是缓存里的旧模块）。
    """
    site = _installed_layout(tmp_path)
    code = (
        _PROBE
        + "from agentnodes.kernel.evolution.rule_observer import RuleObserver\n"
        "obs = RuleObserver()\n"
        "assert obs is not None\n"
        "print('OK')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_child_env(site),
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, (
        f"装包布局下 RuleObserver 构造失败：stdout={proc.stdout} stderr={proc.stderr}"
    )
    assert "OK" in proc.stdout
    # 前置条件：真的在用临时那份包（而非 editable 安装指向的源码树）
    assert str(site / "agentnodes") in proc.stdout, (
        f"子进程导入的不是临时包（AT 行缺失）：{proc.stdout}"
    )


def test_installed_layout_resolves_manifest_next_to_module(tmp_path: Path):
    """装包布局下清单路径必须落在**包目录内**（不是仓根、不是 site-packages 上级）。

    这是「模块同级」口径的直接断言：路径的父目录 == 模块所在目录。
    """
    site = _installed_layout(tmp_path)
    code = (
        _PROBE
        + "from agentnodes.kernel.evolution import locus_registry as m\n"
        "p = m.default_manifest_path()\n"
        "print(p.parent == m.Path(m.__file__).resolve().parent)\n"
        "print(p.is_file())\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=_child_env(site),
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert str(site / "agentnodes") in proc.stdout, (
        f"子进程导入的不是临时包（AT 行缺失）：{proc.stdout}"
    )
    assert "True" in proc.stdout, "清单路径不在模块同级目录"


# ── 打包声明必须覆盖清单（注入法） ────────────────────────────────────

def _pyproject_text() -> str:
    return (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def _manifest_in_text() -> str:
    return (ROOT / "MANIFEST.in").read_text(encoding="utf-8")


def _assert_packaging_declares(pyproject: str, manifest_in: str) -> None:
    """清单必须被**打包声明**覆盖，否则包内文件装不进 wheel。

    两处都要覆盖：
    - `pyproject.toml` 的 `package-data`（wheel 的内容来源）；
    - `MANIFEST.in`（sdist 的内容来源；sdist → wheel 的链路）。
    """
    assert "kernel/evolution/*.json" in pyproject, (
        "pyproject.toml 的 package-data 未覆盖 kernel/evolution/*.json——"
        "清单进不了 wheel，装包后 RuleObserver 静默失效"
    )
    assert "recursive-include src/agentnodes/kernel/evolution *.json" in manifest_in, (
        "MANIFEST.in 未覆盖 src/agentnodes/kernel/evolution/*.json——"
        "sdist 里没有清单，从 sdist 构建的 wheel 同样缺它"
    )


def test_manifest_packaging_declares_the_json():
    """正向断言：当前仓库的打包声明确实覆盖了清单。"""
    _assert_packaging_declares(_pyproject_text(), _manifest_in_text())


def test_packaging_declaration_check_fails_when_removed():
    """**反向检验（R-019）**：删掉声明 → 同一条断言必须失败。

    没有这条，主断言可能因检测器失效而恒真（R-009：禁止空集合通过）。
    """
    original = _pyproject_text()
    stripped = original.replace("kernel/evolution/*.json", "")
    assert stripped != original, "注入失败：pyproject.toml 里找不到目标声明"
    with pytest.raises(AssertionError, match="package-data"):
        _assert_packaging_declares(stripped, _manifest_in_text())


# ── 装配期 fail loud（开关开着却装不出观察器 ⇒ 拒启，不静默降级） ──

def test_enabled_switch_fails_loud_at_assembly(monkeypatch):
    """**回归**：开关显式打开、观察器造不出来 ⇒ 装配期抛 RuntimeError。

    静默失效的另一半：用户显式要求观测，系统却装作一切正常。本条钉住
    「显式失败」——错误消息须带修复指引（清单随包分发 / 重新生成）。

    **注入法（R-019）**：把清单加载打成失败 → 必须报错；
    不打失败 → 装配必须成功（正向前提，否则本条恒红、测不出东西）。
    """
    from agentnodes.kernel.gateway import singleton

    monkeypatch.setenv("AGENTNODES_RULE_OBSERVATION", "1")

    # 正向前提：不注入故障时，装配必须成功（否则下面的红没有意义）
    gateway = singleton.get_gateway(client=object(), registry=object())
    try:
        assert gateway.controller._rule_observer_for_session is not None
    finally:
        singleton.reset_gateway()

    # 注入故障：清单不可达 ⇒ 装配期显式失败
    import agentnodes.kernel.evolution.rule_observer as observer_mod

    def broken_registry():
        raise FileNotFoundError("locus manifest not found: <simulated>")

    monkeypatch.setattr(observer_mod, "load_registry", broken_registry)
    singleton.reset_gateway()
    with pytest.raises(RuntimeError, match="AGENTNODES_RULE_OBSERVATION"):
        singleton.get_gateway(client=object(), registry=object())
    singleton.reset_gateway()


def test_disabled_switch_does_not_touch_the_manifest(monkeypatch):
    """开关关闭时**完全不碰**清单（默认路径零变化）。

    装配期探针不得给默认路径带来任何依赖或副作用——否则每次启动都要
    读一次清单，开着实验开关的人也会被牵连。
    """
    import agentnodes.kernel.evolution.rule_observer as observer_mod
    from agentnodes.kernel.gateway import singleton

    monkeypatch.delenv("AGENTNODES_RULE_OBSERVATION", raising=False)

    def exploding_registry():
        raise AssertionError("开关关闭时不应加载清单")

    monkeypatch.setattr(observer_mod, "load_registry", exploding_registry)
    singleton.reset_gateway()
    try:
        gateway = singleton.get_gateway(client=object(), registry=object())
        assert gateway.controller._rule_observer_for_session is None
    finally:
        singleton.reset_gateway()


# ── 失败必须可诊断（不是静默 warning） ────────────────────────────────

def test_missing_manifest_error_message_is_actionable(tmp_path: Path):
    """清单缺失时的报错必须带**排查指引**，不能只甩一个路径。

    静默失效的另一半：异常被 `except Exception` 吞掉后，用户拿到的
    只是一条无信息量的 warning。这里钉住「错误消息自带修法」。
    """
    from agentnodes.kernel.evolution.locus_registry import load_registry

    with pytest.raises(FileNotFoundError) as excinfo:
        load_registry(tmp_path / "nope.json")
    message = str(excinfo.value)
    assert "locus manifest not found" in message
    assert "gene_locus_inventory.py" in message, (
        f"报错没有给出修复路径：{message}"
    )
