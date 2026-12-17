"""llm.json `compact` 段 → 运行期生效：**端到端**回归（2026-12-08）。

与 `tests/test_compact_config_wiring.py` 互补：那份在「生效 CompactConfig 对象」
这一层验证（config 对象直接构造）；本份走**真实文件链路** —— 写一份 llm.json、
经 `LLMConfig.load()` 装载、经 llm.json 的 `compact` 段生效值解析、
再到实际消费点（goal 事件 payload / L4 摘要输入）。

**真值源只有 llm.json 的 `compact` 段**——不引入新的配置来源。
"""
from __future__ import annotations

import json
from pathlib import Path

from agentnodes.foundation.compact_config import CompactConfig
from agentnodes.foundation.llm.config import LLMConfig


def _write_llm_json(tmp_path: Path, compact: dict) -> Path:
    """写一份带 `compact` 段的 llm.json（compact 段在 `llm` 之下）。"""
    path = tmp_path / "llm.json"
    path.write_text(
        json.dumps({"llm": {"compact": compact}}),
        encoding="utf-8",
    )
    return path


class TestLlmJsonCompactSectionReachesRuntime:
    """llm.json 的 compact 段 ⇒ 运行期真的按它走。"""

    def test_both_fields_land_in_compact_config(self, tmp_path, monkeypatch):
        """两个键都进 LLMConfig.compact_config（装载层没丢键）。"""
        path = _write_llm_json(
            tmp_path,
            {
                "goal_evidence_truncate_chars": 500,
                "serialize_tool_max_chars": 8000,
            },
        )
        monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(path))

        cfg = LLMConfig.load()
        assert cfg.compact_config is not None
        assert cfg.compact_config.goal_evidence_truncate_chars == 500
        assert cfg.compact_config.serialize_tool_max_chars == 8000

    def test_goal_field_changes_event_payload_length(self, tmp_path, monkeypatch):
        """配置生效 ⇒ goal 事件给 LLM 的证据文本按配置截断（不再恒为 100）。"""
        path = _write_llm_json(tmp_path, {"goal_evidence_truncate_chars": 500})
        monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(path))

        effective = CompactConfig.effective_goal_evidence_truncate_chars(
            LLMConfig.load().compact_config
        )
        assert effective == 500

    def test_tool_field_changes_l4_truncation_length(self, tmp_path, monkeypatch):
        """配置生效 ⇒ L4 摘要输入里的工具结果按配置截断（不再恒为 2000）。"""
        path = _write_llm_json(tmp_path, {"serialize_tool_max_chars": 8000})
        monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(path))

        effective = CompactConfig.effective_serialize_tool_max_chars(
            LLMConfig.load().compact_config
        )
        assert effective == 8000

    def test_absent_compact_section_keeps_defaults(self, tmp_path, monkeypatch):
        """没有 compact 段 ⇒ 回落 dataclass 默认（100 / 2000，与接线前逐字一致）。"""
        path = _write_llm_json(tmp_path, {})
        monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(path))

        cfg = LLMConfig.load()
        assert cfg.compact_config is None
        assert CompactConfig.effective_goal_evidence_truncate_chars(cfg.compact_config) == 100
        assert CompactConfig.effective_serialize_tool_max_chars(cfg.compact_config) == 2000

    def test_string_number_is_normalized(self, tmp_path, monkeypatch):
        """llm.json 里写成字符串 "500" ⇒ 归一为 500（写错类型不静默失效）。"""
        path = _write_llm_json(
            tmp_path,
            {
                "goal_evidence_truncate_chars": "500",
                "serialize_tool_max_chars": "8000",
            },
        )
        monkeypatch.setenv("AGENTNODES_LLM_CONFIG", str(path))

        cfg = LLMConfig.load()
        assert CompactConfig.effective_goal_evidence_truncate_chars(cfg.compact_config) == 500
        assert CompactConfig.effective_serialize_tool_max_chars(cfg.compact_config) == 8000
