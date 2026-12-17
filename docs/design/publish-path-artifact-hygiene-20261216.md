# 发布路径的产物卫生（2026-12-16）

> 性质：实施设计。承接 [`packaging-build-hygiene-20261209.md`](packaging-build-hygiene-20261209.md)
> 的 **CI 侧**续作：那一批把「产物只反映当前源码」在**本地构建路径**上做实了，
> 但**发布路径**没有走那条路径。

## 1. 问题：发布路径绕过了仓库自己的构建入口

### 1.1 现状实测（2026-12-16）

`.github/workflows/python-publish.yml:29` 的构建步骤是 `python -m build`。

实测（`D:\tools\python312\python.exe -m build --outdir <dir> --no-isolation`，
构建前在输出目录预置一个陈旧产物 `agentnodes-0.6.0-py3-none-any.whl`），
构建后输出目录：

| 输出目录内容 | 说明 |
|---|---|
| `agentnodes-0.6.0-py3-none-any.whl` | **陈旧产物，构建后原样留存** |
| `agentnodes-0.7.0-py3-none-any.whl` | 本次产物 |
| `agentnodes-0.7.0.tar.gz` | 本次产物 |

⇒ `python -m build` **不清理输出目录** ⇒ workflow 里的 `twine upload dist/*`
会把**上一版本的 wheel 一起发到 PyPI**。

### 1.2 为什么 2026-12-09 那一批没修掉

`d87611b7` 把「构建前清掉输出目录里的陈旧产物」加进了**构建入口**
`scripts/dev/build_package.py`（那一批的实测：构建后 `dist/` 只剩本次产物）。

但 **CI 从来没走那个入口** —— 它跑的是 `python -m build`。
⇒ 修复落在**本地路径**上，**发布路径**原样保留 ⇒ 缺陷仍然成立。

### 1.3 边界：产物**内容**本身是干净的

`python -m build` 默认就是「先建 sdist，再从 sdist 建 wheel」⇒ wheel-from-sdist
实测 **590 条目 / 0 幽灵**（见 `packaging-build-hygiene-20261209.md` §5.1）。

⇒ **缺陷只在「输出目录不清陈旧产物」这一条**，不在产物内容。
这个边界决定了下面的方案取舍：不需要重做构建链，只需要把发布路径接到
已经具备清理能力的构建入口上。

## 2. 方案取舍

| 方案 | 能阻止陈旧产物被上传？ | 结论 |
|---|---|---|
| A. workflow 里加一句 `rm -rf dist/*` | 能 | 能修好，但发布路径与本地路径仍是**两条** ⇒ 以后「本地修了、CI 没修」会重演 |
| B. 改上传命令的通配（`twine upload dist/agentnodes-*.whl`） | **不能** | 陈旧的 `agentnodes-0.6.0-py3-none-any.whl` **同样匹配**该通配 ⇒ 无效 |
| C. 把版本号写死进上传命令 | 能 | 每次发版都要改 workflow ⇒ 漏改就错发 |
| **D. CI 改走仓库构建入口 `scripts/dev/build_package.py`** | **能** | ✅ **采纳** |

**D 的额外好处**：构建入口已经具备三件事——

1. 构建前清掉输出目录里**本项目**的陈旧产物；
2. **从 sdist 构建 wheel**（结构性免疫 `build/lib` 残留）；
3. 构建后复核产物无幽灵条目，不通过即退出码非 0 ⇒ CI 停在发布之前。

本地发布与 CI 发布从此**同一条路径**。

## 3. 改动清单

| 文件 | 改动 |
|---|---|
| `.github/workflows/python-publish.yml` | 构建步骤 `python -m build` → `python scripts/dev/build_package.py`；依赖里 `build` 不再需要，改装 `setuptools`（构建入口直接调用 setuptools 的 `build_meta`）+ `wheel` + `twine` |
| `scripts/dev/build_package.py` | 末尾加一道复核：**输出目录里除本次两个产物外，不得再有可分发文件**（否则 `twine upload dist/*` 会把它们一起发出去）⇒ 退出码非 0，CI 停在发布之前 |
| `tests/test_packaging_hygiene.py` | 回归钉：① 注入法——构建后输出目录多出可分发文件 ⇒ 必须报出来；② workflow 声明断言——不得再出现 `python -m build` |

## 4. 回归钉（含注入法，R-019）

- **注入法①**：假 builder 在构建过程中往输出目录写入一个额外的可分发文件
  ⇒ 构建入口必须**失败**（退出码非 0）并指名该文件。
  没有这条，主断言可能因检测器失效而恒真（R-009：禁止空集合通过）。
- **注入法②**：把 workflow 文本里的构建步骤改回 `python -m build` ⇒ 声明检查必须报出来。
- **正向前提**：干净输出目录 ⇒ 构建入口成功，且输出目录恰好 2 个文件。

## 5. 明确不做的事

- **不改打包声明**（`MANIFEST.in` / `pyproject.toml` 的 package-data）——
  声明本就正确（见 `packaging-build-hygiene-20261209.md` §5.6 的实测复核）。
- **不改 `twine upload` 命令的形态**（保留 `dist/*` 通配）——
  靠构建入口保证输出目录干净，而不是靠发布命令去猜哪些文件该发。
- **不引入新的发布脚本**：构建入口已是仓库的既有入口，CI 侧只换调用方式。
- **不改产物内容**：`python -m build` 默认已是 sdist→wheel-from-sdist，
  内容本来就是干净的（§1.3），不做多余改动。

## 6. 回滚

- 单点回退：`git revert <本批 commit>`；
- 或只回退 workflow 两处（构建步骤 + 依赖行），CI 退回 `python -m build`
  —— 产物内容仍然干净（§1.3），只是重新失去「清陈旧产物」这道闸。

## 7. 实测结果（批次完成后回填）

### 7.1 修前：`python -m build` 不清输出目录（复现）

`D:\tools\python312\python.exe -m build --outdir <dir> --no-isolation`，
构建前预置 `agentnodes-0.6.0-py3-none-any.whl`：

| 构建后输出目录 | 说明 |
|---|---|
| `agentnodes-0.6.0-py3-none-any.whl` | **陈旧产物，原样留存** |
| `agentnodes-0.7.0-py3-none-any.whl` | 本次产物 |
| `agentnodes-0.7.0.tar.gz` | 本次产物 |

⇒ 与 §1.1 一致：`python -m build` **不清输出目录**。

### 7.2 修后：本地等价模拟 CI 三步（构建 → 复核 → 卫生检测）

构建前在 `dist/` 预置三个文件：`agentnodes-0.6.0-py3-none-any.whl`（陈旧）、
`agentnodes_0.6.0-py3-none-any.whl`（**下划线变体**）、`notes.md`（非分发文件）。

| 步骤 | 结果 |
|---|---|
| `python scripts/dev/build_package.py`（第一次） | **退出码 1** —— 陈旧的 `agentnodes-0.6.0-*.whl` 被清理；但**下划线变体**不被清理规则命中（只认本项目 `agentnodes-*`）⇒ 被 `[5/5]` 复核拦下并指名 ⇒ `twine upload dist/*` 发不出去 |
| 同上（手工删掉下划线变体后重跑） | **退出码 0**；`dist/` = `agentnodes-0.7.0-py3-none-any.whl` + `agentnodes-0.7.0.tar.gz` + `notes.md`（**非分发文件未被删** ✅） |
| `python scripts/arch/check_packaging_hygiene.py` | `[OK] build/lib 无残留` / `[OK] dist/*.whl 无幽灵条目`，**退出码 0** |

⇒ 「陈旧产物被一并上传」这条路径被**两处**堵住：① 清理（常规命名）；
② 末尾复核（漏网的命名变体 / 别的项目的产物）——两处都以**非零退出码**中止 CI。

**行为边界（刻意从严，需知情）**：`--out-dir` 若指向一个**共享目录**（里面躺着
别的项目的 wheel），构建入口现在会**硬失败**（实测：输出目录预置
`otherpkg-1.0.0-py3-none-any.whl` + `notes.md` ⇒ 退出码 **1**，指名
`otherpkg-1.0.0-py3-none-any.whl`；`notes.md` 这样的**非分发文件不被拦**）。
理由：`twine upload dist/*` 会把那个 wheel 一起发出去——放行等于默认放行错发。
⇒ 本地发布请用**专用输出目录**（仓库默认的 `dist/` 即是）。

### 7.3 发布上传验证（**真 twine CLI** 打本地桩索引，2026-12-16）

**做法**：用**离线解包**的 twine 7.0.0（外加它的两个小依赖 `rfc3986`/`id`）
对 `http://127.0.0.1:8765/` 上一个自建的桩索引跑**真实的 `twine upload`**——
桩服务器把每次 POST 的 multipart 文件名记进日志。**没有向 PyPI 发任何请求**。
CI 步骤按 workflow 原文逐条复刻：fresh checkout（`git archive HEAD`）→ 构建入口 →
卫生检测 → `twine upload dist/*`。

| 场景 | `dist/` 内容 | 构建入口 | 真 twine 实际发出的请求 |
|---|---|---|---|
| A 全新 runner | 2 个本次产物 | 退出码 0 | **2 个 POST**：`agentnodes-0.7.0-py3-none-any.whl` + `agentnodes-0.7.0.tar.gz`（退出码 0） |
| B 复用 runner 留了 `agentnodes-0.6.0-*.whl` | 清理后 2 个 | 退出码 0 | **2 个 POST**（同上） |
| C 复用 runner 留了 `otherpkg-1.0.0-*.whl` | 3 个 | **退出码 1**（`[5/5]` 指名该文件） | **CI 停在发布之前，0 个请求** |
| D `dist/` 里有 `notes.md`（非分发文件） | 3 个 | 退出码 0 | twine 抛 `InvalidDistribution` ⇒ **整个上传中止，0 个请求**（fail-safe，不误发） |

**反事实对照（修前状态）**：把 `dist/` 还原成「陈旧产物还在」的样子
（`agentnodes-0.6.0-*.whl` + 本次的两个），真 twine **确实发出 3 个 POST**
（0.6.0 陈旧 wheel + 0.7.0 wheel + 0.7.0 sdist），**退出码 0**
⇒ 卡片描述的缺陷属实，且确实会被发布出去；修后同一命令只发 2 个。

> 场景 D 是**刻意从严**带来的边界：非分发文件不拦构建，但 twine 会整体中止上传
> （fail-safe：宁可不发，也不发一半）。
### 7.4 回归钉

`tests/test_packaging_hygiene.py` **12 passed**（原 8 条 + 本批 4 条）：

| # | 类型 | 断言 |
|---|---|---|
| 9 | 注入法 | 假 builder 在构建中落进陈旧 wheel ⇒ **构建入口必须失败**（退出码非 0） |
| 10 | 注入法 | 把 workflow 的构建步骤改回 `python -m build` ⇒ 声明检查**必须报出来** |
| 11 | 正向前提 | 干净输出目录 ⇒ 构建成功，且输出目录**恰好** 2 个文件 |
| 12 | 正向前提 | 发布 workflow 的 `run:` 命令里**不得**有 `python -m build`，且**必须**调用 `scripts/dev/build_package.py` |

### 7.5 门禁

- `ruff check scripts/dev/build_package.py tests/test_packaging_hygiene.py` → **All checks passed**
- `scripts/arch/check_doc_code_refs.py` → **2314** 处 `file:line` 引用全部解析（288 份 md）
- `scripts/arch/check_doc_links.py` → **1039** 条相对链接可达
- `docs/INDEX.md` 份数按实测订正：**243 → 247**（此前写 243，实际当时已 246——
  顶层 md 少计 3 份；本批再新增 1 份）

### 7.6 未改 `src/` 下任何 `.py` ⇒ 体量数字不变，无需刷新架构图。

### 7.7 未验证项（诚实标注）

- **全量 pytest 没有最终结论**：按既定约束（用户两次叫停全量，本机负载过大），
  本批只跑定向范围。
- 下面 §7.8 的真实发布发生在 §7.3 之后 —— 那一节写的「CI 真机没跑过」与
  「Actions 零运行」已被 §7.8 的实测**取代**（改为按 §7.8 的记录读）。

### 7.8 发布实录（2026-12-17，`agentnodes 0.7.0` 首次发到 PyPI）

**发布前**：`gh api repos/sn0wfree/AgentNodes/actions/runs --jq .total_count` → **0**
（该仓库**从未有过任何 Actions 运行记录**）⇒ 本批修的发布缺陷此前是**潜伏**的；
触发即**首次真实发布**。同时核实：PyPI 上 `agentnodes` **404**（项目尚不存在）
⇒ 版本号 `0.7.0` 未被占用；本仓库 `main` 是发布分支的祖先（HEAD 领先 786 笔、
0 落后），`v0.5.0` 亦在祖先链上 ⇒ 打 tag 在 HEAD 上是「main + 786 笔」的延续发布。

**发布前体检**（公开包 ⇒ 先扫一遍）：wheel 636 条目、sdist 1455 条目；
无可疑文件名（无 `.env`/`.pem`/`.key`）、无 `__pycache__`/`.pyc`/egg-info；
源码里命中的 `api_key` 均为**字段名**（非密钥值），命中的 `/home/user/`、
`/home/ll/` 是**帮助文本里的通用示例路径**（非本机路径）。

**CI 真机首次运行**（run `49805492691`，tag `v0.7.0` → commit `1c27b764`，
ubuntu + Python 3.11.18）：

| 步骤 | 结果 |
|---|---|
| Install dependencies（`setuptools wheel twine`） | ✅ |
| Build package（`python scripts/dev/build_package.py`） | ✅ `[5/5] [OK] 输出目录里只有本次构建的产物` |
| Check packaging hygiene | ✅ `build/lib 无残留` / `dist/*.whl 无幽灵条目` |
| Publish to PyPI via token | ❌ **403 Forbidden**（`TWINE_PASSWORD` 为空 ⇒ 仓库 secret 当时不存在） |

⇒ 修复后的发布路径在**真机**上跑通；失败点只在凭证，且 **0 个文件被发布**
（PyPI 仍 404，项目未被创建）。补上 `PYPI_API_TOKEN` 后 `gh run rerun` 同一次运行：

    Uploading distributions to https://upload.pypi.org/legacy/
    Uploading agentnodes-0.7.0-py3-none-any.whl
    Uploading agentnodes-0.7.0.tar.gz

**发布结果核对**：

- PyPI simple index（`/simple/agentnodes/`）里 0.7.0 **恰好 2 个文件**：
  `agentnodes-0.7.0-py3-none-any.whl`（1,922,473 B）+ `agentnodes-0.7.0.tar.gz`；
- 装包验证：`pip download agentnodes==0.7.0` 取回 wheel，
  `pip install --no-deps` 后 `import agentnodes` → `__version__ = 0.7.0` ✅。

⇒ **「只上传本次构建的两个产物」已在真实 PyPI 上核对通过**：
既没有多传（无陈旧版本、无别的项目产物），也没有少传。
