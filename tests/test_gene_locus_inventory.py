# -*- coding: utf-8 -*-
"""位点清单漂移闸的机检用例（注入法，R-019 口径）。

**注入法**：门禁的价值 = 注入违规后会不会红，不是「当前 0 违规」。

`scripts/dev/gene_locus_inventory.py --check` 过去只逐条比对 `loci`（30 条），
结构区块（L0-S01 / L0-S02）改了正文仍返回 0（绿）——清单漂移闸漏掉了 manifest
里自己登记的条目。本文件在**临时副本**上注入结构区块正文改动，断言：

- 注入后 `--check` 必须返回 1，并指出是哪个结构区块变了；
- 注入只波及该结构区块，30 条原则级 locus 不得跟着报变化（证明比对范围精准）；
- 未注入时 `--check` 必须返回 0。

**不碰仓库里的 `AGENTS.md` / `.rules/rules.md`**：注入全在 tmp 沙箱副本里做
（脚本的只读契约不得破坏）。

**接线事实也要钉**：漂移闸脚本存在 ≠ 有人在跑它。本文件另有一组用例断言
`scripts/batch_gate.cmd` 与 CI `architecture-gates` job 都调用了
`gene_locus_inventory.py --check`——只读文本，绝不执行 .cmd（需 cp936 控制台
且整跑数分钟，不适合进全量 pytest）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_REL = Path("scripts") / "dev" / "gene_locus_inventory.py"
#: 清单 JSON 的唯一副本：随包分发的运行期数据（消费方同目录 ⇒ 装包后可达）。
MANIFEST_REL = (
    Path("src") / "agentnodes" / "kernel" / "evolution"
    / "gene-locus-manifest-20261206.json"
)
#: 人读侧的渲染（留在 docs/ 下，不随包分发）。
MANIFEST_MD_REL = Path("docs") / "design" / "gene-locus-manifest-20261206.md"

# 结构区块正文里的唯一锚点（注入点）：改了它，本区块 content_sha256 必变。
# 注入只做「同行改字」，不增删行——区块边界按标题锚定，落在的行号区间不变。
S01_NEEDLE = "## Before Acting Checklist（操作前清单）"
S01_REPLACEMENT = "## Before Acting Checklist（操作前清单·注入）"
S02_NEEDLE = "按需 L2。"
S02_REPLACEMENT = "按需 L2。·注入"

# 原则级 locus 的注入点（回归对照：老行为必须仍然红）。
P01_NEEDLE = "不假设。多解就列出。困惑就停下问。"
P01_REPLACEMENT = "不假设。多解就列出。困惑就停下问。·注入"

# 源文件级漂移的注入点：AGENTS.md 末尾「变更日志」节的一行。
# 该节不属于任何 locus（30 条原则止于「## Before Acting Checklist」之前，
# 2 个结构区块分别锚定 Before Acting Checklist 与「## 分层加载」），
# 改它只会动 manifest source 登记块里的文件级 sha256。
CHANGELOG_NEEDLE = "- **v1.5.11** (2026-11-11) 同步工具改为 **gh gist**（弃用 agents-sync）"
CHANGELOG_REPLACEMENT = (
    "- **v1.5.11** (2026-11-11) 同步工具改为 **gh gist**（弃用 agents-sync）·注入"
)


@pytest.fixture()
def sandbox(tmp_path: Path) -> Path:
    """脚本 + 两个只读源 + 已存清单的沙箱副本（ROOT 由脚本 __file__ 推导）。"""
    root = tmp_path / "repo"
    (root / "scripts" / "dev").mkdir(parents=True)
    (root / ".rules").mkdir(parents=True)
    (root / "docs" / "design").mkdir(parents=True)
    # 清单 JSON 的唯一副本在包内（随包分发）⇒ 沙箱要有同一层目录结构
    (root / MANIFEST_REL.parent).mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / SCRIPT_REL, root / SCRIPT_REL)
    shutil.copy2(ROOT / "AGENTS.md", root / "AGENTS.md")
    shutil.copy2(ROOT / ".rules" / "rules.md", root / ".rules" / "rules.md")
    shutil.copy2(ROOT / MANIFEST_REL, root / MANIFEST_REL)
    return root


def _run(root: Path, *args: str) -> subprocess.CompletedProcess:
    """跑沙箱里的脚本；中文输出强制 UTF-8，避免控制台 GBK 解码失败。"""
    return subprocess.run(
        [sys.executable, str(root / SCRIPT_REL), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(root),
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def _inject(root: Path, needle: str, replacement: str) -> None:
    """在沙箱副本的 AGENTS.md 里改一处正文（字节级替换，保持行尾与行数不变）。"""
    path = root / "AGENTS.md"
    text = path.read_bytes().decode("utf-8")
    assert text.count(needle) == 1, f"注入锚点不唯一或不存在：{needle!r}"
    path.write_bytes(text.replace(needle, replacement).encode("utf-8"))


def _manifest_fingerprint(root: Path) -> str:
    raw = json.loads((root / MANIFEST_REL).read_text(encoding="utf-8"))
    return raw["locus_set_sha256"]


def _structural_blocks(root: Path) -> dict[str, dict]:
    """跑脚本（无参数，打印 JSON）拿结构区块登记条目，按 id 索引。"""
    proc = _run(root)
    assert proc.returncode == 0, f"stdout={proc.stdout} stderr={proc.stderr}"
    data = json.loads(proc.stdout)
    return {b["id"]: b for b in data["structural_blocks"]}


def _captured(root: Path, block: dict) -> str:
    """按登记的 start_line/end_line 从沙箱 AGENTS.md 还原被捕获的正文。"""
    lines = (root / "AGENTS.md").read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[block["start_line"] - 1 : block["end_line"]])


def _insert_top(root: Path, line: str) -> None:
    """在沙箱副本的 AGENTS.md 顶部插入一行（不改正文，保留原行尾风格）。"""
    path = root / "AGENTS.md"
    raw = path.read_bytes()
    nl = b"\r\n" if b"\r\n" in raw else b"\n"
    path.write_bytes(line.encode("utf-8") + nl + raw)


# ── 未注入：必须绿 ──────────────────────────────────────────────────

def test_check_green_without_injection(sandbox: Path):
    """正向前提：当前清单与源文件一致时，--check 返回 0 并报「未变」。"""
    proc = _run(sandbox, "--check")
    assert proc.returncode == 0, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert f"locus 集合未变：{_manifest_fingerprint(sandbox)[:12]}" in proc.stdout


def test_repo_check_green_on_current_state():
    """仓库当前状态（未漂移）跑 --check 仍返回 0。"""
    proc = _run(ROOT, "--check")
    assert proc.returncode == 0, f"stdout={proc.stdout} stderr={proc.stderr}"
    raw = json.loads((ROOT / MANIFEST_REL).read_text(encoding="utf-8"))
    assert f"locus 集合未变：{raw['locus_set_sha256'][:12]}" in proc.stdout


# ── 注入结构区块正文：必须红 ────────────────────────────────────────

def test_structural_s01_injection_makes_check_red(sandbox: Path):
    """注入法：改 L0-S01 正文 → --check 必红，且指名 L0-S01。"""
    _inject(sandbox, S01_NEEDLE, S01_REPLACEMENT)
    proc = _run(sandbox, "--check")
    assert proc.returncode == 1, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert "内容变化: L0-S01" in proc.stdout
    assert "结构区块已变：L0-S01" in proc.stdout


def test_structural_s02_injection_makes_check_red(sandbox: Path):
    """注入法：改 L0-S02 正文 → --check 必红，且指名 L0-S02。"""
    _inject(sandbox, S02_NEEDLE, S02_REPLACEMENT)
    proc = _run(sandbox, "--check")
    assert proc.returncode == 1, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert "内容变化: L0-S02" in proc.stdout
    assert "结构区块已变：L0-S02" in proc.stdout


@pytest.mark.parametrize(
    ("needle", "replacement", "block_id"),
    [
        (S01_NEEDLE, S01_REPLACEMENT, "L0-S01"),
        (S02_NEEDLE, S02_REPLACEMENT, "L0-S02"),
    ],
)
def test_structural_injection_only_touches_that_block(sandbox: Path, needle, replacement, block_id):
    """注入结构区块不得连带报出 30 条原则级 locus 变化（比对范围要精准）。"""
    _inject(sandbox, needle, replacement)
    proc = _run(sandbox, "--check")
    assert proc.returncode == 1, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert f"内容变化: {block_id}" in proc.stdout
    assert "内容变化: L0-P" not in proc.stdout
    assert "内容变化: R-" not in proc.stdout


# ── 注入 locus 之外的区域：源文件级漂移必须红 ──────────────────────────

def test_source_file_drift_outside_loci_makes_check_red(sandbox: Path):
    """注入法：改 AGENTS.md 末尾「变更日志」节 → --check 必红，且指名 AGENTS.md。

    这是**源文件级**漂移：那一行不属于任何 locus，30 条原则级 locus 与 2 个结构
    区块的 content_sha256 全不变，locus_set_sha256 也不变——变的只是 manifest
    source 登记块里的文件级 sha256。门禁必须靠 source 比对抓到它，且不能把
    它误报成 locus 变化（R-011「门禁绿 ≠ 无违规」）。
    """
    before = json.loads(_run(sandbox).stdout)
    _inject(sandbox, CHANGELOG_NEEDLE, CHANGELOG_REPLACEMENT)
    after = json.loads(_run(sandbox).stdout)

    # 前提：注入点确实不在任何 locus 里——locus 层必须完全没变
    assert after["locus_set_sha256"] == before["locus_set_sha256"]
    assert {x["id"]: x["content_sha256"] for x in after["loci"]} == \
           {x["id"]: x["content_sha256"] for x in before["loci"]}
    assert {x["id"]: x["content_sha256"] for x in after["structural_blocks"]} == \
           {x["id"]: x["content_sha256"] for x in before["structural_blocks"]}

    # 门禁必须红，并指名是哪个源文件漂移
    proc = _run(sandbox, "--check")
    assert proc.returncode == 1, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert "源文件已变: AGENTS.md" in proc.stdout

    # 且不得被误报成 locus 变化
    assert "内容变化: L0-P" not in proc.stdout
    assert "内容变化: R-" not in proc.stdout
    assert "内容变化: L0-S" not in proc.stdout


# ── 回归对照：原则级 locus 变了仍必须红 ────────────────────────────

def test_principle_injection_makes_check_red(sandbox: Path):
    """老行为不许被改坏：改一条原则 → --check 仍返回 1 且指名该 locus。"""
    _inject(sandbox, P01_NEEDLE, P01_REPLACEMENT)
    proc = _run(sandbox, "--check")
    assert proc.returncode == 1, f"stdout={proc.stdout} stderr={proc.stderr}"
    assert "内容变化: L0-P01" in proc.stdout


# ── --write 产出必须保持不变（只加严 --check，不改清单内容） ────────

def test_write_reproduces_committed_manifest(sandbox: Path):
    """--write 的产出与已提交清单逐字节一致（本次只加严 --check 的比对范围）。"""
    proc = _run(sandbox, "--write")
    assert proc.returncode == 0, f"stdout={proc.stdout} stderr={proc.stderr}"
    for rel in (MANIFEST_REL, MANIFEST_MD_REL):
        assert (sandbox / rel).read_bytes() == (ROOT / rel).read_bytes(), (
            f"{rel.name} 与已提交版本不一致——AGENTS.md / .rules/rules.md 变了？"
            f"改完请跑：python scripts/dev/gene_locus_inventory.py --write"
        )

# ── 锚定法：行号漂移不能切错结构区块窗口 ──────────────────────────

def test_structural_blocks_anchor_to_heading_after_top_insert(sandbox: Path):
    """注入法：AGENTS.md 顶部插一行 → 结构区块仍锚在正确标题上，内容哈希不变。

    硬编码行号（68/79、82/112）时，顶部插一行会让两个窗口整体错位：L0-S01
    丢掉第 6 条「用户确认了吗？」，连 ``## Before Acting Checklist`` 标题本身
    都落在窗口外。按标题锚定后，区块跟着内容走，content_sha256 一字不差——
    证明是锚定生效，不是行号巧合。
    """
    before = _structural_blocks(sandbox)
    _insert_top(sandbox, "<!-- TOP -->")
    after = _structural_blocks(sandbox)

    # 捕获内容仍含标题与末条 checklist——证明区块没被切错窗口
    s01 = _captured(sandbox, after["L0-S01"])
    assert "## Before Acting Checklist（操作前清单）" in s01
    assert "6. 用户确认了吗？（commit/删除/大改动必须确认）" in s01
    s02 = _captured(sandbox, after["L0-S02"])
    assert "## 分层加载（L0 → L1 → L2）" in s02

    # 区块随内容整体下移一行，但内容哈希不变
    assert after["L0-S01"]["start_line"] == before["L0-S01"]["start_line"] + 1
    assert after["L0-S02"]["start_line"] == before["L0-S02"]["start_line"] + 1
    assert after["L0-S01"]["content_sha256"] == before["L0-S01"]["content_sha256"]
    assert after["L0-S02"]["content_sha256"] == before["L0-S02"]["content_sha256"]


# ── 接线事实：漂移闸已接入 batch_gate.cmd 与 CI ─────────────────────
#
# 为什么必须钉「谁跑它」：漂移闸脚本早就有了，但接线是后补的——在补上
# batch_gate.cmd 第 15 步与 CI architecture-gates job 之前，AGENTS.md /
# .rules/rules.md 漂移能长期存活而不被发现（与 2026-11-14 kernel 业务名词
# 潜伏 2 天同一形状）。脚本在 ≠ 有人在跑。
#
# 只读文本、绝不执行 .cmd：batch_gate 需要 cp936 控制台且整跑数分钟，
# 不适合放进全量 pytest。

BATCH_GATE_REL = Path("scripts") / "batch_gate.cmd"
WORKFLOW_REL = Path(".github") / "workflows" / "tests.yml"
LOCUS_SCRIPT_NAME = "gene_locus_inventory.py"


def _read_text(path: Path) -> str:
    """按字节读再解码：保留 CRLF 行尾（写回副本时不改动无关字节）。"""
    return path.read_bytes().decode("utf-8", errors="replace")


def _batch_gate_locus_wiring(text: str) -> dict:
    """从 batch_gate.cmd 文本里解析漂移闸的接线事实。

    返回：
      invoked   —— 有一条**真正执行**脚本的调用行（REM 注释与 echo 回显都
                   排除：它们同样含 "gene_locus_inventory.py --check" 字样，
                   不排除的话断言会退化成空断言，R-009）；
      label     —— 该调用行所在的子程序标签（None 表示在主流程里）；
      reachable —— 主流程确实 call 了这个标签（子程序写了没人调 = 死的接线）。
    """
    lines = text.splitlines()

    labels: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        m = re.match(r"^:(\w+)\s*$", line)
        if m:
            labels.append((i, m.group(1)))
    first_label = labels[0][0] if labels else len(lines)

    called = set()
    for line in lines[:first_label]:
        m = re.match(r"^\s*call\s+:(\w+)", line, re.IGNORECASE)
        if m:
            called.add(m.group(1).lower())

    invoked = False
    label = None
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s.startswith(":"):
            continue
        upper = s.upper()
        if upper.startswith("REM ") or upper.startswith("ECHO "):
            continue
        if LOCUS_SCRIPT_NAME in s and "--check" in s:
            invoked = True
            label = None
            for j, name in labels:
                if j <= i:
                    label = name
                else:
                    break
            break

    return {
        "invoked": invoked,
        "label": label,
        "reachable": bool(label) and label.lower() in called,
    }


def _workflow_run_commands(body: list[str]) -> list[str]:
    """取一个 job 体里所有 run 步骤的命令文本（含 `run: |` 块标量）。"""
    commands: list[str] = []
    i = 0
    while i < len(body):
        m = re.match(r"^run:\s*(.*)$", body[i].strip())
        if m:
            value = m.group(1).strip()
            if value in ("|", ">", "|-", ">-", "|+", ">+"):
                base = len(body[i]) - len(body[i].lstrip())
                j = i + 1
                parts: list[str] = []
                while j < len(body):
                    line = body[j]
                    if line.strip() and (len(line) - len(line.lstrip())) <= base:
                        break
                    parts.append(line.strip())
                    j += 1
                commands.append("\n".join(parts))
                i = j
                continue
            commands.append(value)
        i += 1
    return commands


def _workflow_locus_wiring(text: str) -> dict:
    """从 workflow 文本里解析 architecture-gates job 的漂移闸接线事实。

    只认 job 体里的 `run:` 步骤——job 上方的说明注释里也写着
    "scripts/dev/gene_locus_inventory.py --check"，但注释不是接线。
    """
    lines = text.splitlines()
    start = None
    for i, line in enumerate(lines):
        if re.match(r"^\s{2}architecture-gates:\s*$", line):
            start = i
            break
    if start is None:
        return {"job_found": False, "wired": False}

    body: list[str] = []
    for line in lines[start + 1:]:
        if line.strip() and (len(line) - len(line.lstrip())) <= 2:
            break
        body.append(line)

    wired = any(
        LOCUS_SCRIPT_NAME in cmd and "--check" in cmd
        for cmd in _workflow_run_commands(body)
    )
    return {"job_found": True, "wired": wired}


def _assert_locus_gate_wired(root: Path) -> None:
    """钉住「位点清单漂移闸已接入 batch_gate.cmd 与 CI architecture-gates」。"""
    batch = _batch_gate_locus_wiring(_read_text(root / BATCH_GATE_REL))
    assert batch["invoked"], (
        f"{BATCH_GATE_REL} 里没有执行 {LOCUS_SCRIPT_NAME} --check 的调用行——"
        "位点漂移闸已脱离 batch_gate（注释与 echo 回显不算接线）"
    )
    assert batch["reachable"], (
        f"{BATCH_GATE_REL} 的 :{batch['label']} 子程序没有被主流程 call——"
        "闸门写了但没人跑"
    )

    workflow = _workflow_locus_wiring(_read_text(root / WORKFLOW_REL))
    assert workflow["job_found"], f"{WORKFLOW_REL} 里找不到 architecture-gates job"
    assert workflow["wired"], (
        f"{WORKFLOW_REL} 的 architecture-gates job 里没有执行 "
        f"{LOCUS_SCRIPT_NAME} --check 的步骤——CI 不再拦截位点清单漂移"
    )


def test_locus_drift_gate_wired_into_batch_gate_and_ci():
    """接线事实必须成立：漂移闸既进 batch_gate.cmd，也进 CI architecture-gates。"""
    _assert_locus_gate_wired(ROOT)


def _wiring_copy(tmp_path: Path, name: str) -> Path:
    """把两个闸门接线文件复制成可改的沙箱副本（不改仓库原件）。"""
    root = tmp_path / name
    (root / "scripts").mkdir(parents=True)
    (root / ".github" / "workflows").mkdir(parents=True)
    shutil.copy2(ROOT / BATCH_GATE_REL, root / BATCH_GATE_REL)
    shutil.copy2(ROOT / WORKFLOW_REL, root / WORKFLOW_REL)
    return root


def _drop_batch_invocation(text: str) -> str:
    """删掉真正执行脚本的那一行（注释与 echo 回显保留）。"""
    out = []
    for line in text.splitlines(keepends=True):
        s = line.strip()
        upper = s.upper()
        is_exec = (
            s
            and not s.startswith(":")
            and not upper.startswith("REM ")
            and not upper.startswith("ECHO ")
            and LOCUS_SCRIPT_NAME in s
            and "--check" in s
        )
        if not is_exec:
            out.append(line)
    return "".join(out)


def _drop_batch_call(text: str, label: str) -> str:
    """删掉主流程里 call <label> 的那一行（子程序体保留 = 死的接线）。"""
    pattern = re.compile(rf"^\s*call\s+:{re.escape(label)}\b", re.IGNORECASE)
    return "".join(
        line for line in text.splitlines(keepends=True) if not pattern.match(line)
    )


def _drop_workflow_run(text: str) -> str:
    """删掉 CI 里执行漂移闸的那一步（job 注释保留——注释不算接线）。"""
    lines = text.splitlines(keepends=True)
    drop = set()
    for i, line in enumerate(lines):
        s = line.strip()
        if re.match(r"^run:\s", s) and LOCUS_SCRIPT_NAME in s and "--check" in s:
            drop.add(i)
            if i > 0 and lines[i - 1].strip().startswith("- name:"):
                drop.add(i - 1)
    return "".join(line for i, line in enumerate(lines) if i not in drop)


def test_locus_drift_gate_wiring_assertion_fails_when_removed(tmp_path):
    """反向检验（R-019）：删掉任意一处接线，同一条断言必须失败。

    没有这条，主断言可能因为检测器失效而恒真（R-009「禁止空集合通过」）：
    检测器一旦对缺失接线不再报错，回归就静默失效。
    """
    batch_text = _read_text(ROOT / BATCH_GATE_REL)
    workflow_text = _read_text(ROOT / WORKFLOW_REL)
    label = _batch_gate_locus_wiring(batch_text)["label"]
    assert label, "batch_gate.cmd 里找不到漂移闸子程序标签（接线形态已变？）"

    # 正向前提：未改动时同一断言必须通过，否则下面的红没有意义。
    _assert_locus_gate_wired(_wiring_copy(tmp_path, "control"))

    mutations = [
        ("batch_gate 执行行被删",
         _drop_batch_invocation(batch_text), workflow_text, "batch_gate.cmd"),
        ("batch_gate call 被删",
         _drop_batch_call(batch_text, label), workflow_text, "batch_gate.cmd"),
        ("CI 步骤被删",
         batch_text, _drop_workflow_run(workflow_text), "tests.yml"),
    ]

    for idx, (name, new_batch, new_workflow, keyword) in enumerate(mutations):
        root = _wiring_copy(tmp_path, f"repo{idx}")
        (root / BATCH_GATE_REL).write_bytes(new_batch.encode("utf-8"))
        (root / WORKFLOW_REL).write_bytes(new_workflow.encode("utf-8"))
        with pytest.raises(AssertionError) as excinfo:
            _assert_locus_gate_wired(root)
        assert keyword in str(excinfo.value), (
            f"{name} 的失败原因不对（应是 {keyword} 侧）：{excinfo.value}"
        )
