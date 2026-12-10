"""声明式 argparse 选项表（L4 通用件）。

**为什么有这一层**：CLI 的命令注册代码里，选项定义本质是**数据**（flags +
``add_argument`` 关键字），却写成一长串 ``parser.add_argument(...)`` 调用。
写成表之后两件事成为可能：同一组选项被多个子命令复用（:func:`opts_parent`）、
选项面成为可遍历的数据（将来可由它生成文档/补全），而不是只能靠读代码。

**范围（2026-12-10 实测）**：4 个 CLI 文件共 115 处 ``add_argument``，占 182 行；
其中 88 处本来就是单行——把单行搬进表**不省行、还伤可读性**，所以只收两类：
多行写法（一处分 3-6 行）与跨子命令重复的 flag。
"""
from __future__ import annotations

import argparse
from typing import Any, Mapping, Sequence, Union

#: 一个选项：(flags, add_argument 关键字参数)。flags 可为单个字符串或序列。
Opt = tuple[Union[str, Sequence[str]], Mapping[str, Any]]


def add_opts(parser: argparse.ArgumentParser, opts: Sequence[Opt]) -> None:
    """把选项表逐条装到 ``parser`` 上（等价于逐条 ``add_argument``）。"""
    for flags, kwargs in opts:
        if isinstance(flags, str):
            parser.add_argument(flags, **kwargs)
        else:
            parser.add_argument(*flags, **kwargs)


def opts_parent(opts: Sequence[Opt]) -> argparse.ArgumentParser:
    """构造承载共享选项的 parent parser（``add_help=False``，供 ``parents=`` 复用）。"""
    parent = argparse.ArgumentParser(add_help=False)
    add_opts(parent, opts)
    return parent


__all__ = ["Opt", "add_opts", "opts_parent"]
