# 技能包标准一致性（G14）— 2026-12-14

> 范围：阶段 6 批①。对应能力差距 G14「Skills 格式未对齐开放标准」。
> 上游设计：阶段 6 设计方案 §3.3 / §5.2 / §7.2（在事项产物目录，不入库）。
> 本文是**声明遵循**的落点：外部标准 = [agentskills.io/specification](https://agentskills.io/specification)。

## 1. 一句话

内置技能从「26 个扁平 `.md`」迁到「26 个 `<name>/SKILL.md` 技能包」，
frontmatter 按开放标准校验；旧扁平形态**继续可读**（加载兼容），但每次装载记一条
deprecation 告警。

## 2. 目标形态

```
src/agentnodes/templates/.skills/
  factor-research/
    SKILL.md                 # frontmatter: name: factor-research / description: ...
    references/              # 可选：agent 按需读，**不进** list_skills
  tushare/
    SKILL.md
  ...（26 个目录）
```

## 3. frontmatter 字段

| 字段 | 必需 | 规则 | 落点 |
|---|---|---|---|
| `name` | ✅ | 1–64；`^[a-z0-9]+(-[a-z0-9]+)*$`；**必须等于父目录名** | `Skill.name` |
| `description` | ✅ | 1–1024，非空 | `Skill.description` |
| `license` | ❌ | 任意字符串 | `Skill.metadata["license"]` |
| `compatibility` | ❌ | ≤500 | `Skill.metadata["compatibility"]` |
| `metadata` | ❌ | 字符串键值映射（一级缩进） | `Skill.metadata` 合并视图 |
| `allowed-tools` | ❌ | 空格分隔（标准标注实验性） | `Skill.metadata["allowed-tools"]`，**只解析不执行** |
| `category` / `tags` | — | 本仓扩展字段，保留 | `Skill.category` / `Skill.tags` |

`allowed-tools` **不接线**：AgentNodes 没有「按技能授权工具」的语义，把它接成权限
就是新能力，属于本批之外。`category` / `tags` 与本仓既有用法逐字兼容——标准允许
`metadata:` 载任意键值，两套写法并存，读路径都认。

## 4. 加载规则（双形态共存）

| 形态 | 处理 | 校验强度 |
|---|---|---|
| `<dir>/SKILL.md` | 目标形态：读 frontmatter + 正文 | **name 类违规一律拒载**（name 缺失 / 字符集 / 与目录不一致）；`description` 与可选字段违规默认只告警，严格模式拒载 |
| `<dir>/*.md`（非 SKILL.md，如 `references/x.md`、`README.md`）| **不当作技能**（旧 `rglob` 会吞，属修 E4）| — |
| 顶层 `*.md`（迁移前形态）| 兼容形态：照旧加载，`name` 缺失回落文件名 | 只告警（每路径一条 deprecation）|

`description` 缺失时**默认放行 + 告警**而不是拒载：既有用户技能里存在这种写法，
升级当天集体消失比告警更坏。要「严格拒载」就开开关（见 §6）。

## 5. 校验入口（单一事实源）

| 入口 | 用途 |
|---|---|
| `kernel/skills/loader.py::check_frontmatter` | 字段规则本体 |
| `kernel/skills/loader.py::check_skill_package` | 单包校验（缺文件 / 缺 frontmatter + 字段）|
| `scripts/arch/check_skills_format.py` | 遍历内置资产目录、打印 `path` + 违规原因，发现问题 exit 1 |
| `tests/test_skills_format.py` | 把同一套规则钉进 pytest（**不新增 batch_gate 步数**）|

checker 只做遍历与打印，规则全部来自 loader——避免「检查器认为合规、加载器认为不合规」
那种最难查的双标准。

为什么不进 `batch_gate`：阶段 6 不新增门禁步数（主目录并行线正在把 19 步扩到 20 步，
本批不抢那个位置）。pytest 侧的报告粒度更细（`path` + 逐条原因），拦截效果等价。
将来升级成门禁步是单独一次动作。

## 6. 配置

| 变量 | 默认 | 消费者 | 语义 |
|---|---|---|---|
| `AGENTNODES_SKILLS_STRICT_FORMAT` | `false` | `loader.py::strict_format_enabled` | 开 = frontmatter 不合规的技能**不进 registry**；关 = 只告警并放行 |

开关只影响 frontmatter 字段，**不影响布局**：扁平文件永远可读（兼容是硬要求），
永远告警。

## 7. 与标准的三处刻意差异

| # | 差异 | 理由 |
|---|---|---|
| 1 | 扁平 `<name>.md` 仍被接受 | 加载兼容：迁移不得打断既有加载路径；用 deprecation 告警推动迁移 |
| 2 | `allowed-tools` 只解析不执行 | 本仓没有按技能授权工具的语义；解析出来备用，不改变工具面（内置工具仍 21 个）|
| 3 | `name` 缺失在扁平形态回落文件名 | 迁移前行为；只在包形态强校验 |

## 8. 打包

`MANIFEST.in` 的 `recursive-include src/agentnodes/templates/.skills *.md` 与
`pyproject.toml` 的 `package-data`（`templates/**/*`）都已覆盖子目录，迁移不需要改
打包配置。`tests/test_skills_format.py::test_importlib_resources_finds_all_packages`
断言装包后仍能发现 26 个 `SKILL.md`。

## 9. 证据边界（诚实标注）

- **未做**：用 Claude Code / Gemini CLI 真机加载本仓库的 skills 包。规范层依据只有
  agentskills.io/specification，端到端识别需用户环境；Gemini CLI 的 skills 加载行为
  **未核实**，本文不为它背书。
- 无 frontmatter 的目录包（只有正文）会被拒载：`name`/`description` 是必填字段，
  且回落 `path.stem` 会得到 `"SKILL"` 让所有包互相覆盖。
- 扁平文件的 deprecation 告警按 realpath 去重，进程内每文件一条。
