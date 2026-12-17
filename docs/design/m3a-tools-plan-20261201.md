# M3 裁决落档 + M3-A 编码工具补全实施方案（2026-12-01）

> **性质**：裁决记录 + 实施方案（doc first，待批准）。
> **裁决**（用户 2026-12-01）：D6=a 内置 edit 工具 / D7=a 仅工具侧回退 /
> D8=a 图片完整链 / D9 按建议 M3-A→B→C→D。取证依据：
> [m3-baseline-findings-20261201.md](./m3-baseline-findings-20261201.md)。

## 0. 裁决落档

| # | 裁决 | 影响 |
|---|---|---|
| D6=a | 内置 edit 工具（old/new 精确替换+唯一匹配） | M3-A 核心新增；权限 preset 的 edit 条目从死规则变实工具 |
| D7=a | 回退仅工具侧（write/edit 备份+restore；shell/DB/网络不追踪不伪称） | M3-C 范围锁定；A6 验收「不伪称可撤销」兑现口径 |
| D8=a | 图片完整链（校验→part→持久化→vision 数组+gating→breakdown） | M3-D 全量；回放丢图随 parts 写入自愈 |
| D9 | M3-A→B→C→D | A5 工具是 B/C 地基；D 独立可并行 |

## 1. M3-A 范围（A5 核心，全 S/M 级子项）

### 1.1 read 增强（file_tools.py）

- 输出**带行号**（`%4d\t内容` cat -n 风格）——LLM 可引用行号配合 edit；
- **大小上限** `MAX_READ_CHARS = 256_000`：超限报错（actionable：提示用
  offset/limit 分片），不再整文件 read_text 后切片（先读才知大小→改为
  先 stat 再分段读，超限即拒）。

### 1.2 list 增强（file_tools.py）

- 新参数 `recursive: bool = False`：True 时 `rglob`（`**` 生效）；
- **结果上限** `max_entries = 200`：超限截断并明示 `truncated: true`；
- .gitignore 解析**首版不做**（注记在 docstring；噪声问题由上限兜底）。

### 1.3 write 增强（file_tools.py）

- **原子写**：复用 `foundation/utils/io_utils.atomic_write_text`
  （temp + os.replace，foundation 既有实现，Windows 原子语义）；
- **写前备份**：目标已存在时，先把原文存
  `<workspace>/.agentnodes/edit-backups/<UTCts>__<relpath 用 %2F 转义>`；
  备份为工具内部系统行为，**不走 PathWhitelist**（.agentnodes/** 是工具
  hard-deny 区——内部写需显式绕过，代码注释说明理由）；
- AST 守卫（.py 拒 exec/eval）保持不动。

### 1.4 新 edit 工具（file_tools.py 新类 `EditFileTool`）

- 参数：`path` / `old_string` / `new_string` / `replace_all=False`；
- 语义：读当前内容（resolve_read）→ `old_string` 出现 **0 次**报错
  （actionable：提示先 read）、**>1 次且未 replace_all** 报错（提示扩上下文
  或 replace_all）→ 替换 → **备份原文**（同 1.3）→ 原子写回；
- 返回：替换次数 + 新文件行数（供 LLM 确认）；
- 权限：注册名 `"edit"`——MODE_PRESETS 既有 edit 条目（L1+=ALLOW）自动
  生效，死规则转实工具；PathWhitelist resolve_write 同 write；
- AST 守卫同 write（.py）。

### 1.5 新 grep 工具（新文件 `builtin_tools/grep_tools.py`）

- 参数：`pattern`（Python re）、`path`（相对工作区，缺省根）、
  `glob`（文件名过滤如 `*.py`，可选）、`max_results=50`（1..200）、
  `case_sensitive=False`；
- 实现：纯 Python `os.walk`（跳过 `.git`/`.agentnodes`/`node_modules`/
  `__pycache__`/`*.pyc`），行级 regex；二进制检测（首 4KB 含 `\0` 跳过）；
  结果 `file:line: 截断行文本`，达 max_results 即停并明示；
- 编码：UTF-8 errors=replace；**只读工具**（effects 无 fs/net）；
- 权限：只读集——`loop_events._PLAN_READONLY_TOOLS` 增 `grep`；
  evaluator R0 自动放行集合核对（`_is_auto_allowed`）确保 grep/read/list
  在内；
- 注册进 `build_default_registry`。

### 1.6 注册与工具集（builtin_tools/__init__.py + toolsets.py）

- `edit`/`grep` 进恒注册；`coder`/`general` toolsets 增补（grep 进
  coder/general，edit 进 coder——与业界 coding agent 工具集对齐）；
- 注册数从 18 → 20，loop_events.py:223 注释与 plan 只读集同步。

## 2. 测试计划

| 类别 | 用例 |
|---|---|
| read | 行号格式；超限报错（actionable）；offset/limit 分片正确 |
| list | recursive 生效；max_entries 截断+truncated 标记 |
| write | 原子写（内容/权限）；备份文件生成且内容=原文；首写（无原文件）无备份 |
| edit | 唯一匹配替换成功；0 匹配报错；多匹配无 replace_all 报错；replace_all 全替换；备份生成；AST 守卫仍拦 .py 危险内容 |
| grep | 命中行+行号；glob 过滤；上限截断；跳过 .git/二进制；case_sensitive |
| 权限 | edit 走 preset edit 条目（L1=ALLOW、L0=DENY）；grep 只读 R0 放行；PathWhitelist 越界拒绝 |
| 回归 | 18+2 工具注册契约测试、plan 只读集测试零破坏（grep 加入后数量断言同步） |

## 3. 不做（本批边界）

- .gitignore 解析（注记）；ripgrep 外部依赖（纯 Python 实现）；
- 备份的 restore（M3-C）；file_edit 事件 emit（M3-B）；
- @mention、图片（M3-D）。

## 4. 验证与提交

红测先行 → 定向测试 → 串行全量 → batch_gate → 架构数字同步 →
路径限定中文 commit（不 push）。单 commit 可 revert。
