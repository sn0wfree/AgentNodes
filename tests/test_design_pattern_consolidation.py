"""设计模式维度收敛的**回归锁**（2026-12-10 批次 B）。

锁死三件事（防回退）：

1. **B1** provider 层 DSML 过滤器的实现体**全仓唯一** —— 全仓只有
   `foundation/llm/provider/_dsml_adapter.py` 的 `DsmlFilteringAdapter` 一处；
2. **B2** `DeepSeekAdapter` / `SiliconFlowAdapter` 都**继承**
   `DsmlFilteringAdapter`，且不再各自定义这 5 个覆写方法；
3. **B4** `UserDB.count_users` 的实现体**全仓唯一**，`user_count` 是薄委托。

**为什么用 AST 口径而不是「跑一遍看结果对不对」**：跑一遍只能证明**行为**没变，
证明不了**实现没被复制**。有人把 `sanitize_delta` 再抄回 `deepseek.py`，
行为照样全绿 —— 只有 AST 断言能拦住。

**判定口径（避免误伤同名的其它实现）**：`fix_delta` / `sanitize_delta` 这些
**方法名**在 `ProviderAdapter`（基类默认透传）与 `MiniMaxAdapter`
（<think> 状态机，另一种行为）里另有定义 —— 那**不是**重复。B1 判的是
「**方法体里引用 DSML 专属件**（`strip_dsml_text` / `StreamDsmlFixer`）的类
全仓只有一个」—— docstring 里的提及**不算**。
"""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "agentnodes"

#: DSML 过滤器在两个渠道间逐字相同的那 5 个**覆写**方法（__init__ 单列）。
DSML_OVERRIDES = (
    "fix_delta",
    "extract_thinking_from_delta",
    "extract_thinking_from_message",
    "sanitize_delta",
    "sanitize_message",
)

#: DSML 专属件 —— 只被真正的 DSML 过滤实现引用。
DSML_NAMES = frozenset({"strip_dsml_text", "StreamDsmlFixer"})

#: B1：DSML 过滤器的实现体唯一所在处。
DSML_HOME = "foundation/llm/provider/_dsml_adapter.py"

#: B4：count_users 的实现体唯一所在处。
USER_DB = "interfaces/api/user_db.py"


def _body_of(fn: ast.AST) -> list[ast.stmt]:
    """函数体去掉 docstring。"""
    body = list(fn.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    return body


def _classes_referencing_dsml() -> list[tuple[str, str]]:
    """全仓找出「方法体里引用了 DSML 专属件」的类。返回 (相对路径, 类名)。

    docstring 里的提及**不算**（基类 `ProviderAdapter` 的文档里就写了 DSML，
    但它只是透传默认实现，不是 DSML 过滤）。
    """
    hits: list[tuple[str, str]] = []
    for path in sorted(SRC.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        rel = path.relative_to(SRC).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            refs: set[str] = set()
            for item in node.body:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for st in _body_of(item):
                    for sub in ast.walk(st):
                        if isinstance(sub, ast.Name) and sub.id in DSML_NAMES:
                            refs.add(sub.id)
                        elif (
                            isinstance(sub, ast.Attribute) and sub.attr in DSML_NAMES
                        ):
                            refs.add(sub.attr)
            if refs:
                hits.append((rel, node.name))
    return hits


def _method_defs(method_name: str) -> list[tuple[str, str, int]]:
    """全仓找出定义了指定方法的类方法。返回 (相对路径, 类名, 行号)。"""
    hits: list[tuple[str, str, int]] = []
    for path in sorted(SRC.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        rel = path.relative_to(SRC).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        if item.name == method_name:
                            hits.append((rel, node.name, item.lineno))
    return hits


def _class_method_names(rel_path: str, class_name: str) -> set[str]:
    """指定文件里某个类自己定义的方法名集合（不含继承来的）。"""
    path = SRC / rel_path
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {
                item.name
                for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
    raise AssertionError(f"{rel_path} 里找不到类 {class_name}")


# ── B1：DSML 过滤器实现体全仓唯一 ────────────────────────────────────


def test_dsml_filter_implementation_lives_in_exactly_one_class():
    """全仓只有 `DsmlFilteringAdapter` 一处实现 DSML 过滤。"""
    hits = _classes_referencing_dsml()
    assert hits == [(DSML_HOME, "DsmlFilteringAdapter")], (
        f"DSML 过滤实现应只在 {DSML_HOME}:DsmlFilteringAdapter，实测 {hits}"
    )


def test_dsml_base_defines_all_five_overrides():
    """公共基类自己把这 5 个覆写方法都定义齐。"""
    from agentnodes.foundation.llm.provider._dsml_adapter import DsmlFilteringAdapter

    for method in DSML_OVERRIDES:
        assert method in vars(DsmlFilteringAdapter), (
            f"`DsmlFilteringAdapter` 缺少方法 `{method}`"
        )


def test_channel_adapters_no_longer_define_dsml_methods():
    """两个渠道文件里**不再**自带 DSML 覆写实现（防止有人抄回去）。"""
    for rel, cls in (
        ("foundation/llm/provider/deepseek.py", "DeepSeekAdapter"),
        ("foundation/llm/provider/siliconflow.py", "SiliconFlowAdapter"),
    ):
        own = _class_method_names(rel, cls)
        for method in DSML_OVERRIDES:
            assert method not in own, (
                f"{rel} 的 {cls} 又自己定义了 {method} —— 应收敛回公共基类"
            )


# ── B2：两个渠道类继承公共基类 ────────────────────────────────────────


def test_both_channel_adapters_inherit_shared_base():
    from agentnodes.foundation.llm.provider._dsml_adapter import DsmlFilteringAdapter
    from agentnodes.foundation.llm.provider.deepseek import DeepSeekAdapter
    from agentnodes.foundation.llm.provider.siliconflow import SiliconFlowAdapter

    for cls in (DeepSeekAdapter, SiliconFlowAdapter):
        assert issubclass(cls, DsmlFilteringAdapter), (
            f"`{cls.__name__}` 必须继承 `DsmlFilteringAdapter`"
        )


def test_channel_adapters_keep_their_own_identity():
    """收敛实现**不能**把渠道身份信息也抹掉。"""
    from agentnodes.foundation.llm.provider.deepseek import DeepSeekAdapter
    from agentnodes.foundation.llm.provider.siliconflow import SiliconFlowAdapter

    deepseek = DeepSeekAdapter()
    silicon = SiliconFlowAdapter()

    assert deepseek.name == "deepseek"
    assert silicon.name == "siliconflow"
    assert deepseek.default_base_url != silicon.default_base_url
    assert deepseek.default_model != silicon.default_model
    # 渠道级 max_tokens 兜底仍是各自声明的（DeepSeek 走基类默认，SiliconFlow 显式 16384）。
    assert SiliconFlowAdapter.fallback_max_tokens == 16384
    assert DeepSeekAdapter.fallback_max_tokens != 16384


# ── B4：count_users 实现体唯一，user_count 是薄委托 ────────────────────


def test_count_users_implementation_is_unique_in_repo():
    """`count_users` 的实现体全仓唯一（在 user_db.py 的 UserDB 类里）。"""
    hits = _method_defs("count_users")
    assert len(hits) == 1, (
        f"`count_users` 的实现体必须全仓唯一，实测 {len(hits)} 处: {hits}"
    )
    rel, cls_name, line = hits[0]
    assert rel == USER_DB and cls_name == "UserDB", (
        f"`count_users` 应在 {USER_DB} 的 UserDB 里，实际 {rel}:{cls_name}"
    )


def test_user_count_is_a_thin_delegate():
    """`user_count` 只做转调（函数体恰好一条 return）。"""
    path = SRC / USER_DB
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "UserDB":
            for item in node.body:
                if isinstance(item, ast.FunctionDef) and item.name == "user_count":
                    body = _body_of(item)
                    assert len(body) == 1, (
                        f"`user_count` 应只有一条语句，实测 {len(body)} 条"
                    )
                    ret = body[0]
                    assert isinstance(ret, ast.Return), "`user_count` 应以 return 收尾"
                    call = ret.value
                    assert isinstance(call, ast.Call), "`user_count` 应转调一个方法"
                    func = call.func
                    assert (
                        isinstance(func, ast.Attribute)
                        and func.attr == "count_users"
                    ), "`user_count` 应转调 `count_users()`"


def test_user_count_and_count_users_agree():
    """两个公开名字给出同一个数（转调不能改变语义）。"""
    from agentnodes.interfaces.api.user_db import UserDB

    db = UserDB.__new__(UserDB)  # 不落库：只验证两个名字走同一实现
    calls: list[str] = []

    def fake_count() -> int:
        calls.append("count_users")
        return 3

    db.count_users = fake_count  # type: ignore[method-assign]
    assert db.user_count() == 3
    assert calls == ["count_users"], "`user_count()` 必须走 `count_users()`"
