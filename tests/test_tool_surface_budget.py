# -*- coding: utf-8 -*-
"""scripts/dev/tool_surface_budget.py 的单元测试（阶段 3 批 0）。

**钉的是不变量，不是具体数字**——工具面会随业务插件增减，钉死「2,449 tokens」
会在别人加一个工具时假红。真正要守住的是：

1. 工具面**可枚举**且工具名唯一；
2. 每个工具都有 name + description（工具卡形态的前提）；
3. 工具卡形态**必然小于**全量形态（否则按需装载没有意义）；
4. 快照能 round-trip（save → compare 的 delta 为 0）——阶段 3 批 3 的
   「token 降幅实测」靠它；
5. **未配 harness 时裁剪面 == 全量**（既有语义：tier-1 只做减法，
   未启用时行为与改动前完全一致）。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load():
    path = ROOT / "scripts" / "dev" / "tool_surface_budget.py"
    spec = importlib.util.spec_from_file_location("tool_surface_budget", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("tool_surface_budget", mod)
    spec.loader.exec_module(mod)
    return mod


mod = _load()


class TestToolSurfaceMeasure:
    def test_tool_list_is_enumerable_and_unique(self):
        """工具面可枚举，工具名不重复。"""
        m = mod.measure()
        assert m["tool_count"] > 0, "默认注册面不应为空"
        assert len(m["names"]) == len(set(m["names"])), "工具名重复"
        assert "?" not in m["names"], "有工具缺 name"

    def test_every_tool_has_description(self):
        """每个工具都有 description —— 工具卡形态的前提。"""
        m = mod.measure()
        for row in m["per_tool"]:
            assert row["chars"] > 0, f"{row['name']} 没有可用的 schema"

    def test_cards_are_cheaper_than_full(self):
        """工具卡形态必然小于全量（按需装载的前提）。"""
        m = mod.measure()
        assert m["cards_tokens"] < m["schema_tokens"], (
            f"工具卡 {m['cards_tokens']} 不小于全量 {m['schema_tokens']}"
        )
        assert m["cards_plus_search_tokens"] < m["schema_tokens"]

    def test_unclassified_tools_are_reported(self):
        """默认阶段分组漏掉的工具必须**被报出来**（不钉它为空——那会随新增工具假红）。"""
        m = mod.measure()
        assert isinstance(m["unclassified"], list)


class TestSnapshot:
    def test_save_and_compare_round_trip(self, tmp_path):
        """快照能存能比：自己跟自己比 → delta 为 0。"""
        snap = tmp_path / "base.json"
        assert mod.main(["--save", str(snap), "--json"]) == 0
        assert snap.exists()
        payload = json.loads(snap.read_text(encoding="utf-8"))
        assert payload["measure"]["tool_count"] > 0

        current = mod.measure()
        baseline = json.loads(snap.read_text(encoding="utf-8"))
        diff = mod.compare(current, baseline["measure"])
        assert diff["delta_tokens"] == 0
        assert diff["added_tools"] == []
        assert diff["removed_tools"] == []

    def test_compare_detects_added_tool(self):
        """基线缺一个工具 → 对比必须报出来（降幅对照的可靠性）。"""
        current = mod.measure()
        baseline = dict(current)
        baseline["names"] = [n for n in current["names"] if n != current["names"][0]]
        baseline["schema_tokens"] = current["schema_tokens"] - 100
        diff = mod.compare(current, baseline)
        assert len(diff["added_tools"]) == 1
        assert diff["delta_tokens"] == 100


class TestTier1Semantics:
    def test_unconfigured_signature_returns_everything(self):
        """**未配 harness 时裁剪面 == 全量**（tier-1 的既有语义，必须钉）。"""
        m = mod.measure()
        sig = mod.build_default_registry(workspace=None).get_definitions_for(
            "no-such-signature")
        assert len(sig) == m["tool_count"], "未配 harness 时不应裁剪"
