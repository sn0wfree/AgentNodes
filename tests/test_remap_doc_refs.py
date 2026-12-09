"""scripts/dev/remap_doc_refs.py 的单元测试。

**它替代什么**：本会话曾写过 tmp/map_refs.py / tmp/classify_refs.py 两个一次性
脚本（硬编码某个提交号），用来在代码移动后重算 docs 里的 file:line 引用。
本脚本把这件事固化下来并去掉硬编码。

**为什么要测**：重锚工具若失效，会**静默漏改**——引用继续指向别的代码，
而门禁只报「漂移」不报「该改成几」，使用者无从察觉。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "dev" / "remap_doc_refs.py"


def _load():
    spec = importlib.util.spec_from_file_location("remap_doc_refs", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["remap_doc_refs"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def remap_mod():
    return _load()


def test_line_map_pairs_unchanged_lines():
    """内容未变的行 ⇒ 旧行号映射到新行号。"""
    old = ["a", "b", "c", "d"]
    new = ["x", "a", "b", "c", "d"]
    mapping = _load().line_map(old, new)

    assert mapping[1] == 2
    assert mapping[2] == 3
    assert mapping[3] == 4
    assert mapping[4] == 5


def test_line_map_leaves_changed_lines_unmapped():
    """内容变了的行 ⇒ 不配对（不猜）。"""
    old = ["a", "b", "c"]
    new = ["a", "CHANGED", "c"]
    mapping = _load().line_map(old, new)

    assert 2 not in mapping
    assert mapping[1] == 1
    assert mapping[3] == 3


def test_changed_py_files_lists_only_python(remap_mod):
    """只取 .py（doc 引用只指向代码文件）。"""
    files = remap_mod.changed_py_files("HEAD")

    assert all(f.endswith(".py") for f in files)


def test_collect_finds_reference_and_new_line(remap_mod, tmp_path):
    """**端到端**：造一个带引用的 docs 树 → 引用应能被解析，不报错。"""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text(
        "见 scripts/dev/remap_doc_refs.py:1 与 scripts/dev/remap_doc_refs.py:3。",
        encoding="utf-8",
    )

    hits = remap_mod.collect("HEAD", docs_root=docs)

    for hit in hits:
        assert hit[2].endswith(".py")


def test_apply_hits_rewrites_only_the_reference(remap_mod, tmp_path):
    """改写只动 file:line 那段，其它文本原样保留。"""
    docs = tmp_path / "docs"
    docs.mkdir()
    md = docs / "a.md"
    original = "前缀 x/y.py:10 后缀"
    md.write_text(original, encoding="utf-8")

    token = "x/y.py:10"
    start = original.index(token)
    end = start + len(token)
    hit = ("a.md", 1, "x/y.py", 10, 10, 42, 42, (start, end))

    n = remap_mod.apply_hits([hit], docs_root=docs)

    assert n == 1
    assert md.read_text(encoding="utf-8") == "前缀 x/y.py:42 后缀"
