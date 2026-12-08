"""版本号单一来源防漂移测试。

**为什么需要它**：版本号曾有三份事实源——

1. ``agentnodes/__init__.py`` 的 ``__version__``（0.6.0）
2. ``pyproject.toml`` 的 ``[project].version``（0.7.0）
3. ``interfaces/cli/`` 下多处硬编码的默认版本（0.4.2）

其中 1 被 API 直接暴露给客户端（``app.version`` 与 payload 里的 ``version``），
于是外部拿到的版本号与实际发布版本长期不一致；3 则让 CLI 横幅显示一个
早已不存在的版本。

**本测试钉住的不变量**：

- ``agentnodes.__version__`` 必须等于 ``pyproject.toml`` 的 ``[project].version``
  （发布事实源是 pyproject，运行时读的是包元数据）；
- CLI 各处的版本默认值必须来自 ``agentnodes.__version__``，不得再有第二份字面量。

**pyproject.toml 的定位**：从本文件所在位置向上找仓库根（而不是依赖当前
工作目录），因此从源码目录、仓库根或任意子目录运行 pytest 都成立。
"""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib  # type: ignore[import-not-found]
else:
    import tomli as tomllib  # type: ignore[import-untyped,no-redef]

import agentnodes
from agentnodes.interfaces.cli.tui.app import ResearchApp
from agentnodes.interfaces.cli.tui.widgets.banner import Banner
from agentnodes.interfaces.cli.ui.banner import print_banner, render_banner

#: CLI 里曾经硬编码过的旧版本号——任何一处再出现都是漂移复发。
_STALE_VERSION = "0.4.2"


def _find_pyproject() -> Path:
    """定位本仓库的 ``pyproject.toml``。

    候选顺序：① 本测试文件所在位置的各级父目录；② 当前工作目录的各级父目录。
    取第一个「存在且 ``[project].name == "agentnodes"``」的候选——只看文件存在
    不足以判定是本仓库的清单（嵌套目录里可能还有别的 pyproject.toml）。
    """
    candidates: list[Path] = []
    for start in (Path(__file__).resolve(), Path.cwd().resolve()):
        candidates.extend(start.parents)

    seen: set[Path] = set()
    for parent in candidates:
        if parent in seen:
            continue
        seen.add(parent)
        candidate = parent / "pyproject.toml"
        if not candidate.is_file():
            continue
        try:
            with candidate.open("rb") as fh:
                data = tomllib.load(fh)
        except (OSError, tomllib.TOMLDecodeError):
            continue
        if data.get("project", {}).get("name") == "agentnodes":
            return candidate

    raise AssertionError(
        "找不到本仓库的 pyproject.toml（已尝试测试文件与当前工作目录的各级父目录）"
    )


def _pyproject_version() -> str:
    """读出 ``pyproject.toml`` 的 ``[project].version``。"""
    with _find_pyproject().open("rb") as fh:
        return tomllib.load(fh)["project"]["version"]


# ── 事实源对齐 ──────────────────────────────────────────────────────────


def test_package_version_matches_pyproject() -> None:
    """``agentnodes.__version__`` 必须等于 pyproject 的 ``[project].version``。

    这是本测试的核心断言：pyproject 改了而 ``__init__.py`` 没同步，这里必红。
    """
    pyproject_version = _pyproject_version()
    assert agentnodes.__version__ == pyproject_version, (
        f"版本漂移：agentnodes.__version__={agentnodes.__version__!r} "
        f"≠ pyproject.toml [project].version={pyproject_version!r}。"
        " 两处必须同时改（改 pyproject 后重新安装包）。"
    )


def test_package_version_is_the_single_source() -> None:
    """CLI 各处的版本默认值必须取自 ``agentnodes.__version__``。"""
    expected = agentnodes.__version__

    for func in (render_banner, print_banner):
        default = inspect.signature(func).parameters["version"].default
        assert default == expected, (
            f"{func.__module__}.{func.__name__} 的 version 默认值是 {default!r}，"
            f"应为 agentnodes.__version__ ({expected!r})"
        )

    for cls in (ResearchApp, Banner):
        default = inspect.signature(cls.__init__).parameters["version"].default
        assert default == expected, (
            f"{cls.__module__}.{cls.__name__} 的 version 默认值是 {default!r}，"
            f"应为 agentnodes.__version__ ({expected!r})"
        )


def test_interactive_cli_version_default_comes_from_package(monkeypatch, capsys) -> None:
    """``agentnodes-interactive --version`` 的默认值必须来自包版本。"""
    from agentnodes.interfaces.cli.interactive import main as interactive_main

    captured: dict[str, str] = {}

    def _fake_print_banner(console, *, model="unknown", version="unknown", mode="cli", width=None):
        captured["version"] = version

    monkeypatch.setattr(interactive_main, "print_banner", _fake_print_banner)
    rc = interactive_main.main(["--banner"])
    assert rc == 0
    assert captured.get("version") == agentnodes.__version__, (
        f"--version 默认值是 {captured.get('version')!r}，"
        f"应为 agentnodes.__version__ ({agentnodes.__version__!r})"
    )
    capsys.readouterr()  # 清掉 banner 之外的 stdout


def test_no_stale_version_literal_in_package() -> None:
    """包内不得再出现旧版本号字面量（防止 CLI 硬编码复发）。"""
    package_root = Path(agentnodes.__file__).resolve().parent
    offenders = [
        path.relative_to(package_root).as_posix()
        for path in sorted(package_root.rglob("*.py"))
        if _STALE_VERSION in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert not offenders, (
        f"包内仍存在硬编码版本号 {_STALE_VERSION!r}：{offenders}。"
        " 版本默认值一律从 agentnodes.__version__ 取。"
    )


# ── 展示层 ──────────────────────────────────────────────────────────────


def test_banner_renders_current_version() -> None:
    """默认横幅渲染出的版本号等于当前包版本。"""
    text = str(render_banner(model="m"))
    assert f"v{agentnodes.__version__}" in text


def test_api_exposes_current_version() -> None:
    """API 暴露给客户端的版本号等于当前包版本。

    ``interfaces/api/app.py`` 用模块级 ``__version__`` 构造 FastAPI
    （``version=__version__``）并放进响应 payload——客户端拿到的就是这个值。
    """
    from agentnodes.interfaces.api import app as api_app

    assert api_app.__version__ == agentnodes.__version__, (
        f"API 暴露的版本号 {api_app.__version__!r} ≠ 包版本 {agentnodes.__version__!r}"
    )


# ── 顶层 CLI --version ────────────────────────────────────────────────


class TestTopLevelVersionFlag:
    """``agentnodes --version`` 必须打印包版本并以退出码 0 结束。

    此前顶层 parser 没注册 ``--version``，argparse 直接报
    "unrecognized arguments: --version" 并以退出码 2 终止——CLI 的
    返回码契约被绕过。
    """

    def test_version_prints_package_version_and_exits_zero(self, capsys):
        from unittest.mock import patch

        from agentnodes.interfaces.cli import main

        with patch("sys.argv", ["prog", "--version"]):
            rc = main()
        assert rc == 0
        captured = capsys.readouterr()
        assert agentnodes.__version__ in captured.out

    def test_version_output_has_no_second_literal(self, capsys):
        """输出行形如 ``agentnodes <版本>``——版本号只来自包，不写第二份字面量。"""
        from unittest.mock import patch

        from agentnodes.interfaces.cli import main

        with patch("sys.argv", ["prog", "--version"]):
            rc = main()
        assert rc == 0
        captured = capsys.readouterr()
        assert f"agentnodes {agentnodes.__version__}" in captured.out
