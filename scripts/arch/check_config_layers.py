# -*- coding: utf-8 -*-
"""check_config_layers — 三层配置盘点静态门禁（批 0）。

检查内容（独立于 pytest，作为 batch_gate 的一个独立步骤）：

1. ``Setting.layer`` 必填无默认值、五个工厂的 ``layer`` 为必填 keyword-only；
2. 各配置域类级 ``LAYER`` 合法，LLM / Compact 的例外映射与容器字段不冲突，
   MCP 顶层键登记齐全；
3. 实时盘点快照与 ``tests/baselines/config_layers.json`` 完全一致
   （新增字段 / 改动层归属 / 遗漏登记都会在这里变红）；
4. 资产 schema 登记表与 owner 实现引用一致（治理 frontmatter 的 ``paths:``）；
5. 静态登记项（DEFAULT_SESSION_BUDGET）符号与其层常量在 owner 模块中真实存在。

用法::

    python scripts/arch/check_config_layers.py           # 检查（失败退出码 1）
    python scripts/arch/check_config_layers.py --write   # 显式重写快照基线
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
BASELINE = ROOT / "tests" / "baselines" / "config_layers.json"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from agentnodes.foundation.config import layers  # noqa: E402


def _module_name(owner: str) -> str:
    rel = owner.replace("\\", "/")
    if rel.startswith("src/"):
        rel = rel[len("src/"):]
    if rel.endswith(".py"):
        rel = rel[:-3]
    return rel.replace("/", ".")


def _static_problems() -> list[str]:
    problems: list[str] = []
    for item in layers.STATIC_ITEMS:
        try:
            module = importlib.import_module(_module_name(item.owner))
        except Exception as exc:  # noqa: BLE001 — 门禁要把导入失败报成一条问题
            problems.append(f"static {item.id}: cannot import {item.owner}: {exc}")
            continue
        if not hasattr(module, item.symbol):
            problems.append(f"static {item.id}: symbol {item.symbol} missing in {item.owner}")
        layer_attr = item.layer_attr
        if not hasattr(module, layer_attr):
            problems.append(f"static {item.id}: layer marker {layer_attr} missing in {item.owner}")
        elif getattr(module, layer_attr) != item.layer:
            problems.append(
                f"static {item.id}: {layer_attr}={getattr(module, layer_attr)!r} "
                f"!= registered layer {item.layer!r}"
            )
    return problems


def _asset_problems() -> list[str]:
    problems: list[str] = []
    for spec in layers.ASSET_SCHEMAS:
        owner_path = ROOT / spec.owner
        if not owner_path.is_file():
            problems.append(f"asset {spec.asset}.{spec.field}: owner missing {spec.owner}")
            continue
        text = owner_path.read_text(encoding="utf-8", errors="replace")
        for key in spec.allowed_keys:
            needle = f"{key}:"
            if needle not in text and f'"{key}"' not in text and f"'{key}'" not in text:
                problems.append(
                    f"asset {spec.asset}.{spec.field}: allowed key {key!r} not referenced in {spec.owner}"
                )
    return problems


def _mcp_problems() -> list[str]:
    problems: list[str] = []
    owner = ROOT / "src" / "agentnodes" / "foundation" / "config" / "mcp.py"
    text = owner.read_text(encoding="utf-8", errors="replace")
    for key in layers.MCPConfig.TOP_LEVEL_KEYS:
        if key not in text:
            problems.append(f"mcp top-level key {key!r} not referenced in {owner.relative_to(ROOT)}")
    return problems


def collect_problems(baseline_path: Path | None = None) -> list[str]:
    baseline_path = baseline_path or BASELINE
    problems: list[str] = []
    try:
        live = layers.snapshot()
    except Exception as exc:  # noqa: BLE001 — 声明缺失/冲突统一报成门禁问题
        return [f"inventory failed (fail-closed): {exc}"]
    if not baseline_path.is_file():
        return [f"baseline snapshot missing: {baseline_path}"]
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 — 基线 JSON 读取失败统一报成门禁问题
        return [f"baseline snapshot unreadable: {exc}"]
    problems.extend(layers.diff_snapshot(live, baseline))
    problems.extend(_static_problems())
    problems.extend(_asset_problems())
    problems.extend(_mcp_problems())
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--write", action="store_true", help="rewrite tests/baselines/config_layers.json")
    args = ap.parse_args(argv)

    if args.write:
        try:
            payload = layers.dump_snapshot_json()
        except Exception as exc:  # noqa: BLE001 — 盘点声明缺失或冲突统一报成写入失败
            print(f"[X] config layers: inventory failed: {exc}")
            return 1
        BASELINE.parent.mkdir(parents=True, exist_ok=True)
        BASELINE.write_bytes(payload.encode("utf-8"))
        snap = layers.snapshot()
        print(
            "[OK] config layers snapshot written: total=%d %s"
            % (snap["total"], snap["by_layer"])
        )
        return 0

    problems = collect_problems()
    if problems:
        print("[X] config layers: %d problem(s)" % len(problems))
        for line in problems[:40]:
            print("  - " + line)
        if len(problems) > 40:
            print("  ... and %d more" % (len(problems) - 40))
        return 1
    snap = layers.snapshot()
    print(
        "[OK] config layers: total=%d platform=%d agent=%d gene=%d"
        % (
            snap["total"],
            snap["by_layer"]["platform"],
            snap["by_layer"]["agent"],
            snap["by_layer"]["gene"],
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
