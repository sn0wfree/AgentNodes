# C4 审计默认值与运行时实际生效值不一致（缺陷修复）

> **性质**：缺陷修复（设计 + 实测回填） · **日期**：2026-12-07
> **范围**：`foundation/llm/config_audit.py`（C4 检测/修复文案） · `foundation/llm/config.py`（新增运行时默认值单一真源） · 两个测试文件
> **对外可见**：onboard 向导「Config audit」面板（`interfaces/cli/onboard.py:889` → `format_report`）

---

## §1 现状实测

### 1.1 复现（隔离 HOME，llm.json 只含 provider/model/api_key）

```powershell
# tmp/c4_repro.py：临时 HOME + 只含 provider/model/api_key 的 llm.json
C:\Users\1\AppData\Local\Programs\Python\Python313\python.exe tmp\c4_repro.py
```

实测输出：

```
RUNTIME timeout_s = 60.0  max_retries = 3
AUDIT   llm.json missing field 'base_url' (will default to 'https://api.minimaxi.com/v1').
AUDIT   llm.json missing field 'timeout' (will default to 300).
AUDIT   llm.json missing field 'max_retries' (will default to 2).
```

**同一份文件、同一次运行**：运行时生效的是 `60.0` / `3`，报告却写 `300` / `2`。

### 1.2 两个数字的来源（行号实测）

| 数字 | 位置 | 语义 |
|---|---|---|
| `timeout_s: float = 60.0` | `foundation/llm/config.py:169` | **运行时真正生效**的默认值 |
| `max_retries: int = 3` | `foundation/llm/config.py:177` | **运行时真正生效**的默认值 |
| `"timeout": 300` / `"max_retries": 2` | `foundation/llm/config_audit.py:52-56`（`_REQUIRED_LLM_FIELDS`，注释写 "init wizard default"） | init 向导的建议值 |

### 1.3 为什么这是"错"的（不只是"另一个值"）

- `_REQUIRED_LLM_FIELDS` 一张表同时承担**两个语义**：① 报告给用户的"缺了会取什么"；② `_fix_c4` 落盘写什么。两者恰好都取向导建议值，于是**报告口径被 fix 口径绑架**。
- 运行时取值链路（实测）：llm.json 无 `timeout` 键 → 桥接层 `LLMConfig.load_bridge_dict`（`config.py:490`）不做 `coerce_float` → `_merge_flat` 不覆盖该字段 → 保留 dataclass 默认 `60.0`。
- 所以用户读到的 "will default to 300" 与真实行为**直接矛盾**：不改任何配置时超时是 60s，不是 300s。

### 1.4 该缺陷对用户可见

onboard 向导 TTY 模式：`onboard.py:889` 调 `detect_issues()` → `:898` 经 `format_report()` 打印到 "Config audit" 面板 → 用户当场据此决策。

---

## §2 方案：把两个语义彻底分开

| | 取值来源 | 用途 |
|---|---|---|
| **runtime default** | `LLMConfig` 的 dataclass 字段默认值（新增单一真源 `config.LLM_JSON_RUNTIME_DEFAULTS`） | **报告**给用户："缺了会真的取这个值" |
| **wizard value** | init 向导建议值 `300` / `2`（`config_audit._WIZARD_FIELD_VALUES`） | `_fix_c4` **落盘**写什么 |

报告文案两者不同时并列写出、明确区分：

```
llm.json missing field 'timeout' (runtime default 60.0; auto-fix would write 300).
llm.json missing field 'max_retries' (runtime default 3; auto-fix would write 2).
```

两者相同时（base_url 的 provider 场景）只报 runtime default，不重复第二个数。

### 2.1 被否掉的方案

| 被否方案 | 否的理由 |
|---|---|
| 把 `_REQUIRED_LLM_FIELDS` 的 300/2 直接改成 60.0/3 | 一张表改完，`_fix_c4` 也会跟着写 60.0/3 —— 向导行为被静默改变，且"提示的默认值"与"修复会写入的值"仍然混在同一处（两个语义仍无法区分） |
| 删掉 C4 对 timeout/max_retries 的检查 | 用户就此失去"缺字段"提示；且 fix 行为依赖该表，删除即触碰 R-020 |
| 改 `LLMConfig` 的默认值去迁就报告 | 真实超时/重试语义被改（约束明令禁止）；报告应迁就运行时，不是反过来 |
| 报告只留一个数（wizard 值） | 仍然误导：用户以为"不管它也会取 300/2" |

### 2.2 llm.json 键名 ↔ dataclass 字段名不是同名（记录在此，避免后人重踩）

llm.json 的 `timeout` 对应 dataclass 的 `timeout_s`（桥接层 `config.py:490` 的 `LLMConfig.coerce_float(out, "timeout_s", raw.get("timeout"))` 做改名）。因此"缺这个键会取到什么值"必须跟着这张映射走，不能假设同名 —— 这张映射落在 `config.py`（唯一知道该改名的地方），审计侧只引用结果。

---

## §3 改动清单

| 文件 | 改动 |
|---|---|
| `foundation/llm/config.py` | 新增 `_LLM_JSON_KEY_TO_CONFIG_FIELD`（llm.json 键 → dataclass 字段）与 `LLM_JSON_RUNTIME_DEFAULTS`（运行时默认值单一真源，由 dataclass 默认值派生） |
| `foundation/llm/config_audit.py` | `_REQUIRED_LLM_FIELDS`（dict）拆成「审计字段 + 向导建议值」`_WIZARD_FIELD_VALUES`；检测文案改用 runtime default 并区分 fix 写入值；`_fix_c4` 写入值不变（仍 300/2） |
| `tests/test_config_audit.py` | 报告口径 / 文案区分 / fix 仍写 300/2 / 报告值 == 运行时实际值 四组断言 |
| `tests/test_llm_config.py` | 运行时默认值单一真源与 dataclass 默认值一致；llm.json 缺键 → 落到 60.0/3 |

---

## §4 明确不做

- 不改 `LLMConfig` 的默认值（`timeout_s=60.0`、`max_retries=3`）—— 真实行为不动。
- 不改 init 向导写入 llm.json 的键名与值（仍 `timeout`/`max_retries`，仍 300/2）。
- 不改 llm.json 读取路径链与 R-006「第一个存在者赢」顺序。
- 不改 C1/C2/C3/C5/C6 的任何行为。
- 不改外部生态 env 约定。
- base_url 保持按 provider 取值的既有语义（provider 未知时仍不报），不扩到"无 provider 也报"。
- 本批**无删除动作**（R-020：删除排在末位，本次不涉及）。

---

## §5 回滚

本批共 2 处代码改动 + 2 处测试改动，**互不依赖**，可单独回退：

| 步骤 | 回滚方式 |
|---|---|
| `config.py` 新增常量 | 删除 `_LLM_JSON_KEY_TO_CONFIG_FIELD` / `_LLM_CONFIG_FIELD_DEFAULTS` / `LLM_JSON_RUNTIME_DEFAULTS` 三个常量块 |
| `config_audit.py` 改文案与取值 | 复原 `_WIZARD_FIELD_VALUES` 与 C4 检测、`_fix_c4` 两处；fix 写入值本就未变，回退不影响向导产物 |
| 两个测试文件 | 复原对应新增用例 |

> 依赖顺序：`config_audit.py` 依赖 `config.py` 的新常量，故 `config.py` 须**最后**回退（先退 `config_audit.py`，再退 `config.py`）。

---

## §6 验证与实测回填

| 项 | 命令 | 结果 |
|---|---|---|
| 目标测试 | `pytest tests/test_config_audit.py tests/test_llm_config.py -q -p no:hypothesispytest -p no:hypothesis` | 见 §6.1 |
| lint | `ruff check src/agentnodes/foundation/llm/config.py src/agentnodes/foundation/llm/config_audit.py tests/test_config_audit.py tests/test_llm_config.py` | 见 §6.1 |
| 全量 pytest | `pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup` | 见 §6.1 |

### §6.1 实测数字回填

| 项 | 实测结果 |
|---|---|
| 目标测试 | `pytest tests/test_config_audit.py tests/test_llm_config.py -q -p no:hypothesispytest -p no:hypothesis` → **74 passed**（改前 64 → 新增 10 条：报告口径 3 + 文案区分 1 + 报告值==运行时 1 + fix 仍写向导值 1 + base_url 单值 1 + 运行时默认值 4）|
| lint | `ruff check`（4 个改动文件）→ **All checks passed!** |
| 全量 pytest | `pytest tests -q -p no:hypothesispytest -p no:hypothesis -n 12 --dist loadgroup` → **9635 passed / 185 skipped / 15 xfailed / 0 failed**（120.28s）|
| batch_gate | `scripts\batch_gate.cmd` → **ALL GREEN**（15 步全绿 + coverage 锚点无回归）|
| 架构图 / 框架数字门禁 | `sync_architecture_diagram.py` 与 `check_framework_numbers.py` → 全 **[OK]**（L4 66 文件 / 12,564 行，与图/文档一致）|

修复前后同一份 llm.json 的实测输出对比（隔离 HOME 复现脚本）：

```
【修复前】
RUNTIME timeout_s = 60.0  max_retries = 3
AUDIT   llm.json missing field 'base_url' (will default to 'https://api.minimaxi.com/v1').
AUDIT   llm.json missing field 'timeout' (will default to 300).        ← 与运行时矛盾
AUDIT   llm.json missing field 'max_retries' (will default to 2).      ← 与运行时矛盾

【修复后】
RUNTIME timeout_s = 60.0  max_retries = 3
AUDIT   llm.json missing field 'base_url' (runtime default 'https://api.minimaxi.com/v1').
AUDIT   llm.json missing field 'timeout' (runtime default 60.0; auto-fix would write 300).
AUDIT   llm.json missing field 'max_retries' (runtime default 3; auto-fix would write 2).
```

> 报告的 runtime default 与 RUNTIME 行**逐字一致**；300/2 仍在文案里，但已明确标注为「auto-fix would write」（修复会写入的值），不再冒充默认值。

### §6.2 未回填/未纳入本批的事项

- `docs/INDEX.md` §2 的 design 份数自述（195）与 `docs/design/` 实测（211 份）本就不符 —— 属**既有**文档治理欠账（见 `docs/design/docs-consolidation-plan-20261204.md` 的 G6–G9 批次），本批只登记新文档、不改那份自述数字。
- ~~`LLMConfig.coerce_int(out, "timeout_s", ...)`（原基线 `config.py:423`）把 llm.json 的 `timeout` 截断为整数：实测 `timeout: 0.5` → `timeout_s = 0`。~~ **已修（2026-12-13，缺陷收尾项 4）**：桥接层改走 `LLMConfig.coerce_float(out, "timeout_s", ...)`（`config.py:490`），小数按原值保留；非法/边界值（非数字、bool、≤0、NaN/inf）记 warning 后保留默认值，不再静默截断。见 `tests/test_llm_timeout_coercion.py`。
