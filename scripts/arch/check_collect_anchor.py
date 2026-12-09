# -*- coding: utf-8 -*-
"""tests 收集数方向性锚（min_collected / errors_expected）门禁。

**为什么需要它**：tests/baselines/collect_anchor.json 的方向性锚
（collected 只许涨不许跌）是「静默删测试」的唯一防线——删掉若干测试后
全量 pytest 仍旧全绿，只有比对收集数才看得出。该判定此前只住在
scripts/batch_gate.cmd 的 :step_collect 里（Windows 批处理 + findstr），
CI 上完全不可用，于是 PR 阶段无人拦。

本脚本是该判定的**唯一实现**：batch_gate 第 1 步与 CI 的 architecture-gates
都调它，避免两份实现漂移。

## 判定（与 :step_collect 逐条对齐）

- 用 sys.executable -m pytest tests --collect-only -q 收集；**不硬编码解释器**
  （batch_gate 用 PYTEST_PI=3.13，CI 用 3.12，两者都装了 pytest）。
- 解析形如「9913 tests collected, 2 errors in 3.89s」的摘要行；无错误时
  pytest 省略 errors 子句，故 errors 缺省为 0。
- **取不到摘要行** -> 判失败（pytest 在出摘要前就死了）。
- collected < min_collected -> 失败；errors != errors_expected -> 失败。
- **从不以 pytest 的退出码为判据**（playwright 缺失的 e2e 模块自跳过，
  errors_expected=0，但退出码可能非零）。

## --update-anchor

按本次实测值回写锚文件，**保留既有 note 原文**（它记录 errors 为何是期望值）。
写出的形态与现有文件一致：紧凑分隔符 + 单行 + CRLF——数字未变时重写
不留 diff（与 batch_gate 原 :write_anchor 的意图相同）。

用法：

    python scripts/arch/check_collect_anchor.py                  # 查（默认）
    python scripts/arch/check_collect_anchor.py --update-anchor   # 重写锚

退出码：0 = 通过 / 1 = 跌破锚、errors 变化、或摘要缺失。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANCHOR = ROOT / "tests" / "baselines" / "collect_anchor.json"

#: 摘要行开头：「9913 tests collected」（-q 输出）
_SUMMARY = re.compile(r"^(\d+) tests collected", re.MULTILINE)

#: "collected, 2 errors" -> 2（无错误时该子句整段省略）
_ERRORS = re.compile(r"collected,\s*(\d+) errors")

#: 与 batch_gate 原 :write_anchor 的默认 note 一致
DEFAULT_NOTE = "errors 全部为 playwright 缺失"


def _collect() -> str:
    """跑一次 --collect-only，返回 stdout+stderr 合并文本。"""
    cmd = [
        sys.executable, "-m", "pytest", "tests", "--collect-only", "-q",
        "-p", "no:hypothesispytest", "-p", "no:hypothesis",
    ]
    # 把 src/ 放进 PYTHONPATH：本脚本可能被未安装本包的探针解释器调用
    # （batch_gate 用装过的 PYTEST_PI，CI 用 pip install -e 后的 3.12）；
    # 显式带 src 后两侧行为一致，且与 editable 安装指向同一份源码。
    env = dict(os.environ)
    src = str(ROOT / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        cmd, cwd=str(ROOT), capture_output=True, text=True, errors="replace", env=env,
    )
    return (proc.stdout or "") + chr(10) + (proc.stderr or "")


def _parse(text: str):
    """返回 (collected, errors)；取不到摘要行返回 None。"""
    m = _SUMMARY.search(text)
    if m is None:
        return None
    collected = int(m.group(1))
    e = _ERRORS.search(text, m.start())
    return collected, (int(e.group(1)) if e else 0)


def _write_anchor(collected: int, errors: int) -> int:
    note = DEFAULT_NOTE
    if ANCHOR.is_file():
        try:
            old = json.loads(ANCHOR.read_text(encoding="utf-8"))
            note = old.get("note") or note
        except (OSError, json.JSONDecodeError):
            pass
    payload = {
        "min_collected": int(collected),
        "errors_expected": int(errors),
        "note": note,
    }
    # 与既有文件同形：紧凑分隔符 + 单行 + CRLF
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + chr(10)
    ANCHOR.parent.mkdir(parents=True, exist_ok=True)
    ANCHOR.write_text(text, encoding="utf-8", newline="\r\n")
    print("[OK] anchor written: " + str(collected) + " collected, "
          + str(errors) + " errors -> " + ANCHOR.relative_to(ROOT).as_posix())
    return 0


def main() -> int:
    text = _collect()
    parsed = _parse(text)
    if parsed is None:
        print("[X] collect summary not found - pytest died before reporting")
        tail = [ln for ln in text.strip().splitlines() if ln.strip()][-15:]
        for ln in tail:
            print("    " + ln)
        return 1
    collected, errors = parsed

    if "--update-anchor" in sys.argv:
        return _write_anchor(collected, errors)

    if not ANCHOR.is_file():
        print("[X] anchor missing: " + ANCHOR.relative_to(ROOT).as_posix())
        print("    run first: python scripts/arch/check_collect_anchor.py --update-anchor")
        return 1
    try:
        anchor = json.loads(ANCHOR.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print("[X] anchor unreadable: " + ANCHOR.relative_to(ROOT).as_posix()
              + " (" + type(exc).__name__ + ")")
        return 1
    try:
        minimum = int(anchor["min_collected"])
        expected = int(anchor["errors_expected"])
    except (KeyError, TypeError, ValueError):
        print("[X] anchor has no usable min_collected / errors_expected: "
              + ANCHOR.relative_to(ROOT).as_posix())
        return 1

    if collected < minimum:
        print("[X] collected dropped: " + str(collected) + " < anchor min " + str(minimum))
        return 1
    if errors != expected:
        print("[X] collect errors changed: " + str(errors) + " vs anchor " + str(expected))
        return 1
    print("[OK] collect: " + str(collected) + " tests, anchor min " + str(minimum)
          + ", " + str(errors) + " errors, expected " + str(expected))
    return 0


if __name__ == "__main__":
    sys.exit(main())
