# -*- coding: utf-8 -*-
"""护栏自身的回归测试：门禁**不能只存在于文件里**，必须能证明它会红。

**为什么需要这一组**（2026-12-05 阶段 0 实测）：

1. ``collect_anchor.json`` 的 ``min_collected`` 长期停在 7,178，而实测收集数
   已是 9,459 ⇒ 护栏允许**静默删掉 2,281 个用例**而不报警。
2. ``scripts/cov_gate.py`` 的路径归一只剥离 Windows 形态的 ``src\\agentnodes\\``，
   Linux 上每个模块都匹配不上窄档前缀、全部落进 H 兜底档 ⇒ A/B/C 三档恒为 0，
   覆盖率判定在 CI 上等于不存在。
3. ``.coveragerc`` 的 ``source`` 还写着改名前的包名 ⇒ 裸 ``pytest --cov`` 收集不到
   任何数据（实测报 ``Module strategy_research was never imported``）。
4. 覆盖率锚的四档前缀里留着已删除的目录（``apps/study/``、``apps/hypothesis``），
   外部排除表里 6 个目录全部不存在 ⇒ 分档定义与仓库现状脱节。

本文件把上述四条钉成**会红的断言**：任何一条退化都直接失败，而不是等下一个人
手工发现。
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "agentnodes"
BASELINES = REPO / "tests" / "baselines"


def _load_cov_gate():
    path = REPO / "scripts" / "cov_gate.py"
    spec = importlib.util.spec_from_file_location("_w0_cov_gate", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ── collect 锚：不得回退到「实测值以下 thousands」的老状态 ─────────────


def test_collect_anchor_is_not_stale():
    """collect 锚必须贴近实测收集数。

    2026-12-05 实测：干净 HEAD 收集 9,459（Python 3.12 与 3.13 一致），
    而旧锚停在 7,178 —— 门槛比现实低 2,281，静默删测试不会被发现。
    """
    data = json.loads((BASELINES / "collect_anchor.json").read_text(encoding="utf-8"))
    assert data["min_collected"] >= 9000, (
        f"collect 锚失真：min_collected={data['min_collected']}，实测基线 9,459；"
        "锚低于 9,000 说明又退回「删 2,000+ 用例仍绿」的老状态"
    )
    assert data["errors_expected"] == 0


def test_collect_anchor_value_matches_its_documented_measurement():
    """锚值必须与 note 里记录的实测值一致（锚与其出处不得各说各话）。

    **为什么不用「锚 ≤ 某个写死的数」**：收集数随测试增删变化，写死上限会
    在下一批测试变动时立刻变成假红。真正的失效模式是「锚与它的实测出处
    脱节」——例如 note 写着 9,492 而锚值是 7,178，于是门槛比现实低 2,314。
    """
    data = json.loads((BASELINES / "collect_anchor.json").read_text(encoding="utf-8"))
    measured = re.search(r"实测收集数\s*([0-9][0-9,]*)", data["note"])
    assert measured, "note 未记录实测收集数 ⇒ 锚的出处丢失"
    assert int(measured.group(1).replace(",", "")) == data["min_collected"], (
        f"锚值 {data['min_collected']} 与 note 记录的实测 {measured.group(1)} 不一致"
    )


# ── cov_gate：路径归一必须跨平台 ─────────────────────────────────────


def test_cov_gate_normalizes_windows_and_posix_paths_identically():
    """Windows 与 Linux 的 coverage 路径必须归一到同一相对路径。

    旧实现只剥离 ``src\\agentnodes\\``：Linux 的 ``src/agentnodes/...`` 剥不掉，
    于是全部模块落进 H 兜底档，A/B/C 三档恒为 0（CI 上判定等于不存在）。
    """
    cg = _load_cov_gate()
    win = cg._normalize_path(r"src\agentnodes\kernel\gateway\gateway.py")
    posix = cg._normalize_path("src/agentnodes/kernel/gateway/gateway.py")
    absolute = cg._normalize_path("/home/runner/work/repo/src/agentnodes/kernel/gateway/gateway.py")
    assert win == posix == absolute == "kernel/gateway/gateway.py"


def test_cov_gate_normalize_keeps_foreign_paths_untouched():
    """非本仓路径不应被误剥前缀（第三方包仍留在原地）。"""
    cg = _load_cov_gate()
    assert cg._normalize_path("site-packages/foo/bar.py") == "site-packages/foo/bar.py"


# ── cov_gate：分档定义必须与仓库现状一致 ───────────────────────────


def test_cov_gate_band_prefixes_all_exist():
    """四档前缀必须指向真实存在的目录。

    旧表含已删除的 ``apps/study/`` 与 ``apps/hypothesis``（实测不存在）。
    """
    cg = _load_cov_gate()
    missing = []
    for band, prefixes in cg.BANDS.items():
        for prefix in prefixes:
            if not prefix:
                continue
            if not (SRC / prefix).is_dir():
                missing.append(f"{band}: {prefix}")
    assert not missing, f"分档前缀指向不存在的目录：{missing}"


def test_cov_gate_external_heavy_entries_exist():
    """外部排除表里的目录必须存在，否则该表已与仓库脱节。"""
    cg = _load_cov_gate()
    missing = [p for p in cg.EXTERNAL_HEAVY if not (SRC / p).is_dir()]
    assert not missing, f"EXTERNAL_HEAVY 指向不存在的目录：{missing}"


def test_coverage_anchor_band_keys_match_cov_gate_bands():
    """覆盖率锚的档名必须与 cov_gate 的档位定义一一对应（含 total）。

    档名漂移的后果是**锚静默失效**：脚本算的是 A/B/C/H，锚里却是另一组键，
    比对全部落空 → 覆盖率永远「无回归」。
    """
    cg = _load_cov_gate()
    base = json.loads((BASELINES / "coverage_baseline.json").read_text(encoding="utf-8"))
    bands = base["bands"]
    assert set(bands) - {"total"} == set(cg.BANDS), (
        f"锚的档名 {sorted(bands)} 与 cov_gate.BANDS {sorted(cg.BANDS)} 不一致"
    )
    assert "total" in bands, "合计锚缺失（--update-baseline 会把它静默丢掉）"


# ── 复杂度门禁：真被 CI 拦，且没有更宽松的第二道门 ───────────────────


def test_ci_ruff_selection_enforces_complexity():
    """CI 的 ``ruff check src`` 必须真的启用 mccabe（C90 族含 C901）。

    **更正（2026-12-05）**：早前判断「CI 完全不跑 ruff/C901」有误 ——
    ``pyproject.toml`` 的 ``select`` 含 ``"C90"`` 且 ``max-complexity = 15``，
    所以 CI 的 lint job 一直在拦复杂度超限的函数。
    """
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert '"C90"' in text, "ruff select 缺 C90 ⇒ CI 的 ruff 不再检查圈复杂度"
    assert "max-complexity = 15" in text


def test_no_looser_complexity_anchor_is_wired_into_gates():
    """若将来接线复杂度锚，锚值必须是 0（与 pytest lint 守卫同一口径）。

    **红线**：仓库里存在一份未跟踪的 ``complexity_anchor.json``（值 14）与
    ``check_complexity_baseline.py``。它一旦被接线，会引入**比现行口径更宽松**
    的第二道门（允许 14 个违规），而 pytest lint 守卫要求 0。
    本断言不碰那份未跟踪文件（属他人在制工作），只保证「接线即红线」。
    """
    gate_files = [REPO / "scripts" / "batch_gate.cmd"]
    gate_files += sorted((REPO / ".github" / "workflows").glob("*.yml"))
    referencing = []
    for path in gate_files:
        if not path.exists():
            continue
        if "complexity_anchor" in path.read_text(encoding="utf-8", errors="replace"):
            referencing.append(path.name)
    if referencing:
        anchor = json.loads((BASELINES / "complexity_anchor.json").read_text(encoding="utf-8"))
        assert anchor["max_violations"] == 0, (
            f"{referencing} 接线了复杂度锚，但锚值 {anchor['max_violations']} > 0："
            "会比 pytest lint 守卫（要求 0）更宽松"
        )


# ── 覆盖率采集口径：.coveragerc 的 source 必须是现包名 ───────────────


def test_coveragerc_source_matches_package_name():
    """``.coveragerc`` 的 ``source`` 必须是现包名，否则裸 ``pytest --cov`` 收不到数据。

    2026-12-05 实测：旧值 ``strategy_research``（改名前的包名）会让 coverage 报
    ``Module strategy_research was never imported`` + ``No data was collected``。
    """
    text = (REPO / ".coveragerc").read_text(encoding="utf-8")
    assert "source = agentnodes" in text, (
        ".coveragerc 的 source 与现包名不符 ⇒ 裸 pytest --cov 收集不到任何数据"
    )
    assert "strategy_research" not in text
