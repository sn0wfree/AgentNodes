# -*- coding: utf-8 -*-
"""check_skills_format — 内置技能包是否符合 skills 开放标准（阶段 6 批①，G14）。

**为什么需要**：内置技能 2026-12-14 之前是 26 个扁平 .md（templates/.skills/
*.md）。开放标准（agentskills.io/specification）要求技能是**一个目录**
<name>/SKILL.md，frontmatter 必填 name（1-64，小写字母/数字/连字符，且必须等于
父目录名）与 description（1-1024），可选 license / compatibility / metadata /
allowed-tools。声明「遵循标准」的前提是格式真的合规——本脚本就是那条检查。

规则不在这里重写：字段校验调 kernel/skills/loader.py::check_skill_package
（loader 与检查器共用同一份规则，避免两处漂移）。

用法：
    python scripts/arch/check_skills_format.py
    python scripts/arch/check_skills_format.py --report    # 只列表不判定
    python scripts/arch/check_skills_format.py --selftest  # 校验器自检

退出码契约（scripts/README.md）：0 通过 · 1 发现问题。
**不接进 batch_gate**：阶段 6 不新增门禁步数（主目录并行线正把 19 步扩到
20 步，本批不抢那个位置）；等价拦截由 tests/test_skills_format.py 承担。
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SKILLS_DIR = os.path.join(ROOT, "src", "agentnodes", "templates", ".skills")

sys.path.insert(0, os.path.join(ROOT, "src"))

from agentnodes.kernel.skills.loader import (  # noqa: E402  (路径先入 sys.path)
    check_skill_package,
)

# Windows 默认 GBK 控制台：不可编码字符降级为 '?'，不能在「全 [OK]」之后崩。
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

#: 允许出现在 .skills 根下的非技能条目（目前没有；留作显式登记的钩子）。
ALLOWED_ROOT_ENTRIES: tuple[str, ...] = ()


def scan(root: str | Path) -> list[tuple[str, list[str]]]:
    """扫描技能根目录，返回 [(路径, 违规列表)]；空列表 = 全部合规。"""
    root_path = Path(root)
    if not root_path.is_dir():
        return [(str(root_path), ["skills directory not found"])]

    violations: list[tuple[str, list[str]]] = []
    for entry in sorted(root_path.iterdir()):
        if entry.name in ALLOWED_ROOT_ENTRIES:
            continue
        if entry.is_dir():
            problems = check_skill_package(entry)
            if problems:
                violations.append((str(entry), problems))
        elif entry.suffix.lower() == ".md":
            # 扁平形态是兼容形态，不是内置资产的合规形态（设计 §3.3）。
            violations.append((str(entry), [
                "flat skill file: open standard requires <name>/SKILL.md",
            ]))
        else:
            violations.append((str(entry), [
                "unexpected entry: .skills only holds skill package directories",
            ]))
    return violations


def _print_violations(violations: list[tuple[str, list[str]]]) -> None:
    for path, problems in violations:
        print(f"  {path}")
        for problem in problems:
            print(f"      - {problem}")


def _selftest() -> int:
    """合成 7 类违规，断言全部命中（照 check_tool_refs.py --selftest 范式）。"""
    failures: list[str] = []

    def _write(root: Path, name: str, body: str) -> None:
        target = root / name
        target.mkdir(parents=True, exist_ok=True)
        (target / "SKILL.md").write_text(body, encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        # ① 大写字母
        _write(root, "Upper-Name", "---\nname: Upper-Name\ndescription: ok\n---\nbody\n")
        # ② 首连字符
        _write(root, "-leading", "---\nname: -leading\ndescription: ok\n---\nbody\n")
        # ③ name 与目录不一致
        _write(root, "dir-a", "---\nname: other-name\ndescription: ok\n---\nbody\n")
        # ④ description 空
        _write(root, "empty-desc", "---\nname: empty-desc\ndescription:\n---\nbody\n")
        # ⑤ description 超长
        _write(root, "long-desc", "---\nname: long-desc\ndescription: " + "x" * 2000 + "\n---\nbody\n")
        # ⑥ 缺 name
        _write(root, "no-name", "---\ndescription: ok\n---\nbody\n")
        # ⑦ 扁平文件（结构性违规）
        (root / "flat.md").write_text("---\nname: flat\ndescription: ok\n---\nbody\n", encoding="utf-8")

        hits = scan(root)
        flagged = {Path(path).name for path, _ in hits}
        expected = {"Upper-Name", "-leading", "dir-a", "empty-desc", "long-desc", "no-name", "flat.md"}
        missing = sorted(expected - flagged)
        if missing:
            failures.append(f"未命中: {missing}")
        if len(flagged) != len(expected):
            failures.append(f"误报: {sorted(flagged - expected)}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _write(root, "good-skill", "---\nname: good-skill\ndescription: fine\n---\nbody\n")
        extra = scan(root)
        if extra:
            failures.append(f"合规样例误报: {extra}")

    if failures:
        print("[X] selftest FAILED")
        for failure in failures:
            print(f"    - {failure}")
        return 1
    print("[OK] selftest passed (8 assertions)")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", action="store_true", help="只列表，不判定")
    ap.add_argument("--selftest", action="store_true", help="校验器自检")
    ap.add_argument("--root", default=SKILLS_DIR, help="技能根目录（默认内置资产）")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    violations = scan(args.root)
    if args.report:
        print(f"=== skills 格式报告 ({args.root}) ===")
        if not violations:
            print("  [OK] 全部合规")
        _print_violations(violations)
        return 0

    if violations:
        print(f"[X] {len(violations)} 处技能不合规")
        _print_violations(violations)
        return 1
    print("[OK] skills 格式合规")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
