"""A 类时间戳 helper 收敛 —— 回归测试。

对应方案：`docs/design/timestamp-helper-consolidation-20261209.md`
（survey `code-reuse-and-class-refactoring-survey-20261209.md` §3.1 顺位 2）。

**这份测试钉住 4 件事**：

1. **A 类实现体全仓唯一** —— tz-aware ISO 时间戳只剩
   `foundation/storage/sqlite.py::now_iso` 一份实现，其余调用方都是**引用**；
2. **B / C 两类没被顺手合并** —— B 类（秒级 + `Z`）是事件 schema 的一部分，
   C 类（naive）有「与旧实现逐字节相同」的不变量，两者都必须留在原地；
3. **同名不同语义没被压平** —— 仓内三份 `_utc_now_iso` 里，
   `interfaces/api/session/service.py` 那份是 **naive**，另两份是 tz-aware；
   垫片必须继续转出**同一对象**；
4. **调用方引用的确实是同一个 `now_iso`** —— 而不是各自复制的同款实现。
"""

from __future__ import annotations

import ast
import importlib
import re
from datetime import timedelta
from pathlib import Path

import pytest

#: 仓库根（tests/ 的上一级）。
ROOT = Path(__file__).resolve().parents[1]
#: 包源码根（路径相对此目录，如 `foundation/storage/sqlite.py`）。
SRC = ROOT / "src" / "agentnodes"

#: A 类的**唯一合法实现体**：tz-aware ISO，微秒精度。
A_CLASS_BODY = "datetime.now(timezone.utc).isoformat()"

#: A 类公共件的定义位置。
A_CLASS_HOME = "foundation/storage/sqlite.py"
A_CLASS_NAME = "now_iso"

#: A 类曾经被抄了 5 份 —— 这 4 个位置现在都必须是**引用**而非复制。
A_CLASS_CONSUMERS = [
    "foundation/llm/model_catalog.py",
    "kernel/session/models.py",
    "kernel/session/store.py",
    "kernel/workflow/store.py",
]

#: B 类（秒级 + `Z` 后缀）必须留在原地的模块 —— 事件 schema 的一部分。
B_CLASS_MODULES = [
    "agentnodes.kernel.evolution.genome_proposals",
    "agentnodes.kernel.evolution.proposal_service",
    "agentnodes.kernel.orchestration.genome_version",
    "agentnodes.kernel.orchestration.ticket",
]

#: C 类（naive，与旧实现逐字节相同）的模块 —— 兼容性不变量。
C_CLASS_MODULE = "agentnodes.kernel.session.service"

#: tz-aware、微秒、`+00:00` 后缀。
RE_A_CLASS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00$")
#: 秒级、`Z` 后缀（B 类）。
RE_B_CLASS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
#: naive、微秒、**无** tz 后缀（C 类）。
RE_C_CLASS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}$")


# ── 工具 ────────────────────────────────────────────────────────────


def _is_datetime_ref(node: ast.AST) -> bool:
    """指代 datetime 吗？允许别名写法（`datetime` / `_dt.datetime`）。"""
    if isinstance(node, ast.Name):
        return node.id.endswith("datetime")
    if isinstance(node, ast.Attribute):
        return node.attr == "datetime"
    return False


def _is_utc_ref(node: ast.AST) -> bool:
    """指代 timezone 吗？允许别名写法（`timezone` / `_dt.timezone`）。"""
    if isinstance(node, ast.Name):
        return node.id.endswith("timezone")
    if isinstance(node, ast.Attribute):
        return node.attr == "timezone"
    return False


def _is_now_call(node: ast.AST) -> bool:
    """`datetime.now(timezone.utc)` —— A 类时间戳的「取当前时刻」那半截。"""
    if not (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "now"
    ):
        return False
    if not _is_datetime_ref(node.func.value):
        return False
    if len(node.args) != 1:
        return False
    # 注意：`timezone.utc` 是 **Attribute**，不是 Call。
    arg = node.args[0]
    return (
        isinstance(arg, ast.Attribute)
        and arg.attr == "utc"
        and _is_utc_ref(arg.value)
    )


def _is_iso_of_now(node: ast.AST, bound: dict) -> bool:
    """「转 ISO」那半截：`X.isoformat()`，X 是取当前时刻或绑定到它的局部变量。

    局部变量这一支覆盖早期实现会漏检的形态——先赋值再转 ISO：

        now = datetime.now(timezone.utc)
        return now.isoformat()
    """
    if not (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "isoformat"
    ):
        return False
    recv = node.func.value
    if _is_now_call(recv):
        return True
    if isinstance(recv, ast.Name) and recv.id in bound:
        return _is_now_call(bound[recv.id])
    return False


def _is_timestamp_helper(fn: ast.AST) -> bool:
    """判断一个函数是不是「一个时间戳 helper」—— 而不是更大函数里的内联用法。

    口径：函数体（去掉 docstring 后）= 可选的 import + 可选的一条赋值 +
    **恰好一条 return**，且 return 的就是 A 类表达式（或指向那条赋值）。

    这样能覆盖本仓见过的全部写法：

    - `return datetime.now(timezone.utc).isoformat()`
    - `import datetime as _dt` + `return _dt.datetime.now(...).isoformat()`
    - `ts = datetime.now(timezone.utc).isoformat()` + `return ts`

    而**内联**用法（如 `"created_at": datetime.now(timezone.utc).isoformat()`
    写在字典里、或作为 SQL 参数）落在更大的函数体里，不会被算成「又抄了一份」。
    """
    if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    body = list(fn.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]  # 去掉 docstring
    i = 0
    while i < len(body) and isinstance(body[i], (ast.Import, ast.ImportFrom)):
        i += 1
    # 允许若干条局部赋值，记录「名字 -> 表达式」，用于识别
    # 「先把当前时刻存进变量、再对它转 ISO」这种写法。
    bound: dict = {}
    while (
        i < len(body)
        and isinstance(body[i], ast.Assign)
        and len(body[i].targets) == 1
        and isinstance(body[i].targets[0], ast.Name)
    ):
        bound[body[i].targets[0].id] = body[i].value
        i += 1
    if i != len(body) - 1:
        return False
    ret = body[i]
    if not isinstance(ret, ast.Return) or ret.value is None:
        return False
    if _is_iso_of_now(ret.value, bound):
        return True
    # 「ts = 当前时刻转 ISO」之后「return ts」
    if isinstance(ret.value, ast.Name) and ret.value.id in bound:
        return _is_iso_of_now(bound[ret.value.id], bound)
    return False


def _a_class_defs() -> list[tuple[str, str, int]]:
    """扫描 `src/`，找出所有「A 类时间戳 helper」的定义点。"""
    hits: list[tuple[str, str, int]] = []
    for path in sorted(SRC.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if _is_timestamp_helper(node):
                hits.append(
                    (path.relative_to(SRC).as_posix(), node.name, node.lineno)
                )
    return hits


def _module_top_names(module) -> set[str]:
    """模块**自己定义**的顶层名字（AST 推导，不含 import 进来的名字）。"""
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for n in tree.body:
        if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(n.name)
        elif isinstance(n, ast.Assign):
            names.update(t.id for t in n.targets if isinstance(t, ast.Name))
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name):
            names.add(n.target.id)
    return names


# ── 1. A 类实现体唯一 ──────────────────────────────────────────────


def test_a_class_implementation_exists_in_exactly_one_place():
    """A 类实现体全仓**只有 1 份**，且就是公共件 `now_iso`。

    改前是 5 份（session models / session store / workflow store /
    model catalog / sqlite），收敛后其余 4 处必须变成引用。

    **为什么用「全仓」口径而不是限死那 5 个文件**：这条门禁要拦的是
    **任何人**再写一份同款实现——包括写进第 6、第 7 个文件的新代码。
    限死已知文件等于只防已发生的，不防新发生的。

    **全仓口径不会误伤 B / C 类**：本仓所有 B 类（秒级 + Z 后缀）与
    C 类（naive）的 ISO 转换接收者都不是「取当前时刻」本身，形状上不可混淆
    （分别由 `test_b_class_helper_stays_local` 与
    `test_c_class_helper_stays_naive` 各自钉住）。
    """
    hits = _a_class_defs()
    located = [(p, n) for p, n, _ in hits]
    assert located == [(A_CLASS_HOME, A_CLASS_NAME)], (
        "A 类时间戳实现体必须全仓唯一（"
        f"{A_CLASS_HOME}::{A_CLASS_NAME}），实际命中 {len(hits)} 处: {hits}"
    )

    # 公共件的实现体必须**逐字**就是 A 类表达式 —— 不许被换皮。
    import ast as _ast

    from agentnodes.foundation.storage import sqlite

    tree = _ast.parse(Path(sqlite.__file__).read_text(encoding="utf-8"))
    fn = next(
        n for n in _ast.walk(tree)
        if isinstance(n, _ast.FunctionDef) and n.name == A_CLASS_NAME
    )
    ret = fn.body[-1]
    assert isinstance(ret, _ast.Return)
    assert _ast.unparse(ret.value) == A_CLASS_BODY, (
        f"公共件实现体被换皮了: {_ast.unparse(ret.value)!r}"
    )


@pytest.mark.parametrize("rel_path", A_CLASS_CONSUMERS)
def test_a_class_consumer_has_no_local_copy(rel_path: str):
    """曾经的 5 份实现里，这 4 个位置现在**不得**再有本地副本。"""
    path = SRC / rel_path
    assert path.exists(), f"路径不存在: {rel_path}"
    local = [
        (p, n, ln)
        for p, n, ln in _a_class_defs()
        if p == rel_path
    ]
    assert not local, f"{rel_path} 又抄了一份 A 类时间戳实现: {local}"


def test_all_a_class_consumers_share_the_same_object():
    """4 个调用方引用的 `now_iso` **是同一个对象** —— 引用，不是复制。"""
    from agentnodes.foundation.llm import model_catalog
    from agentnodes.foundation.storage import sqlite
    from agentnodes.kernel.session import models as session_models
    from agentnodes.kernel.session import store as session_store
    from agentnodes.kernel.workflow import store as workflow_store

    objs = [
        session_models.now_iso,
        session_store.now_iso,
        workflow_store.now_iso,
        model_catalog.now_iso,
        sqlite.now_iso,
    ]
    for obj in objs:
        assert obj is sqlite.now_iso, (
            f"{obj.__module__}.{obj.__qualname__} 不是公共件 "
            f"{A_CLASS_HOME}::{A_CLASS_NAME} 的同一个对象"
        )


# ── 2. B / C 两类没被顺手合并 ──────────────────────────────────────


@pytest.mark.parametrize("module_name", B_CLASS_MODULES)
def test_b_class_helper_stays_local(module_name: str):
    """B 类仍是**模块自己的** `_now_iso`，输出秒级 + `Z`。

    B 类是事件 schema 的一部分（`ticket.py` 的 docstring 明写
    「matches event schema」）—— 改成 A 类会**改变已落库数据的时间戳格式**，
    那是数据迁移问题，不是重构问题。
    """
    module = importlib.import_module(module_name)
    assert "_now_iso" in _module_top_names(module), (
        f"{module_name} 的本地 _now_iso 不见了 —— B 类不得合并进 A 类"
    )
    out = module._now_iso()
    assert RE_B_CLASS.match(out), (
        f"{module_name}._now_iso() 输出不是秒级 + Z 后缀: {out!r}"
    )


def test_b_class_modules_do_not_use_shared_now_iso():
    """B 类模块**不得**改用 A 类公共件 —— 否则已落库格式会被改写。"""
    from agentnodes.foundation.storage.sqlite import now_iso

    for module_name in B_CLASS_MODULES:
        module = importlib.import_module(module_name)
        assert getattr(module, "now_iso", None) is None, (
            f"{module_name} 引入了 A 类公共件 now_iso —— "
            f"B 类必须保持秒级 + Z 的自有实现"
        )
        assert module._now_iso() != now_iso(), (
            f"{module_name}._now_iso() 与 A 类公共件输出相同 —— "
            f"B 类语义被改写了"
        )


def test_c_class_helper_stays_naive():
    """C 类仍是 naive ISO（**不带** `+00:00`）—— 与旧实现逐字节相同的不变量。"""
    module = importlib.import_module(C_CLASS_MODULE)
    assert "_utc_now_iso" in _module_top_names(module), (
        f"{C_CLASS_MODULE} 的本地 _utc_now_iso 不见了 —— C 类不得合并"
    )
    out = module._utc_now_iso()
    assert RE_C_CLASS.match(out), (
        f"{C_CLASS_MODULE}._utc_now_iso() 输出不是 naive ISO: {out!r}"
    )
    parsed = __import__("datetime").datetime.fromisoformat(out)
    assert parsed.tzinfo is None, "C 类必须保持 naive（无 tzinfo）"


# ── 3. 同名不同语义没被压平 ────────────────────────────────────────


def test_three_utc_now_iso_names_keep_their_own_semantics():
    """仓内 3 份 `_utc_now_iso`：2 份 tz-aware、1 份 naive —— 语义不得压平。"""
    from agentnodes.interfaces.api.session import models as api_models
    from agentnodes.interfaces.api.session import service as api_service
    from agentnodes.interfaces.api.session import store as api_store
    from agentnodes.kernel.session import models as session_models
    from agentnodes.kernel.session import service as session_service
    from agentnodes.kernel.session import store as session_store

    # 垫片与 kernel 侧必须是**同一对象**（双入口同源）。
    assert api_models._utc_now_iso is session_models._utc_now_iso
    assert api_store._utc_now_iso is session_store._utc_now_iso
    assert api_service._utc_now_iso is session_service._utc_now_iso

    # tz-aware 两份：与 A 类公共件同格式。
    assert RE_A_CLASS.match(session_models._utc_now_iso())
    assert RE_A_CLASS.match(session_store._utc_now_iso())

    # naive 一份：**不带** tz 后缀。
    assert RE_C_CLASS.match(session_service._utc_now_iso())

    # 三者**不是**同一个对象 —— 同名不同语义。
    assert session_models._utc_now_iso is not session_service._utc_now_iso
    assert session_store._utc_now_iso is not session_service._utc_now_iso
    assert session_models._utc_now_iso is not session_store._utc_now_iso


def test_shims_still_reexport_utc_now_iso():
    """4 个垫片的 `_utc_now_iso` 仍在 `__all__` 里 —— 名字不能消失。"""
    from agentnodes.interfaces.api.session import models as api_models
    from agentnodes.interfaces.api.session import service as api_service
    from agentnodes.interfaces.api.session import store as api_store
    from agentnodes.kernel import session as kernel_session

    for module in (
        api_models,
        api_store,
        api_service,
        kernel_session,
    ):
        assert "_utc_now_iso" in module.__all__, (
            f"{module.__name__} 的 __all__ 里没有 _utc_now_iso —— "
            f"垫片必须继续转出这个名字"
        )


def test_kernel_delegates_keep_kernel_module_ownership():
    """kernel 侧的委托**必须**定义在 kernel 层。

    `tests/test_session_kernel_migration.py` 钉死 `__module__` 以
    `agentnodes.kernel.session` 开头 —— 若把 `_utc_now_iso` 直接别名成
    foundation 的 `now_iso`，`__module__` 会变成
    `agentnodes.foundation.storage.sqlite`，契约即破。
    """
    from agentnodes.kernel.session import models as session_models
    from agentnodes.kernel.session import store as session_store

    for module in (session_models, session_store):
        owner = module._utc_now_iso.__module__
        assert owner.startswith("agentnodes.kernel.session"), (
            f"{module.__name__}._utc_now_iso.__module__ = {owner!r} —— "
            f"实现已不在 kernel，迁移契约破裂"
        )


# ── 4. 输出格式不变 ────────────────────────────────────────────────


def test_shared_now_iso_format_unchanged():
    """公共件输出仍是 tz-aware + 微秒 + `+00:00`（与收敛前逐字节同格式）。"""
    from agentnodes.foundation.storage.sqlite import now_iso

    out = now_iso()
    assert RE_A_CLASS.match(out), f"now_iso() 输出格式变了: {out!r}"

    import datetime as _dt

    parsed = _dt.datetime.fromisoformat(out)
    assert parsed.tzinfo is not None
    assert parsed.utcoffset() == timedelta(0)
    assert parsed.microsecond == int(out[20:26])


def test_kernel_delegates_return_the_same_shape():
    """kernel 侧两个委托的输出与公共件同格式（收敛后行为不变）。"""
    from agentnodes.foundation.storage.sqlite import now_iso
    from agentnodes.kernel.session import models as session_models
    from agentnodes.kernel.session import store as session_store

    for value in (
        session_models._utc_now_iso(),
        session_store._utc_now_iso(),
        now_iso(),
    ):
        assert RE_A_CLASS.match(value), f"输出格式变了: {value!r}"
