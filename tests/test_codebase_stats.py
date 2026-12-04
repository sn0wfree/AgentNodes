# -*- coding: utf-8 -*-
"""scripts/dev/codebase_stats.py 的单元测试。

**钉的是什么**：这个工具的全部价值在于「口径与架构门禁一致」。一旦两边
漂了，它盘出来的数字就没人敢信——2026-12-04 一次梳理里就出现过手工统计
474 文件 / 100,306 行 vs 门禁实测 473 文件 / 101,431 行的分叉。

所以第一条断言是两套**独立实现**（工具 vs 门禁）必须逐项相等：
相等才是「没漂」的证据；不等就是漂了，必须红。

**断言纪律**（R-009）：每条断言都带正向前提——先证明两侧都拿到了真数据
（非空、层目录存在、文件真实存在），再比相等；不允许「两边同时为空也过」。
"""
from __future__ import annotations

import importlib.util
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def _load(name: str, rel: str):
    """按文件路径加载工具模块（scripts/ 不是包）。"""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / rel)
    mod = importlib.util.module_from_spec(spec)
    # 必须先登记 sys.modules 再 exec_module（模块级 @dataclass 在装饰期会
    # 通过 sys.modules[cls.__module__] 反查命名空间，未登记时取到 None）。
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def stats():
    return _load("codebase_stats", "dev/codebase_stats.py")


@pytest.fixture(scope="module")
def framework_numbers():
    return _load("check_framework_numbers", "arch/check_framework_numbers.py")


# ── 口径一致性（核心断言）────────────────────────────────────────────


def test_layer_totals_match_architecture_gate(stats, framework_numbers):
    """工具的层体量 == 架构门禁的层体量（逐层 files + lines）。

    两侧是独立实现：工具用 ``layer_matrix.resolve_layer`` + splitlines 自己算，
    门禁用 ``check_framework_numbers._layer_totals`` 算。相等 -> 口径一致。
    """
    actual = stats.collect_layers(REPO)
    expected = framework_numbers._layer_totals()

    # 正向前提：两侧都拿到了真数据，否则「空 == 空」会让本测试空集合通过。
    assert expected, "门禁侧层体量不应为空"
    assert actual["total"]["files"] > 0, "工具侧层体量不应为空"
    for layer in ("L1", "L2", "L3", "L4"):
        assert expected[layer]["files"] > 0, f"{layer} 应至少有一个文件"
        assert actual["layers"][layer]["files"] == expected[layer]["files"], f"{layer} 文件数与门禁不一致"
        assert actual["layers"][layer]["lines"] == expected[layer]["lines"], f"{layer} 行数与门禁不一致"

    assert actual["total"]["files"] == sum(v["files"] for v in expected.values())
    assert actual["total"]["lines"] == sum(v["lines"] for v in expected.values())


def test_layer_accounting_closes(stats):
    """已登记层 + 层外文件 == src 下全部 .py（不许有文件在统计里丢失）。"""
    data = stats.collect_layers(REPO)
    src_py = stats.iter_py_files(REPO / "src")
    accounted = data["total"]["files"] + data["unassigned_total"]["files"]
    assert accounted == len(src_py), "有 .py 文件既不在层内也不在层外清单里"
    assert data["unassigned_total"]["files"] < 5, (
        "层外文件突然变多，通常是 layer_matrix 的层表被改坏了"
    )
    for item in data["unassigned"]:
        assert (REPO / "src" / item["path"]).exists(), f"层外清单里的文件应真实存在：{item['path']}"


# ── 各段的形状与不变量 ───────────────────────────────────────────────


def test_packages_cover_every_layer_dir(stats):
    data = stats.collect_packages(REPO)
    assert set(stats.LAYERS.values()) <= set(data), "每个层目录都应出现"
    kernel_names = {row["name"] for row in data["kernel"]}
    assert "agent" in kernel_names, "kernel/agent 应在子包分解里"
    for rows in data.values():
        assert rows, "子包分解不应为空"
        assert [r["lines"] for r in rows] == sorted((r["lines"] for r in rows), reverse=True)


def test_largest_files_are_sorted_and_real(stats):
    rows = stats.collect_largest_files(REPO, 5)
    assert len(rows) == 5
    lines = [r["lines"] for r in rows]
    assert lines == sorted(lines, reverse=True), "大文件榜应按行数降序"
    assert lines[0] > 0
    for row in rows:
        assert "__pycache__" not in row["path"]
        assert (REPO / "src" / "agentnodes" / row["path"]).exists(), f"榜上文件应真实存在：{row['path']}"


def test_attic_isolated_from_live_tests(stats):
    data = stats.collect_tests(REPO)
    assert data["tests_all"]["files"] == data["tests_live"]["files"] + data["tests_attic"]["files"]
    assert data["tests_attic"]["files"] > 0, "冻结档 attic 应存在且被单列"
    assert data["tests_live"]["files"] > 0
    assert data["tests_named"]["files"] <= data["tests_live"]["files"]
    assert data["tests_named"]["files"] > 0, "test_*.py 应存在"


def test_frontend_totals_match_sum_of_dirs(stats):
    data = stats.collect_frontend(REPO)
    assert data["total"]["files"] > 0, "前端应存在 ts/tsx 源文件"
    assert data["total"]["files"] == sum(r["files"] for r in data["dirs"])
    assert data["total"]["lines"] == sum(r["lines"] for r in data["dirs"])


# ── CLI 契约 ────────────────────────────────────────────────────────


def test_json_output_roundtrip(stats):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = stats.main(["--root", str(REPO), "--json"])
    assert code == 0
    data = json.loads(buf.getvalue())
    assert data["root"] == str(REPO)
    assert data["layers"]["total"]["files"] > 0
    assert data["files"], "JSON 里应有大文件榜"
    assert data["tests"]["tests_live"]["files"] > 0


def test_unknown_section_is_usage_error(stats):
    """未知段名 -> 退出码 2（用法错误），不是 0。"""
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = stats.main(["--root", str(REPO), "--section", "bogus"])
    assert code == 2
    assert "bogus" in buf.getvalue()


def test_missing_src_is_usage_error(stats, tmp_path):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = stats.main(["--root", str(tmp_path), "--json"])
    assert code == 2
