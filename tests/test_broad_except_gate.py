# -*- coding: utf-8 -*-
"""``scripts/arch/check_broad_except.py`` 的单元测试与接线事实。

判据：ruff 的 BLE001 只证明「有 noqa」，本门禁证明「noqa 说了什么」。
合成源码覆盖五种形态（裸 noqa / 过短理由 / 合格理由 / 无 noqa / 别的规则 noqa），
再对真实仓库钉住「锚值 == 当前违规数」与「已接入 batch_gate + CI」。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / "arch" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, mod)
    spec.loader.exec_module(mod)
    return mod


def _handler(except_line: str, body: str = "pass") -> str:
    return "try:\n    pass\n" + except_line + "\n    " + body + "\n"


def test_bare_noqa_is_a_violation():
    mod = _load("check_broad_except")
    found = mod.audit_source(_handler("except Exception:  # noqa: BLE001"), "x.py")
    assert [v["kind"] for v in found] == ["reason"]
    assert found[0]["reason"] == ""


def test_short_reason_is_a_violation():
    mod = _load("check_broad_except")
    found = mod.audit_source(_handler("except Exception:  # noqa: BLE001  best-effort"), "x.py")
    assert len(found) == 1


def test_reason_at_threshold_passes():
    mod = _load("check_broad_except")
    reason = "读失败按默认值处理"  # 9 chars -> too short
    assert len(reason) < mod.MIN_REASON_CHARS
    assert len(mod.audit_source(_handler("except Exception:  # noqa: BLE001  " + reason), "x.py")) == 1
    ok_reason = "读配置失败退回默认值且不阻断启动"  # 16 chars -> ok
    assert len(ok_reason) >= mod.MIN_REASON_CHARS
    assert mod.audit_source(_handler("except Exception:  # noqa: BLE001  " + ok_reason), "x.py") == []


def test_unannotated_broad_except_belongs_to_ruff():
    mod = _load("check_broad_except")
    assert mod.audit_source(_handler("except Exception:"), "x.py") == []


def test_other_rule_noqa_is_not_this_contract():
    mod = _load("check_broad_except")
    assert mod.audit_source(_handler("except Exception:  # noqa: E501"), "x.py") == []


def test_base_exception_with_reason_passes():
    mod = _load("check_broad_except")
    line = "except BaseException as exc:  # noqa: BLE001  捕获后原样重抛，用于 sync 桥"
    assert mod.audit_source(_handler(line, body="raise"), "x.py") == []


def test_anchor_matches_current_tree():
    mod = _load("check_broad_except")
    anchor = json.loads(
        (REPO / "tests" / "baselines" / "broad_except_anchor.json").read_text(encoding="utf-8")
    )
    assert anchor["min_reason_chars"] == mod.MIN_REASON_CHARS
    assert len(mod.collect()) == anchor["max_violations"], (
        "当前 noqa-without-reason 数与锚不符：补完理由要下调锚值，新增裸标要补理由"
    )


def test_anchor_threshold_mismatch_fails_loudly(tmp_path, monkeypatch):
    mod = _load("check_broad_except")
    anchor = tmp_path / "anchor.json"
    anchor.write_text(
        json.dumps({"max_violations": 0, "min_reason_chars": mod.MIN_REASON_CHARS + 1}),
        encoding="utf-8",
    )
    monkeypatch.setattr(mod, "ANCHOR", anchor)
    try:
        mod.read_anchor()
    except SystemExit as exc:
        assert exc.code == 1
    else:  # pragma: no cover - 只有实现退化成静默通过才会走到
        raise AssertionError("阈值漂移必须让门禁失败")


def test_gate_is_wired_into_batch_gate_and_ci():
    batch = (SCRIPTS / "batch_gate.cmd").read_text(encoding="utf-8", errors="replace")
    assert "check_broad_except.py" in batch, "本地 batch_gate 未接线理由门禁"
    ci = (REPO / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "check_broad_except.py" in ci, "CI architecture-gates 未接线理由门禁"


def test_ruff_select_still_enables_ble():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert '"BLE"' in text, "ruff select 掉了 BLE ⇒ 无 noqa 的宽捕获不再被拦"
