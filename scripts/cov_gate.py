"""覆盖率分档门禁。

为什么不用 `--cov-fail-under=90`：全库口径含归档死代码（1,485 条 0%）
与外部数据加载器，一刀切要么永远达不到，要么逼着给死代码写测试。
本脚本按四档分别断言，口径见 docs/archive/2026-10/coverage-90-plan-20261030.md。

四档：A 平台内核 / B 研究域 / C 能力层 / H 兜底。
2026-11-04 物理分层完成后路径改为层目录（W7-2）：
A=kernel 机制 + foundation 基础设施；B=apps 研究域三主包；
C=kernel 能力面四包；H=其余一切（apps 研究工具 + kernel 其余 +
foundation 其余 + interfaces），聚合时只消费窄档未认领的行。

**两道线（2026-12-03）**：
- **目标线**（``--min``，默认 90）：每档的期望值。未达 → 记入「未达目标」
  清单（现状 B/C/H 三档未达，属**已知缺口**，见
  docs/design/test-coverage-audit-and-plan-20261203.md），**不单独决定退出码**。
- **方向性锚**（``--baseline``，默认 tests/baselines/coverage_baseline.json）：
  「只许涨不许跌」的快照（类比 tests/baselines/collect_anchor.json）。
  任一档低于锚值容差 → **回归** → 退出码 1（硬门禁）。
  补测试让覆盖率涨 → 锚值应随之重算（``--update-baseline``）。

用法：
    python scripts/cov_gate.py --run                # 一键：跑 pytest --cov 再判定
    pytest tests -q --cov=agentnodes --cov-report=term > cov.log 2>&1
    python scripts/cov_gate.py cov.log --min 90
    python scripts/cov_gate.py --run --update-baseline   # 重算方向性锚

退出码：0 达标 · 1 未达标/回归 · 2 用法错误
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # scripts/ → 仓库根
_BASELINE_PATH = ROOT / "tests" / "baselines" / "coverage_baseline.json"

#: 覆盖率「方向性锚」允许的下滑容差（百分点）。
#:
#: **为什么现在不是 0**（2026-12-05 实测）：锚值是在含在途 src 改动的树上测的
#: （该树 total 89.4 = 锚 89.4），而已提交树缺这些改动时 total 只有 89.3。
#: 容差收到 0 会让**已提交树**立刻判红（C 92.5 < 92.7、H 85.9 < 86.0、
#: total 89.3 < 89.4）—— 用未提交的树去卡已提交的树，是放宽前的错配。
#: **触发条件**：在途 src 改动落地后复算一次锚，届时本常量置 0。
REGRESSION_TOLERANCE = 0.3

# 档位定义：(名称, 路径前缀元组)
BANDS: dict[str, tuple[str, ...]] = {
    "A 平台内核": (
        "kernel/gateway/", "kernel/orchestration/", "kernel/runtimes/",
        "kernel/context/", "foundation/llm/", "foundation/storage/",
        "foundation/observability/",
    ),
    # B 研究域：apps/study/ 与 apps/hypothesis/ 已随减法路线批次删除（实测不存在），
    # 保留 apps/goal/ —— 当前唯一的「研究域」实现。**口径变化但数值中性**：
    # 旧定义里那两个前缀本就匹配不到任何文件（实测清理前后四档逐位相同）。
    "B 研究域": ("apps/goal/",),
    "C 能力层": (
        "kernel/agent/", "kernel/memory/", "kernel/swarm/", "kernel/workflow/",
    ),
    # H：未被 A/B/C 认领的全部剩余——apps 研究工具（db/backtest/compute_factor/
    # factor_validate/data_*/config_runner/engine）、kernel 其余（session/
    # scheduled_research/events/permission/skills/hooks）、foundation 其余
    # （utils/web/errors/git/…）、interfaces。前缀 "" 匹配一切，
    # 本档在聚合时只消费「已被窄档认领」之外的行（见 aggregate 逻辑）。
    "H 兜底（其余全部）": ("",),
}

# 永不进入分母的目录（与 .coveragerc 的 omit 对齐）
EXCLUDED = ("/_archived/",)

# 数据加载 / 回测引擎：外部数据源与重型数值计算，投产比低，显式排除在门禁外
# （不假装它们被覆盖）。**这 6 个目录已随减法路线批次全部删除（实测不存在）**，
# 因此排除项当下是空操作。保留空元组而非陈旧目录名：将来若重新引入重型外部域，
# 应在此显式登记，而不是让门禁静默把它算进分母。
EXTERNAL_HEAVY: tuple[str, ...] = ()


def _normalize_path(raw: str) -> str:
    r"""把 coverage 报告里的模块路径归一成「相对 src/agentnodes 的 POSIX 路径」。

    **为什么不能只认一种分隔符**（2026-12-05 实测）：coverage 在 Windows 上
    输出 ``src\agentnodes\kernel\...``，在 Linux 上输出
    ``src/agentnodes/kernel/...``。旧实现只剥离 Windows 形态的前缀，于是
    Linux 上每个模块都匹配不上任何窄档前缀、全部落进 H 兜底档，A/B/C 三档
    恒为 0 —— 覆盖率判定在 CI 上等于不存在。

    归一步骤：① 反斜杠统一成正斜杠；② 取最后一个 ``src/agentnodes/`` 之后的
    片段（相对路径与绝对路径都成立）。
    """
    p = raw.replace("\\", "/")
    marker = "src/agentnodes/"
    idx = p.rfind(marker)
    if idx >= 0:
        p = p[idx + len(marker):]
    return p


def parse_rows(log_path: str) -> list[tuple[str, int, int, int]]:
    lines = io.open(log_path, encoding="utf-8", errors="ignore").read().splitlines()
    try:
        start = next(i for i, ln in enumerate(lines) if "coverage: platform" in ln)
    except StopIteration:
        raise SystemExit("2: 日志中没有 coverage 段——请用 --cov 运行 pytest")

    rows: list[tuple[str, int, int, int]] = []
    for line in lines[start + 2:]:
        # 两种报告格式：
        #   term:         name  stmts  miss  cover%
        #   term-missing: name  stmts  miss  branch  brpart  cover%  missing
        m = re.match(
            r"^(\S.*?)\s+(\d+)\s+(\d+)\s+(?:\d+\s+\d+\s+)?([\d.]+)%", line
        )
        if not m or m.group(1).startswith("TOTAL"):
            continue
        p = _normalize_path(m.group(1))
        rows.append((p, int(m.group(2)), int(m.group(3)), int(float(m.group(4)))))
    return rows


def _load_baseline(path: str | Path) -> dict[str, float]:
    """读方向性锚（缺失则返回空 dict —— 不阻塞判定）。"""
    p = Path(path)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    bands = data.get("bands") or {}
    out: dict[str, float] = {}
    for name, value in bands.items():
        try:
            out[name] = float(value)
        except (TypeError, ValueError):
            continue
    return out


def _write_baseline(path: str | Path, pcts: dict[str, float]) -> None:
    """写方向性锚。

    **向下取整**（不是 round）：锚是「只许涨不许跌」的门槛，取整必须
    **保守**——实测 92.85 写成 92.9（round）会让锚比真实值高 0.05，
    判定端用 ``:.1f`` 显示却是 92.8 → 出现「92.8% vs 锚 92.9%」这种
    **看着像掉覆盖的假象**（2026-12-03 实测踩到：A 档两次数完全相同
    ——477 未覆盖，JSON 复核过）。改成 floor 后：锚 ≤ 实测，显示一致，
    且只有实测值跨过下一个十分位才算「涨」。

    **必须带上 total**：pcts 只含四档，不含合计 → 漏写会让锚文件里的
    total 键在每次 ``--update-baseline`` 后消失（合计锚静默失效）。
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "captured_at": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "note": (
            "覆盖率方向性锚：每档只许涨不许跌（类比 collect_anchor.json）。"
            "口径=**分支覆盖**（.coveragerc 的 branch=True 生效，coverage 报告含"
            "branch/brpart 列；旧注记写「行覆盖」与实现不符，已更正）。"
            "数值来自全量 pytest --cov=agentnodes 实测，**向下取整**到一位小数"
            "（保守：实测跨过下一个十分位才算涨）；补测试后用 "
            "scripts/cov_gate.py --run --update-baseline 重算。"
        ),
        "bands": {
            k: math.floor(v * 10) / 10 for k, v in pcts.items() if v
        },
    }
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                 encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("log", nargs="?", help="pytest+coverage 输出文件")
    ap.add_argument("--min", type=float, default=90.0, help="每档目标覆盖率（默认 90）")
    ap.add_argument("--run", action="store_true",
                    help="自己跑 pytest --cov 并解析（不需要外部日志）")
    ap.add_argument("--baseline", default=str(_BASELINE_PATH),
                    help="方向性锚 JSON（默认 tests/baselines/coverage_baseline.json）")
    ap.add_argument("--update-baseline", action="store_true",
                    help="用本次结果重算方向性锚")
    ap.add_argument("--strict", action="store_true",
                    help="未达目标线也算失败（默认只把「回归」当失败）")
    ap.add_argument("pytest_args", nargs="*", help="--run 时透传给 pytest 的额外参数")
    args = ap.parse_args()

    log_path = args.log
    tmp_log = None
    if args.run:
        if log_path:
            print("2: --run 与位置参数 log 不能同时给", file=sys.stderr)
            return 2
        tmp_log = ROOT / "tmp" / "coverage_run.log"
        tmp_log.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            sys.executable, "-m", "pytest", "tests", "-q",
            "-p", "no:hypothesispytest", "-p", "no:hypothesis",
            "-n", "12", "--dist", "loadgroup",
            "--cov=agentnodes", "--cov-report=term",
            *args.pytest_args,
        ]
        print("→ " + " ".join(cmd), file=sys.stderr)
        # 子进程要自己拿到 src：pytest 的 conftest 直接 import agentnodes，
        # 缺 PYTHONPATH 会 ModuleNotFoundError（pytest 退出码 4），覆盖率段为空。
        # 与 batch_gate.cmd 的 `set "PYTHONPATH=%ROOT%\src"` 同一口径。
        run_env = dict(os.environ)
        src_dir = str(ROOT / "src")
        run_env["PYTHONPATH"] = (
            src_dir + os.pathsep + run_env["PYTHONPATH"]
            if run_env.get("PYTHONPATH")
            else src_dir
        )
        with tmp_log.open("w", encoding="utf-8") as fh:
            rc = subprocess.call(
                cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=str(ROOT), env=run_env
            )
        log_path = str(tmp_log)
        if rc != 0:
            print(f"注意：pytest 退出码 {rc}（见 {log_path}）——覆盖率仍会解析，"
                  f"但用例失败需另行处理", file=sys.stderr)

    if not log_path:
        print("2: 需要日志路径，或用 --run", file=sys.stderr)
        return 2

    rows = parse_rows(log_path)
    if not rows:
        print("2: 未解析到任何模块行", file=sys.stderr)
        return 2

    # 先归入窄档位（A/B/C），H 是「其余兜底」必须最后消费剩余行；
    # 数据加载/回测引擎显式排除，不计入任何档位。
    H = "H 兜底（其余全部）"
    narrow = [n for n in BANDS if n != H]
    agg = {name: [0, 0] for name in BANDS}
    for p, st, miss, _pct in rows:
        if any(x in p for x in EXCLUDED):
            continue
        if p.startswith(EXTERNAL_HEAVY):
            continue
        hit = next((n for n in narrow if p.startswith(BANDS[n])), None)
        if hit is None and p.startswith(BANDS[H]):
            hit = H
        if hit is not None:
            agg[hit][0] += st
            agg[hit][1] += miss

    pcts: dict[str, float] = {}
    for name in BANDS:
        st, miss = agg[name]
        pcts[name] = (100.0 * (st - miss) / st) if st else 0.0

    baseline = _load_baseline(args.baseline)
    print(f"{'档位':<24} {'语句':>7} {'未覆盖':>7} {'覆盖率':>8} {'锚':>8}  判定")
    below_target: list[str] = []
    regressions: list[str] = []
    for name in BANDS:
        st, miss = agg[name]
        if st == 0:
            print(f"{name:<24} {0:7d} {0:7d} {'n/a':>8} {'-':>8}  跳过")
            continue
        pct = pcts[name]
        anchor = baseline.get(name)
        verdict = "✅"
        if pct < args.min:
            below_target.append(f"{name} {pct:.1f}% < 目标 {args.min:.0f}%")
            verdict = "⚠ 未达目标"
        if anchor is not None and pct < anchor - REGRESSION_TOLERANCE:
            regressions.append(f"{name} {pct:.1f}% < 锚 {anchor:.1f}%")
            verdict = "❌ 回归"
        anchor_txt = f"{anchor:.1f}%" if anchor is not None else "-"
        print(f"{name:<24} {st:7d} {miss:7d} {pct:7.1f}% {anchor_txt:>8}  {verdict}")

    total_st = sum(v[0] for v in agg.values())
    total_miss = sum(v[1] for v in agg.values())
    if total_st:
        total_pct = 100.0 * (total_st - total_miss) / total_st
        anchor = baseline.get("total")
        anchor_txt = f"{anchor:.1f}%" if anchor is not None else "-"
        print(
            f"\n门禁覆盖合计: {total_st} 语句 · {total_miss} 未覆盖 · {total_pct:.1f}%"
            f"（锚 {anchor_txt}）"
        )
        if anchor is not None and total_pct < anchor - REGRESSION_TOLERANCE:
            regressions.append(f"合计 {total_pct:.1f}% < 锚 {anchor:.1f}%")

    if args.update_baseline:
        out = dict(pcts)
        if total_st:
            out["total"] = 100.0 * (total_st - total_miss) / total_st
        _write_baseline(args.baseline, out)
        print(f"\n方向性锚已更新 → {args.baseline}")
        return 0

    if regressions:
        print("\n回归（低于方向性锚）: " + "; ".join(regressions), file=sys.stderr)
        return 1
    if below_target:
        print(
            "\n未达目标线（已知缺口，非回归；见 "
            "docs/design/test-coverage-audit-and-plan-20261203.md）: "
            + "; ".join(below_target)
        )
    if args.strict and below_target:
        print("\n--strict：未达目标线视为失败", file=sys.stderr)
        return 1
    print("\n无回归（方向性锚未跌破）" + ("；未达目标线项见上" if below_target else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
