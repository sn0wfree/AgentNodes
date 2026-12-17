"""随包运行期数据的**装包可达性**回归钉（2026-12-08）。

**这个缺陷是什么**：swarm preset（yaml）、held-in 评测集（jsonl）、模型目录
（json + toml）都被运行期按**包内相对路径**读取（`Path(__file__).parent` 系），
但打包声明只覆盖 `templates/` ⇒ 装包后这三类能力全部失效（wheel 实测：
yaml 0 个、jsonl 0 个、toml 0 个）。

**为什么要有这个测试**：缺陷在源码树下**完全看不出来**（全量 pytest 全绿），
只在装包后才现形。所以本文件不复用源码树布局，而是**模拟 site-packages**。

**关键的模拟口径**：只把「**声明覆盖到的**」数据文件拷进临时 site-packages
——若把整个包原样拷过去，任何打包声明的缺失都会被掩盖（测试恒绿）。
换句话说：模拟的是「构建产物里实际有什么」，不是「源码树里有什么」。

**注入法（R-019）**：门禁的价值 = 注入违规后会不会红，不是「当前 0 违规」。
`test_coverage_check_fails_when_declaration_removed` 用「删掉声明即红」证明
它真的在守这条规则。
"""
from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "agentnodes"

#: 运行期按包内相对路径读取的资产：包内相对路径 → 说明。
#: 每条都必须被打包声明覆盖（否则装包后该能力失效）。
#: 目录条目表示「该目录下**全部**文件都要覆盖」（swarm preset 是 37 个 yaml）。
RUNTIME_ASSETS: dict[str, str] = {
    "apps/swarm_presets": "swarm 编排拓扑（PRESETS_DIR 相对读取）",
    "evals/golden_tasks.jsonl": "held-in 评测集（兼容旧路径）",
    "evals/golden_tasks_heldin.jsonl": "held-in 评测集（拆分口径名）",
    "evals/golden_sets_manifest.json": "held-in/held-out 拆分清单（只含指纹摘要）",
    "foundation/llm/data/_index.json": "模型目录索引",
    "foundation/llm/data/_default_fallback.json": "未知模型的兜底元数据",
    "foundation/llm/data/providers/minimax/MiniMax-M3.1-Flash.toml": "策展模型元数据",
    "interfaces/cli/tui/styles.tcss": "TUI 样式表（CSS_PATH 相对读取；缺失 ⇒ Textual 启动即崩）",
}

#: **通用白名单**：包内数据文件里，明确**不进包**的那些（附判定依据）。
#: 通用断言要求包内每个数据文件要么被声明覆盖、要么在此列明——
#: 新增一类运行期数据却忘了加打包声明时，断言即红（R-019）。
#: 判定依据必须是「有无包内相对读取方」，不是「目录名看着像不像资产」。
NOT_PACKAGED: dict[str, str] = {
    "evals/nightly-baseline.json": (
        "CI 侧资产：消费方 scripts/check_eval_regression.py:22 用仓库根相对路径，"
        "包内无读取方"
    ),
    "apps/agent_plugins/quant_templates/alpha_research.json": (
        "无运行期读取方：workflow 内置定义走 templates/workflows/（已随包发布）"
    ),
    "apps/agent_plugins/quant_templates/data_quality_audit.json": (
        "无运行期读取方：workflow 内置定义走 templates/workflows/（已随包发布）"
    ),
}

#: 绝不允许进包的资产（按名判定）：held-out 明文按拆分契约住在仓外。
FORBIDDEN_IN_WHEEL = ("heldout", "held_out", "held-out")


# ── 声明解析 ──────────────────────────────────────────────────────────

def _package_data_patterns() -> list[str]:
    """`pyproject.toml` 的 package-data 声明（相对包目录）。"""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    lines = text.splitlines()
    start = next(
        i for i, line in enumerate(lines)
        if line.strip() == "[tool.setuptools.package-data]"
    )
    patterns: list[str] = []
    in_list = False
    for line in lines[start + 1:]:
        stripped = line.strip()
        if stripped.startswith("["):
            break
        if stripped.startswith("agentnodes") and "=" in stripped:
            in_list = True
            continue
        if in_list and stripped.startswith("]"):
            break
        if in_list and stripped.startswith('"'):
            patterns.append(stripped.strip('",'))
    return patterns


def _manifest_in_lines() -> list[str]:
    """`MANIFEST.in` 的有效行（去注释与空行）。"""
    out: list[str] = []
    for raw in (ROOT / "MANIFEST.in").read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line)
    return out


def _covered_by_package_data(rel: str, patterns: list[str] | None = None) -> bool:
    """某包内相对路径是否被 package-data 声明覆盖。

    口径与 setuptools 一致：pattern 相对包目录，`**` 跨目录、`*` 不跨。

    `patterns` 可注入（反向检验用）——**刻意不落盘改写 pyproject.toml**：
    全量 pytest 是多 worker 并行，别的 worker 可能同时读它
    （`test_guardrail_anchors.py` 就读 pyproject 的 ruff 配置），
    运行期改文件会造成偶发假红。
    """
    for pattern in (patterns if patterns is not None else _package_data_patterns()):
        if fnmatch.fnmatch(rel, pattern):
            return True
        if fnmatch.fnmatch(rel, pattern.replace("/**/", "/*/")):
            return True
    return False


def _covered_by_manifest_in(rel: str) -> bool:
    """某包内相对路径是否被 MANIFEST.in 覆盖。

    支持 `recursive-include <dir> <patterns>` 与 `include <file>`。
    """
    rel_from_src = f"src/agentnodes/{rel}"
    for line in _manifest_in_lines():
        parts = line.split()
        if parts[0] == "include" and len(parts) == 2:
            if parts[1] == rel_from_src:
                return True
            continue
        if parts[0] == "recursive-include" and len(parts) >= 3:
            base = parts[1]
            if not rel_from_src.startswith(base + "/"):
                continue
            tail = rel_from_src[len(base) + 1 :]
            for pattern in parts[2:]:
                if fnmatch.fnmatch(tail, pattern):
                    return True
    return False


def _asset_files(rel: str) -> list[str]:
    """该资产条目对应的实际**数据**文件（目录条目 = 目录下全部数据文件）。

    只算数据文件：`.py` 由包自身携带（不靠 package-data），
    `__pycache__` 是构建残留（不进包）——两者都不该由打包声明覆盖。
    """
    target = PKG / rel
    if target.is_dir():
        return sorted(
            p.relative_to(PKG).as_posix()
            for p in target.rglob("*")
            if p.is_file() and p.suffix != ".py" and "__pycache__" not in p.parts
        )
    return [rel] if target.is_file() else []


def _uncovered_assets(patterns: list[str] | None = None) -> list[str]:
    """既没被 package-data 也没被 MANIFEST.in 覆盖的运行期资产。

    目录条目按**其中每个文件**逐个判定——目录被声明覆盖 ≠ 目录里每个文件都被覆盖
    （通配式的深目录尤其容易漏）。
    """
    missing: list[str] = []
    for rel in RUNTIME_ASSETS:
        for file_rel in _asset_files(rel):
            if not (
                _covered_by_package_data(file_rel, patterns)
                and _covered_by_manifest_in(file_rel)
            ):
                missing.append(file_rel)
    return missing


# ── 声明覆盖 ──────────────────────────────────────────────────────────

def test_runtime_assets_are_covered_by_packaging_declarations():
    """**正向前提**：三类运行期资产都被两处打包声明覆盖。

    两处都要：`package-data` 是 wheel 的内容来源，`MANIFEST.in` 是 sdist 的
    内容来源（sdist → wheel 的链路）。只覆盖一处 ⇒ 从 sdist 构建的 wheel 仍缺。
    """
    missing = _uncovered_assets()
    assert not missing, (
        "以下运行期资产未被打包声明覆盖（装包后对应能力失效）：\n"
        + "\n".join(f"  {rel}  —— {RUNTIME_ASSETS[rel]}" for rel in missing)
    )


def test_every_package_data_file_is_covered_or_explicitly_excluded():
    """**通用断言**：包内每个数据文件都要么被声明覆盖，要么在带原因的白名单里。

    为什么要有这条（同类缺陷的通用网）：本类缺陷的本质是「新增了一类运行期数据
    资产，忘了加打包声明」——手工列举的资产清单必然漏。每加一个数据文件就得
    记得改声明，否则装包后该能力静默失效（swarm preset / 评测集 / 模型目录 /
    TUI 样式表都栽过这一类）。

    **覆盖口径（实测校准，不是猜的）**：
    pyproject 模式下 setuptools 的 `include-package-data` 生效值为 True ⇒
    **两套机制各自充分**，任一覆盖即随包发布：
    - 只被 package-data 覆盖 ⇒ 进包（实测：`templates/workflows/*.json` 的
      MANIFEST.in 规则无 `*.json`，但它们确实在 sdist 与 wheel 里）；
    - 只被 MANIFEST.in 覆盖 ⇒ 也进包（实测：临时只加 MANIFEST.in 声明
      `evals/nightly-baseline.json`，该文件出现在 wheel 里）。
    所以这里判「**任一**覆盖」；而运行期消费方（RUNTIME_ASSETS）另有一条
    更严的「**双处**都覆盖」断言（见 test_runtime_assets_are_covered_by_
    packaging_declarations）——那是纪律，不是随包发布的必要条件。

    白名单不是「逃逸口」：每条都要写明判定依据，且文件必须真的存在。
    """
    patterns = _package_data_patterns()
    uncovered: list[str] = []
    for path in sorted(PKG.rglob("*")):
        if not path.is_file() or path.suffix == ".py":
            continue
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(PKG).as_posix()
        if rel in NOT_PACKAGED:
            continue
        if not (
            _covered_by_package_data(rel, patterns)
            or _covered_by_manifest_in(rel)
        ):
            uncovered.append(rel)
    assert not uncovered, (
        "以下包内数据文件既未被任何打包声明覆盖、也不在白名单里（装包后失效）：\n"
        + "\n".join(f"  {rel}" for rel in uncovered)
        + "\n→ 补 pyproject package-data 或 MANIFEST.in 声明，"
        "或（确无包内相对读取方时）列入 NOT_PACKAGED 并写明依据"
    )


def test_include_package_data_is_not_disabled():
    r"""**前提守卫**：通用断言依赖「MANIFEST.in 覆盖 ⇒ 随包发布」。

    这条依赖 pyproject 模式下 setuptools 的 `include-package-data` 生效值为 True
    （实测：仅加 MANIFEST.in 声明、package-data 不动的文件确实进了 wheel）。
    若有人显式关掉它，MANIFEST.in 覆盖就不再等于随包发布 ⇒ 通用断言会**静默失效**
    （它仍会绿，但已不再守真实规则）。故显式守住这个前提。
    """
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    if "include-package-data" in text:
        assert "include-package-data = false" not in text.lower(), (
            "pyproject.toml 显式关掉了 include-package-data ⇒ MANIFEST.in 覆盖不再"
            "等于随包发布，通用断言失去判别力"
        )


def test_not_packaged_whitelist_entries_still_exist():
    """白名单条目必须真的存在（否则白名单会悄悄失效、掩盖新资产）。"""
    for rel, reason in NOT_PACKAGED.items():
        assert (PKG / rel).is_file(), (
            f"白名单里的 {rel} 已不存在——请从 NOT_PACKAGED 移除（依据：{reason}）"
        )
        assert reason.strip(), f"白名单条目 {rel} 必须写明判定依据"


def test_coverage_check_fails_when_declaration_removed():
    """**反向检验（R-019）**：删掉一条声明 → 同一条覆盖判定必须失败。

    没有这条，主断言可能因检测器失效而恒真（R-009：禁止空集合通过）。
    """
    patterns = _package_data_patterns()
    assert "apps/swarm_presets/*.yaml" in patterns, (
        "注入失败：pyproject.toml 里找不到目标声明"
    )
    # 注入（**只在内存里**，不改文件）：去掉 swarm preset 的声明
    injected = [p for p in patterns if p != "apps/swarm_presets/*.yaml"]
    uncovered = _uncovered_assets(injected)
    assert any(rel.startswith("apps/swarm_presets/") for rel in uncovered), (
        "注入后覆盖判定仍认为已覆盖——检测器失效"
    )


def test_no_heldout_plaintext_can_enter_the_package():
    """held-out 明文**不得**进包（拆分契约：它住在仓外）。

    两道闸：① 仓内 `src/` 下不存在任何 heldout 文件；② 现有声明不覆盖任何
    heldout 路径（通配式声明可能把将来的 held-out 明文扫进来）。
    """
    for path in (ROOT / "src").rglob("*"):
        if not path.is_file():
            continue
        lowered = path.name.lower()
        assert not any(tag in lowered for tag in FORBIDDEN_IN_WHEEL), (
            f"仓内出现 held-out 明文文件：{path}"
        )
    for pattern in _package_data_patterns():
        for tag in FORBIDDEN_IN_WHEEL:
            assert tag not in pattern.lower(), (
                f"打包声明含 held-out 标记（可能扫进明文）：{pattern}"
            )
    for line in _manifest_in_lines():
        for tag in FORBIDDEN_IN_WHEEL:
            assert tag not in line.lower(), (
                f"MANIFEST.in 含 held-out 标记（可能扫进明文）：{line}"
            )


# ── 模拟装包布局 ──────────────────────────────────────────────────────

def _packaged_files() -> set[str]:
    """构建产物里**实际会有**的数据文件（包内相对路径）。

    口径 = 源码树里的数据文件 ∩ 打包声明覆盖的那些——
    即「构建产物里实际有什么」，不是「源码树里有什么」。
    """
    out: set[str] = set()
    for path in PKG.rglob("*"):
        if not path.is_file() or path.suffix == ".py":
            continue
        rel = path.relative_to(PKG).as_posix()
        if _covered_by_package_data(rel) and _covered_by_manifest_in(rel):
            out.add(rel)
    return out


def _installed_layout(tmp_path: Path) -> Path:
    """构造「构建产物形态」的 site-packages：只留声明覆盖到的数据文件。

    **只留包、不留仓根** ⇒ 旧的「仓根相对路径」不会被兜底掩盖。
    """
    site = tmp_path / "site-packages"
    pkg = site / "agentnodes"
    packaged = _packaged_files()
    shutil.copytree(
        PKG,
        pkg,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    # 删掉「源码树里有、但构建产物里没有」的数据文件 —— 这才是装包后的真实形态
    for path in sorted(pkg.rglob("*"), reverse=True):
        if not path.is_file() or path.suffix == ".py":
            continue
        rel = path.relative_to(pkg).as_posix()
        if rel not in packaged:
            path.unlink()
    return site


def test_installed_layout_keeps_runtime_assets_reachable(tmp_path: Path):
    """**回归**：装包布局下三类资产的消费方都取得到自己的数据。

    旧状态下这四类资产都不在 wheel 里 ⇒ 消费方拿到的是「目录在、文件空」。
    """
    site = _installed_layout(tmp_path)
    code = (
        "import json\n"
        "try:\n"
        "    import tomllib\n"
        "except ModuleNotFoundError:  # Python 3.10 没有 tomllib（项目已依赖 tomli）\n"
        "    import tomli as tomllib\n"
        "from agentnodes.apps.swarm_presets import PRESETS_DIR, preset_path\n"
        "from agentnodes.evals import golden_sets as gs\n"
        "from agentnodes.foundation.llm import model_catalog\n"
        "from agentnodes.kernel.swarm import find_preset, load_preset\n"
        "# ① swarm preset：**真正解析**（不是只判文件存在）\n"
        "presets = sorted(PRESETS_DIR.glob('*.yaml'))\n"
        "assert presets, 'swarm preset 全空'\n"
        "loaded = load_preset(preset_path('quant_research_team'))\n"
        "assert loaded is not None, 'preset 解析失败'\n"
        "assert loaded.dag, 'preset 解析出空 DAG'\n"
        "assert find_preset('quant_research_team', PRESETS_DIR) is not None, 'find_preset 找不到'\n"
        "# ② held-in 评测集：**真正解析**（jsonl 逐行）\n"
        "assert gs.heldin_path().is_file(), 'held-in 集不可达'\n"
        "assert gs.compat_golden_path().is_file(), '兼容评测集不可达'\n"
        "tasks = gs.load_heldin_tasks()\n"
        "assert tasks, 'held-in 集解析出空表'\n"
        "assert len(tasks) == 47, f'held-in 条数异常：{len(tasks)}'\n"
        "# ③ 拆分清单：**真正解析**（json）\n"
        "assert gs.manifest_path().is_file(), '拆分清单不可达'\n"
        "manifest = json.loads(gs.manifest_path().read_text(encoding='utf-8'))\n"
        "assert manifest['heldin']['count'] == 47, '拆分清单 heldin 计数异常'\n"
        "# ④ 模型目录：**真正解析**（index json + 策展 toml）\n"
        "index = json.loads(model_catalog._BUNDLED_INDEX.read_text(encoding='utf-8'))\n"
        "assert index['providers'], '模型目录索引为空'\n"
        "assert model_catalog._BUNDLED_FALLBACK.is_file(), '兜底元数据不可达'\n"
        "toml_path = model_catalog._BUNDLED_PROVIDERS_DIR / 'minimax' / 'MiniMax-M3.1-Flash.toml'\n"
        "with toml_path.open('rb') as fh:\n"
        "    spec = tomllib.load(fh)\n"
        "assert spec, '策展模型元数据解析为空'\n"
        "print('ASSETS_OK', len(presets), len(tasks))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONPATH": str(site), "PYTHONIOENCODING": "utf-8"},
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, (
        f"装包布局下运行期资产不可达：stdout={proc.stdout} stderr={proc.stderr}"
    )
    assert "ASSETS_OK" in proc.stdout


def test_installed_layout_tui_stylesheet_is_readable(tmp_path: Path):
    """**回归**：装包布局下 TUI 能真正跑起来（样式表读得到）。

    旧状态下 `styles.tcss` 不在包内 ⇒ Textual 在 App 启动时
    `stylesheet.read_all(css_path)` 抛 `StylesheetError` ⇒ TUI 直接崩。

    **为什么必须「真跑」而不是只判文件存在**：
    `import` 与 `ResearchApp()` 构造都不报错，只有 App 真正启动（
    `run_test()`）才读 CSS ⇒ 只判 `is_file()` 测不出这个缺陷。
    对照：同一份代码在源码树下无头跑通（rc 0），证明失败只源于装包布局。
    """
    site = _installed_layout(tmp_path)
    code = (
        "import asyncio\n"
        "from agentnodes.interfaces.cli.tui.app import ResearchApp\n"
        "async def main():\n"
        "    app = ResearchApp()\n"
        "    async with app.run_test() as pilot:\n"
        "        await pilot.pause()\n"
        "    print('TUI_RUN_OK')\n"
        "asyncio.run(main())\n"
    )
    env = {**os.environ, "PYTHONPATH": str(site), "PYTHONIOENCODING": "utf-8"}
    env.pop("TEXTUAL_DRIVER", None)
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(tmp_path),
        timeout=180,
    )
    assert proc.returncode == 0, (
        f"装包布局下 TUI 起不来（样式表缺失？）：stdout={proc.stdout} "
        f"stderr={proc.stderr[-1200:]}"
    )
    assert "TUI_RUN_OK" in proc.stdout


def test_packaged_asset_count_matches_expectation():
    """**正向前提**：模拟产物里的资产数量符合预期（不是「目录在、文件空」）。

    断言具体数量而非「非空」：非空断言在只剩 1 个文件时也会绿（R-009）。
    """
    packaged = _packaged_files()
    yaml_count = sum(1 for rel in packaged if rel.endswith(".yaml"))
    toml_count = sum(1 for rel in packaged if rel.endswith(".toml"))
    jsonl_count = sum(1 for rel in packaged if rel.endswith(".jsonl"))
    assert yaml_count >= 30, f"swarm preset 只进了 {yaml_count} 个（应 ≥30）"
    assert toml_count >= 5, f"策展模型元数据只进了 {toml_count} 个（应 ≥5）"
    assert jsonl_count == 2, f"评测集文件进了 {jsonl_count} 个（应 =2，且不含 held-out）"
    tcss_count = sum(1 for rel in packaged if rel.endswith(".tcss"))
    assert tcss_count == 1, f"TUI 样式表进了 {tcss_count} 个（应 =1）"
