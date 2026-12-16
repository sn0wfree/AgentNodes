## 5. 实测结果（批次完成后回填）

### 5.1 端到端：脏树与干净树产物完全一致（本批的核心验收）

两棵树都从 `git archive HEAD` 导出、**只注入陈旧 `build/lib` 残留**，
再走构建入口 `python scripts/dev/build_package.py`：

| 树 | wheel 条目数 | 幽灵条目 | 退出码 |
|---|---|---|---|
| 脏树（有残留） | **590** | **0** | 0 |
| 干净树 | **590** | **0** | 0 |

⇒ **条目数完全一致、两侧零幽灵** ⇒ 构建入口的「从 sdist 构建 wheel」
确实结构性免疫陈旧残留（脏树的残留被清理，且 wheel 根本不从源码树构建）。

### 5.2 检测脚本（两个方向都能抓到；旧版本 wheel 不误报，见 §5.4 其二）

注入幽灵文件后跑 `scripts/arch/check_packaging_hygiene.py`：

    [X] build/lib 有 2 个源码中已不存在的残留：
        build/lib/agentnodes/kernel/orchestration/config_hub.py
        build/lib/agentnodes/kernel/workflow/orchestrate_guard.py
    [OK] dist/*.whl 无幽灵条目
    （退出码 1）

两个方向分别验证：① 构建前残留（`build/lib`）；② 构建后幽灵条目（wheel 内）。

### 5.3 回归钉

`tests/test_packaging_hygiene.py` **8 passed**：

1. 注入残留 ⇒ 检测必须报出（反向检验，R-019）；
2. 无残留 ⇒ 不得误报（正向前提）；
3. 注入 wheel 幽灵条目 ⇒ 必须报出；
4. **注入 wheel 里的数据文件幽灵 ⇒ 必须报出**（§5.8 的漏检钉）；
5. 源码中存在的 `.tcss` 不得误报、`.pyc` 不算幽灵（扩范围后的正向前提）；
6. `--clean` 只删幽灵残留，**不碰**源码里仍存在的文件；
7. **安全前提**：构建入口清理输出目录时**只删本项目产物**，无辜文件不被删（§5.5 其三）；
8. **核心契约**：构建入口的 wheel 确实在 sdist 解包目录里构建（不在源码树、
   且其中无 `build/lib`）⇒ 免疫成立。

### 5.4 顺带订正的两处口径错误（实测/推理各捕一处）

检测脚本初版把 `build/lib/<rel>` 的源码对应物算成 `src/<rel>`，
**漏掉了整个 `agentnodes/` 包目录这一层** ⇒ 注入的幽灵文件**没被检出**（假绿）。
正确口径：`build_py` 把**包目录** `src/agentnodes/` 拷到 `build/lib/agentnodes/`
⇒ `build/lib/<rel>` 的对应物是 `src/<rel>`（不是 `src/agentnodes/<rel>`）。
修正后注入文件被如实检出。

**其二（推理捕获，避免误报）**：ghost 扫描原本会把 `dist/` 里的**旧版本** wheel
也判成污染——旧 wheel 含当年存在、如今已删除的模块是**正常的**（历史，不是污染）。
⇒ 扫描**只限当前版本**的 wheel：判据 =「当前版本」且「源码里已不存在」同时成立。

### 5.5 两处收尾修正（自审发现）

**其一：CI 检查排在构建**之前** ⇒ 几乎恒绿。**
构建前 `dist/` 与 `build/` 都是空的 ⇒ 检查什么也检不到，护不住**真正要发布**的产物。
⇒ 检查挪到**构建之后**：此时 `dist/` 里就是即将发布的 wheel，检出幽灵条目就不发布。

**其二：`dist/` 里的陈旧产物会被 `twine upload dist/*` 一并扫走。**
实测：预先放一个 `agentnodes-0.6.0-py3-none-any.whl` 在 `dist/`，构建后它仍在 ⇒
`twine upload dist/*` 会把**上一版本**的 wheel 也发出去。
⇒ 构建入口构建前先清掉输出目录里的陈旧产物。
实测：构建后 `dist/` 只剩 `agentnodes-0.7.0-py3-none-any.whl`。

**其三（自审发现，已修）：清理的粒度必须是「本项目的产物」，不是「目录里所有文件」。**
初版实现是 `[p for p in out_dir.glob("*") if p.is_file()]` ⇒ **删掉输出目录里的
所有文件**。而 `--out-dir` 是用户传的参数，指错（例如指到有别的文件的目录）
就会把无辜文件删掉。
⇒ 收紧为只删 `agentnodes-*.whl` / `agentnodes-*.tar.gz` / `agentnodes-*.zip`
这类**本项目**产物，输出目录里的其它文件（说明、笔记、别的项目的产物）一律不碰。
新增回归钉：清理只认自己的陈旧产物，且 `notes.md`、`otherpkg-*.whl` 都不被删。

### 5.6 声明与 workflow

- **`MANIFEST.in` 未改动**（打包声明本就正确，问题在构建环境的残留）。
  实测复核：在 sdist 里**加/不加** `prune build` / `prune dist`，结果**完全一致**
  （1322 成员、build/ 成员 0、dist/ 成员 0、幽灵 0）⇒ 当前 setuptools 行为下
  这两行本就是 no-op，加了是越界（且无作用），**已撤回**。
- `.github/workflows/python-publish.yml`：构建**之后**跑一次检测，检出幽灵条目就
  **不发布**（而不是带着幽灵产物发布）。
- **CI 侧续作（2026-12-16）**：本批把「清陈旧产物 / 从 sdist 构建 / 复核产物」
  装进了**构建入口** `scripts/dev/build_package.py`，但 **CI 当时并没有走那个入口**
  （仍是 `python -m build`，而它**不清输出目录** ⇒ 陈旧产物会被
  `twine upload dist/*` 一并发出去）。⇒ 发布路径已改走仓库构建入口，
  详见 [`publish-path-artifact-hygiene-20261216.md`](publish-path-artifact-hygiene-20261216.md)。

### 5.7 未改 `src/` 下任何 `.py` ⇒ 体量数字不变，无需刷新架构图。

### 5.8 收尾复核：ghost 扫描漏掉数据文件（实测捕获，已修）

本批交付物的**自审**发现：ghost 扫描只查 `.py`，但**陈旧残留同样会带进
数据文件**。实测（干净树导出 → 注入
`build/lib/agentnodes/interfaces/cli/tui/ghost_styles.tcss` → `pip wheel .`）：

| 产物 | 幽灵条目 |
|---|---|
| wheel | **`agentnodes/interfaces/cli/tui/ghost_styles.tcss`**（确实进去了） |
| 卫生检测脚本退出码 | **0（报绿！假绿）** |

⇒ 只查 `.py` ⇒ 数据文件幽灵**逃过检测**。而本仓随包数据文件占比很高
（yaml 37 / json 6 / jsonl 2 / toml 8 / tcss 2 / md 49），这不是边角情况。

**修法**：ghost 扫描扩到**所有包内文件**（排除 `__pycache__`/`.pyc`——
构建期产物，不是源码资产），检测脚本与构建入口的复核**共用同一实现**
（`find_ghost_entries_in_wheel`）⇒ 两处口径不会漂移。

**扩范围后的误报核对**：拿实测构建出的 wheel（591 条目 = §5.1 干净树口径
590 + 注入的那 1 个幽灵，含 dist-info）逐条比对源码，**只有注入的那个幽灵**
被报出，其余包内条目全部命中源码 ⇒ 扩展扫描**不引入误报**。

新增 2 条回归钉（注入法 + 正向前提）：
数据文件幽灵必检出；源码中存在的 `.tcss` 不得误报、`.pyc` 不算幽灵。
