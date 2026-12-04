"""期权定价工具门禁（P1-2 · 2026-12-04）。

依据：``docs/design/test-round2-execution-plan-20261204.md`` §3 与
[第二轮审计](./test-coverage-audit-and-plan-20261203.md) §11-P1-2。

**为什么补这里**：``kernel/agent/builtin_tools/options_tools.py`` 是
C 档**当前覆盖最差**的模块（28.6%，24/36 未覆盖）且从未被补过。
``OptionsPricingTool`` 是 Black-Scholes 定价（纯数学、只读、幂等），
断言用**解析性质**而非硬编码期望值——不随 scipy 版本漂移：

- **put-call parity**：``C − P = S − K·e^{−rT}``（恒等式，最有力的
  整体正确性检查；容差 2e-4 是输出 4 位舍入噪声（≤1e-4）的 2 倍）；
- **delta 界**：call delta ∈ (0, 1)，put delta ∈ (−1, 0)；
- **gamma / vega > 0**（对 call 与 put 同号——二阶与交叉敏感度恒正）；
- **单调性**：spot 越高 call 越贵（同一组其余参数算两次）；
- **下界**：欧式 call 价 ≥ ``S − K·e^{−rT}`` 且 ≥ 0；
- **非法入参**：``option_type`` 非 call/put、任一参数 ≤ 0 → 结构化
  错误（``err_actionable`` 信封：status/error/tool 字段）。

theta **不 assert 符号**（依赖 rate 与参数组合，容易把实现正确判成错）。
诚实边界：只覆盖 BS 本体（欧式、无分红）；不覆盖定价之外的工具。
"""

from __future__ import annotations

import json
from math import exp

import pytest

from agentnodes.kernel.agent.builtin_tools.options_tools import OptionsPricingTool


@pytest.fixture()
def tool() -> OptionsPricingTool:
    return OptionsPricingTool()


def _run(tool: OptionsPricingTool, **kwargs) -> dict:
    """execute → 解析信封（ctx 未被该只读工具使用，传 None）。"""
    out = tool.execute(None, **kwargs)
    return json.loads(out)


_BASE = {
    "spot": 100.0,
    "strike": 105.0,
    "rate": 0.03,
    "volatility": 0.25,
    "time_to_expiry": 0.5,
}


class TestAnalyticProperties:
    """解析性质——不硬编码期望值。"""

    def test_put_call_parity(self, tool):
        """C − P = S − K·e^{−rT}（同参数 call 与 put 各算一次）。

        输出四舍五入到 4 位 → 每项舍入噪声 ≤ 5e-5 → 差值噪声 ≤ 1e-4，
        容差取 2e-4（噪声的 2 倍，远小于恒等式量级 ~4）。
        """
        call = _run(tool, **_BASE, option_type="call")
        put = _run(tool, **_BASE, option_type="put")
        lhs = call["price"] - put["price"]
        rhs = _BASE["spot"] - _BASE["strike"] * exp(
            -_BASE["rate"] * _BASE["time_to_expiry"]
        )
        assert abs(lhs - rhs) < 2e-4

    def test_call_delta_in_unit_interval(self, tool):
        out = _run(tool, **_BASE, option_type="call")
        assert 0.0 < out["delta"] < 1.0

    def test_put_delta_in_negative_unit_interval(self, tool):
        out = _run(tool, **_BASE, option_type="put")
        assert -1.0 < out["delta"] < 0.0

    @pytest.mark.parametrize("option_type", ["call", "put"])
    def test_gamma_and_vega_positive(self, tool, option_type: str):
        out = _run(tool, **_BASE, option_type=option_type)
        assert out["gamma"] > 0.0
        assert out["vega"] > 0.0

    def test_call_price_monotonic_in_spot(self, tool):
        """spot 越高 call 越贵（同参数算两次，不硬编码数值）。"""
        low = _run(tool, spot=100.0, strike=105.0, rate=0.03,
                   volatility=0.25, time_to_expiry=0.5)
        high = _run(tool, spot=110.0, strike=105.0, rate=0.03,
                    volatility=0.25, time_to_expiry=0.5)
        assert high["price"] > low["price"]

    def test_call_price_lower_bounds(self, tool):
        """欧式 call 价 ≥ 折现内在价值 S − K·e^{−rT}，且 ≥ 0。"""
        out = _run(tool, **_BASE, option_type="call")
        intrinsic = _BASE["spot"] - _BASE["strike"] * exp(
            -_BASE["rate"] * _BASE["time_to_expiry"]
        )
        assert out["price"] >= intrinsic - 2e-4
        assert out["price"] >= 0.0

    def test_idempotent_same_args_same_output(self, tool):
        """纯函数：同参数两次调用输出逐字节一致。"""
        a = tool.execute(None, **_BASE)
        b = tool.execute(None, **_BASE)
        assert a == b

    def test_option_type_is_case_insensitive(self, tool):
        out = _run(tool, **_BASE, option_type="CALL")
        assert out["option_type"] == "call"


class TestOutputShape:
    def test_success_envelope_keys(self, tool):
        out = _run(tool, **_BASE)
        assert out["status"] == "ok"
        for key in ("option_type", "spot", "strike", "rate", "volatility",
                    "time_to_expiry", "price", "delta", "gamma", "theta",
                    "vega", "rho"):
            assert key in out, f"缺少 {key}"

    def test_inputs_are_echoed(self, tool):
        out = _run(tool, **_BASE, option_type="put")
        assert out["spot"] == 100.0
        assert out["strike"] == 105.0
        assert out["volatility"] == 0.25
        assert out["time_to_expiry"] == 0.5

    def test_string_params_are_coerced(self, tool):
        """LLM 常见错误：数字以字符串送入 → float() 容错。"""
        out = _run(tool, spot="100", strike="105", rate="0.03",
                   volatility="0.25", time_to_expiry="0.5")
        assert out["status"] == "ok"
        assert out["spot"] == 100.0


class TestInvalidInputs:
    def test_bad_option_type_is_actionable_error(self, tool):
        out = _run(tool, **_BASE, option_type="straddle")
        assert out["status"] == "error"
        assert "call" in out["error"] and "put" in out["error"]
        assert out["tool"] == "options_pricing"

    @pytest.mark.parametrize("bad_field,bad_value", [
        ("spot", 0.0),
        ("strike", -1.0),
        ("volatility", 0.0),
        ("time_to_expiry", -0.5),
    ])
    def test_non_positive_params_rejected(self, tool, bad_field: str,
                                          bad_value: float):
        kwargs = dict(_BASE, option_type="call")
        kwargs[bad_field] = bad_value
        out = _run(tool, **kwargs)
        assert out["status"] == "error"
        assert out["tool"] == "options_pricing"

    def test_error_envelope_is_recoverable(self, tool):
        """错误必须带可操作信息（err_actionable 契约：可修正后重试）。"""
        out = _run(tool, **_BASE, option_type="futures")
        assert "fix" in out or "expected" in out or "call" in out["error"]


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
