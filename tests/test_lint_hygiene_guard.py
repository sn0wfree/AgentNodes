"""Guard: the ruff cleanup must not regress.

2026-11-28 清理批次把 I001（113）/ F401（103）/ F841（6）全部归零，
C901（0）按方案保留为复杂度债。本测试把「已清理的类别归零」变成
可回归的断言，防止新代码把未用 import / 未排序 import 重新带回来。

C901 **不在**断言范围：按 `docs/design/ruff-backlog-cleanup-20261128.md`
§批 4 的决策，复杂度债已全部清零（原 14 项，2026-12-05 第二轮 O1 八批落地），且刻意
不加 per-file-ignore 屏蔽（屏蔽会让最需要看住复杂度的文件失去检查）。
"""
from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "agentnodes"
TESTS = ROOT / "tests"

#: 已清理、必须保持为零的类别。
#: - I001 未排序 import（2026-11-28 批 1 清 113 处；2026-12-02 tests 侧清 ~200 处）
#: - F401 未用 import（2026-11-28 批 2 清 103 处；2026-12-02 tests 侧清 ~180 处）
#: - F811 重复定义 / F821 未定义名（2026-11-27 P0 批 2 清 6 处；tests 侧 2026-12-02）
#: - F841 未用变量（2026-11-28 批 3 清 6 处；tests 侧 2026-12-02 清 16 处）
_ZERO_RULES = ("I001", "F401", "F811", "F821", "F841")


def _ruff(select: str, *, include_tests: bool = False) -> subprocess.CompletedProcess:
    argv = [
        sys.executable, "-m", "ruff", "check",
        str(SRC), *( [str(TESTS)] if include_tests else [] ),
        "--select", select,
        "--output-format", "concise",
    ]
    return subprocess.run(argv, capture_output=True, text=True, cwd=str(ROOT))


def test_cleaned_lint_categories_stay_at_zero():
    """已清理的四类必须保持为零（新增违规会在这里失败）。"""
    proc = _ruff(",".join(_ZERO_RULES))
    assert proc.returncode == 0, (
        "ruff 报出已清理类别的违规（I001/F401/F811/F821/F841）：\n"
        + proc.stdout
        + proc.stderr
    )


def test_cleaned_lint_categories_stay_at_zero_in_tests():
    """tests/ 侧（排除 attic 冻结档）同类违规保持为零。

    2026-12-02 大清理（446 自动 + 26 手工）后纳入门禁；tests/attic 与
    testcase/ 一样在 pyproject ruff 的 extend-exclude 里，天然不计。
    """
    proc = _ruff(",".join(_ZERO_RULES), include_tests=True)
    assert proc.returncode == 0, (
        "tests/ 报出已清理类别的违规（I001/F401/F811/F821/F841）：\n"
        + proc.stdout
        + proc.stderr
    )


def test_c901_is_still_visible_and_not_silenced():
    """C901 复杂度债必须**保持可见**：既不新增，也不得用 ignore 屏蔽。

    - 新增 C901 → 失败（复杂度在长，不做无声积累）。
    - 用 per-file-ignores 屏蔽 → 失败（pyproject 里不得出现 C901 豁免）。
    """
    proc = _ruff("C901")
    findings = [
        l for l in proc.stdout.splitlines() if l.strip().startswith("src")
    ]
    # 2026-12-05 第二轮（O1 全批）后实测：**0 项**—— src/ 的 C901 复杂度债已清零（原 14 项）。
    assert len(findings) == 0, (
        f"C901 数量应保持 0（新增或误删都需人工确认），实测 {len(findings)}：\n"
        + proc.stdout
    )

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    # per-file-ignores 里**不得新增** C901 豁免。
    # 已存在的唯一一条是项目原有的历史豁免（一次性迁移脚本，见 pyproject
    # 注释说明：零外部引用，不值得拆分）——允许存在，但不允许增加。
    existing_exemptions = [
        line for line in pyproject.splitlines()
        if "C901" in line and "migrate_study_history" in line
    ]
    assert len(existing_exemptions) == 1, (
        "迁移脚本的既有 C901 豁免应恰好保留一条："
        f"{existing_exemptions}"
    )
    for line in pyproject.splitlines():
        if "C901" in line and "migrate_study_history" not in line:
            if "max-complexity" in line:
                continue  # [tool.ruff.lint.mccabe] 段的阈值声明
            raise AssertionError(
                f"pyproject 出现新的 C901 豁免（不得屏蔽复杂度检查）：{line.strip()}"
            )
