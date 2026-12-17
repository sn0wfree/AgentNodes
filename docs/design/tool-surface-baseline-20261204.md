# 工具面基线快照（2026-12-04 实测）

> **性质**：基线快照（**数字**，不是方案）。方案见
> [阶段 3 执行计划](./agent-stage3-tool-surface-plan-20261204.md) §4 批 0。
> **复现命令**：`python scripts/dev/tool_surface_budget.py --shapes`
> **机器可读**：`--json` · **快照对比**：`--save base.json` → `--compare base.json`

---

## 1. 基线（默认注册面）

```
工具数      : 21
schema 字符 : 7,349
schema 估算 : 2,449 tokens（每次请求都带）
工具卡形态  : 613 tokens（+ 检索工具 = 691）
```

口径：`ToolRegistry.get_definitions()` 的 JSON（provider 收到的形态），token 用仓库自己的
`estimate_tokens_text`（按字符数 ÷ `CHARS_PER_TOKEN`）。

> **口径注记（2026-12-04 复核）**：上面的**绝对数字**（21 个工具 / 7,349 字符 /
> 2,449 tokens）是**本机**实测——本机装了 `pymupdf`，所以 `read_document` 在注册面内。
> 该依赖**未在 `pyproject.toml` 声明**，且代码用的是已废弃的 `fitz` 别名 ⇒
> **干净环境（CI 按 `.[dev,api]` 装）注册面是 20 个工具**（本地以拦截
> `fitz`/`pymupdf` 导入的方式实测，差集恰为 `read_document`，该工具占 90 tokens）。
> ⇒ **降幅比例仍然成立**（前后对照必在同一环境内），但**绝对基线随环境漂移**，
> 引用「2,449 tokens」时必须带上「本机 / 装了 pymupdf」这个前提。
> 修法（声明依赖 + 改用 `import pymupdf`）待办，见本批的建议卡。

### 最贵的 12 个工具（单工具 schema tokens）

| tokens | 工具 | 字符 |
|---:|---|---:|
| 276 | `task` | 829 |
| 160 | `options_pricing` | 482 |
| 138 | `edit` | 416 |
| 134 | `todowrite` | 404 |
| 126 | `run_bg_command` | 378 |
| 114 | `grep` | 343 |
| 105 | `git_diff` | 315 |
| 100 | `write` | 300 |
| 99 | `websearch` | 297 |
| 95 | `read` | 287 |
| 90 | `read_document` | 270 |
| 87 | `restore_file` | 262 |

### 工具名清单（21）

```
edit, git_diff, grep, list, list_history, list_skills, options_pricing, read,
read_document, restore_file, run_bg_command, shell, show_chart, show_report,
skill, task, todowrite, tool_help, webfetch, websearch, write
```

---

## 2. 三种装载形态的 token 对照（实测）

| 形态 | 工具数 | tokens | 相对基线 |
|---|---:|---:|---:|
| 全量（基线） | 21 | 2,449 | 100.0% |
| reason（检索/读） | 10 | 979 | 40.0% |
| act（执行/写） | 11 | 1,470 | 60.0% |
| 工具卡 + 检索 | 22 | 691 | 28.2% |

> **阶段分组是本仓假设，不是行业实践**——它只是给「按阶段装载」算一个量级参照。
> 真做之前要重新论证分组（计划 §7 诚实边界）。

---

## 3. 裁剪面现状（tier-1）

| 输入 | 工具数 | tokens |
|---|---:|---:|
| `get_definitions_for("")` | 21 | 2,449 |
| `get_definitions_for("unknown-signature")` | 21 | 2,449 |

⇒ **未配 harness 时裁剪不发生**。这是既有语义（tier-1「只做减法、装配期问一次」，
未启用 RSI 时返回全部工具），**不是 bug**。

---

## 4. 已知的三处「按需」雏形

| 工具 | 作用 | 缺什么 |
|---|---|---|
| `tool_help` | 返回指定工具的 docstring 原文（用途/参数/示例/边界） | **发现侧**：现在 21 个工具的完整 schema 每次全量进上下文 |
| `list_skills` + `skill` | 列技能名 + 一句描述 → 按需加载全文 | 同型模式已在技能面验证 |
| `show_chart` / `show_report` | 结果**不进上下文**（产物外置） | — |

---

## 5. 诚实边界

- 数字是**单次实测**：默认注册面 21 个工具、默认工作区。装了业务插件
  （`apps/agent_plugins`、combo 工具）后工具数更多、tokens 更高 ⇒ **按实际部署要再量一遍**
  （`--workspace` / 自定义 registry）。
- token 是**近似值**（字符数 ÷ 常数），不是 provider 的真实 tokenizer 计数。
  前后对照自洽，绝对值**不要当计费依据**。
- 「成功率不下降」需要真 LLM 跑 `src/agentnodes/evals/run_evals_llm.py`（本快照**不含**该数字）。
