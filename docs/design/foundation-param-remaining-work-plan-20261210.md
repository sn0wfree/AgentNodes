# 三层参数体系 · 剩余施工项实施规划（2026-12-10）

> **性质**：施工规划（只做规划，不含产品代码改动）。
> **核实日期**：2026-12-10，基线 commit `5af4f85f`（分支 `refactor/session-lifecycle-kernel`）。
> **核实方式**：逐项读代码 + 跑门禁 + 跑目标测试；**全程只读**，未改动任何产品代码、未提交、未推送。
>
> **状态回填（2026-12-11）**：本文正文是 **2026-12-10 的施工前快照**（§1 / §2 的「实测」= 规划当时的口径，§7 的口径表同）。此后 S0–S4 已落地，当前进度以下表为准；§2.4 / §2.5 的「实施结果」行与 §7 的口径更正为**施工时实测**。
>
> | 施工项 | 状态 | 提交 |
> |---|---|---|
> | **S0** M3 落地收口 | ✅ 已完成，已入库 | `6b384931`（M3 行为轴旧键退役）+ `76440fd8`（评测交叉覆盖，§6 Q7）+ `c08b9b2d`（文档订正） |
> | **S1** 体量门禁 `--strict` | ✅ 已完成，已入库 | `fb0c9ebd` |
> | **S2** 簇内计数 `--write` | ✅ 已完成，已入库 | `62df940f` |
> | **S3** class 化批次 5（`settings` → `EnvConfig`） | ✅ 已完成，**已并入主分支** | `e6221f5d`（批次 5 自身），合并提交 `3b42c4c7` |
> | **S4** class 化批次 4（`paths` → `PathsConfig`） | ✅ 已完成，**已并入主分支**（纯快进，无合并提交）；**未推送** | `b5ac3a6c`（分支 `feature/s4-paths-config`，隔离工作树 `.worktrees/s3-env-config`，父提交 `3b42c4c7`；主分支 `refactor/session-lifecycle-kernel` 已快进到 `b5ac3a6c`） |
> | **S5** workspace 枚举 | ✅ 已完成（2026-12-12） | 已提交到分支 `feature/s5-workspace-enum`（隔离工作树 `.worktrees/s5-workspace-enum`，父提交 `8f967a50`）；**未并入主分支、未推送** |
> | **S6** `ConfigHub` facade | ✅ 已完成（2026-12-13），**未并入主分支、未推送** | 已提交到分支 `feat/auto-20261213-s6-config-hub`（隔离工作树 `.worktrees/feat-auto-20261213-s6-config-hub`，父提交 `e5154089`） |
>
> **上游规格**：
> - `docs/design/foundation-param-layers-20261207.md`（三层体系）
> - `docs/design/compact-config-truth-source-20261208.md`（3b 真值源 · M1–M3）
> - `docs/design/config-domain-classification-20261208.md`（配置域 class 化 · 批次 1–5 + facade）
> - `docs/design/foundation-param-discussion-log-20261208.md`（裁决台账）

---

## 0. 结论先行

> **2026-12-11 更新**：以下 1–6 条是 **2026-12-10 施工前的判断**，S0–S4 已据此落地（见本文头部回填表）。第 3 条「剩余施工量集中在批次 4/5」现只剩 facade 与 workspace 枚举。

1. **台账低估了进度，也低估了剩余量的分布。** H1、class 化批次 1–3、M1、M2 **确已入库**（代码可验）；但 **M3 不是「未施工」——M3 的完整实现已在主工作区未提交**（6 个文件，+160/−25 行）。台账与文档把 M3 记作「待施工」，实际是「已写完、待验收、待提交、待回填文档」。

2. **当前树的门禁是红的，且红的唯一原因是 M3 那 6 个未提交文件改了 `src/` 行数。** `check_framework_numbers.py` 实测：文档写 480 文件 / 107,623 行，实测 480 / 107,665（L1 +24 行、L4 +18 行），另有跨层边 L1→L4 写 86、实测 87 ⇒ 脚本返回 1。**M3 收尾必须先回填体量数字，否则 `batch_gate` 第 9 步必红。**

3. **剩余真正的施工量集中在 class 化批次 4/5 与 facade，且比规格自估的重。** 实测 fan-in：`paths` **20 个 src 文件 / 40 处调用**（规格写 15）；`settings` **50 个 src 文件 / 92 处调用**（规格写 48），另有 **5 个测试文件 / 50 处**直接引用 `settings.ENV_TABLE` 等。facade **完全未开工**。

4. **施工顺序必须改成「M3 收尾 → 体量门禁开关 → 批次 5 → 批次 4 → facade」**，不能照规格的 4 → 5。原因：`paths.py` 惰性依赖 `settings` 的读入口（`foundation/config/paths.py:113`、`:142`），先做 4 会让 `paths.py` 在两批里各改一次；且批次 5 必然要改 `llm/config.py`（M3 的文件）与 `compact_config.py`。

5. **有 7 个问题需要你拍板**（§6），其中 3 个是「不改会出事」的级别：**facade 不得缓存 LLM 配置值**（否则 admin 写完 llm.json 不生效）、**EnvConfig 需要共享实例入口**（否则 50 处调用各自 new ⇒ 告警去重失效）、**facade 的 import 路径与本仓「不做 re-export」规则冲突**。

6. **存卡分类**：7 张卡里 **2 张属于本次范围**（`0678ad01` workspace 枚举、`6720fb25` 体量门禁 --strict）、**2 张属于「施工配套」**（`c6460a22` 簇内计数写回工具、`0b357388` 三层页面体量数字无门禁）、**3 张不属于**（`d79deb12` 重复常量、`3d2700be`、`01244613` 两条已可 dismiss）。

---

## 1. 逐项核实：真实落地状态

口径：**已入库** = 代码在 `HEAD` 且有测试锚；**工作区在途** = 代码在工作区未提交；**未开工** = 无对应实现。

| 项 | 台账/规格记载 | 实测结论 | 证据 |
|---|---|---|---|
| **H1**（装配点显式化） | ✅ 已施工（裁决 15，口径 A） | ✅ **已入库，核实通过** | `harness_resolver.py:273` 有 `assemble()`；`loop/core.py:623` `_effective_compact_config` 消费其结果；`harness_resolver.py:98` `_apply_compaction_overrides` 不再自行解析 |
| **class 化批次 1**（config_hub） | ✅ 已完成 | ✅ **已入库** | `config_hub.py:77` `PlatformConfig`；`:109` `load`；`:159` `fingerprint`；旧模块级函数全仓 0 命中 |
| **class 化批次 2**（compact_config） | ✅ 已完成 | ✅ **已入库** | `compact_config.py:183` `effective_keep_all` 等 5 个方法已进类；模块级只剩 `_coerce_int` 1 个私有辅助 |
| **class 化批次 3**（llm/config） | ✅ 已完成（提交 `7a86e025`） | ✅ **已入库，规格写「15 个函数」是错的，实际 17 个** | AST 实测：`llm/config.py` 顶层函数 **0 个**，`LLMConfig` 类成员 **22 个**（含 2 个实例方法 `resolve_max_tokens` / `apply_api_key`） |
| **M1**（未知键 + 废弃键告警、show 标来源） | ✅ 已施工（`6f75165b`） | ✅ **已入库** | `llm/config.py:562` `build_compact_config` 内未知键 / 废弃键两路 warning；`compact_show.py:239` `_print_sources` |
| **M2**（gene migrate-compaction） | ✅ 已施工（`3252d2f2`） | ✅ **已入库** | `interfaces/cli/commands/gene.py:91` `cmd_gene_migrate_compaction`；审计写 `compaction-migration.jsonl`；命令面快照含 `gene` |
| **M3**（行为轴旧键退役） | ✅ 已施工（2026-12-10，提交 `6b384931`） | ✅ **已入库，核实通过** | `llm/config.py` 的 `retired_keys` 分支拦行为轴 4 项并指名告警；`compact_show.py` 行为轴改标 `gene domain`；`gene.py` 提供迁移命令。评测交叉覆盖缺陷同批修复（`76440fd8`） |
| **class 化批次 4**（paths） | ✅ 已完成（2026-12-11，提交 `b5ac3a6c`） | ✅ **已完成；已并入主分支（纯快进，无合并提交），未推送**；入口 `PathsConfig.current()` | `paths.py` 顶层 AST FunctionDef **0 个**（10 个能力全为 `PathsConfig` 实例方法，旧模块级函数删净、无转发壳）；`PROFILES` 等常量留模块级；profile 不绑实例（每次调用重读 env） |
| **class 化批次 5**（settings） | ✅ 已完成（2026-12-10，提交 `e6221f5d`，已并入主分支 `3b42c4c7`） | ✅ **已完成，已入库**；实测 fan-in **50 文件 / 92 调用** | `settings.py` 顶层 AST FunctionDef **0 个**（28 个函数全为 `EnvConfig` 实例方法）；共享实例 `EnvConfig.current()`；`check_env_access.py` 已改读 `EnvConfig.ENV_TABLE` / `EnvConfig.EXTERNAL_ENV_VARS` |
| **ConfigHub facade** | ✅ 已施工（2026-12-13，S6） | ✅ **已入库**（facade 组合式，**llm/compact 不缓存**） | 新建 `foundation/config/hub.py` + 类 `ConfigHub`；**不做 re-export**，import 走 `from agentnodes.foundation.config.hub import ConfigHub`；`foundation/config/__init__.py:31` 明写「本包不做 re-export」；`foundation/config/config_hub.py` 装的是 `PlatformConfig`（**同名不同义**：facade 组合它，不替代它） |

### 1.1 M3 工作区实现的完成度（对照 `compact-config-truth-source-20261208.md` §4.10 四条验收）

| 验收点 | 状态 | 证据 |
|---|---|---|
| ① llm.json 写行为轴键 ⇒ 装载层告警指名该键 + 生效 `CompactConfig` 不含该键 | ✅ | `llm/config.py:507` 起的 `retired_keys` 分支；测试 `test_retired_key_warns_and_is_ignored` |
| ② llm.json 写资源轴键 ⇒ 生效值**变** | ✅ | 同一测试内 `threshold_tokens == 8000` |
| ③ `compact show` 对行为轴 4 项不再标 `<file> (explicit)` | ✅ | `compact_show.py:239` `_print_sources`：行为轴改标 `gene domain`，文件里写过则追加 `ignored in file` |
| ④ `gene migrate-compaction` 仍能从 llm.json 读到行为轴键并迁移 | ✅ | `gene.py:54` `_read_compact_section` 走原始 JSON 读取（不经装载层）；命令入口 `gene.py:91` `cmd_gene_migrate_compaction`；测试 `test_migrates_keys_the_loader_now_ignores` |

⇒ **M3 的代码工作可以判定为「已完成、待收尾」**，剩余是 4 件收尾事（见 §2.1）。

---

## 2. 剩余项逐项规划

每项给出：**改动范围（实测）** · **前置依赖** · **风险与不可回退点** · **门禁与验收** · **可回滚性**。

### 2.1 【收尾项】M3 落地收口 —— 唯一在途项（✅ 已完成，2026-12-10，提交 `6b384931`）

| 维度 | 内容 |
|---|---|
| **改动范围** | 代码**已写完**（`src/agentnodes/foundation/llm/config.py`、`src/agentnodes/interfaces/cli/commands/compact_show.py`、`src/agentnodes/interfaces/cli/commands/gene.py` + 3 个测试文件，净 +160/−25 行）。**还需做**：① 跑全量 pytest；② 回填体量数字（`sync_architecture_diagram.py --write` → `check_framework_numbers.py --write` → `check_cluster_counts.py` 复核）；③ 回填文档状态（§3.1 列出的 11 处）；④ 提交。 |
| **前置依赖** | 无（代码已具备）。**顺序约束是：M3 必须早于批次 4/5**——批次 4/5 都要改 `llm/config.py`（`_paths`/`_settings` 两处导入行与两个调用点）。 |
| **风险** | ① **行为轴真值源只剩基因域**：未迁移的 workspace（基因域无版本链）行为轴回落 dataclass 默认（`tail_turns=2`），这是**一次性可见变化**，必须写进告警与用户可见文案（已在告警里）。② **`compact show` 的值列显示的是基线值而非基因域生效值**——装配期解析依赖 `task_signature` + workspace，CLI 拿不到；当前做法是打一行 dim 说明（「上表显示的是基线值」）。这是**已知取舍**，不是 bug，但属「看起来像假保证」的形态，需在文档里点名。③ **与 `compact-config-truth-source` §6.0 的评测交叉覆盖缺陷叠加**：该缺陷（未修）会让评测里行为轴取到错误 workspace 的基因域值；M3 之后行为轴**只剩**基因域一个来源 ⇒ 该缺陷从「评测内部偏差」升级为「行为轴唯一来源出错」。建议同批或紧邻修复。 |
| **不可回退点** | 提交本身。**代码级回滚极容易**（删掉 `retired_keys` 分支即恢复「行为轴可由 llm.json 直供」的兼容期，不涉及数据迁移、不改用户文件）。真正的不可回退点在**用户侧行为**：迁移过的 workspace 其行为轴值已落进基因域版本链，回滚代码不会把 llm.json 里的旧值「复活」。 |
| **门禁与验收** | 全量 pytest（Python 3.13，`-n 12 --dist loadgroup`，必带 `-p no:hypothesispytest -p no:hypothesis`）0 failed；`scripts\batch_gate.cmd` ALL GREEN（19 步 + cov 锚点）；`ruff check src scripts/arch`；体量数字四步同步。 |
| **可回滚性** | 高（代码级）。见上。 |
| **实施结果（2026-12-10）** | ✅ 已完成：M3 实现入库（`6b384931`），评测交叉覆盖缺陷同批修复（`76440fd8`，§6 Q7），文档订正 `c08b9b2d`；体量数字已按「提交树口径」回填（D11）。 |

### 2.2 【范围外但同期】体量门禁 `--strict` 开关（存卡 `6720fb25`）（✅ 已完成，提交 `fb0c9ebd`）

| 维度 | 内容 |
|---|---|
| **改动范围** | `scripts/arch/check_framework_numbers.py` 单文件：现状默认**硬失败**（有偏差即返回 1），缺 `--strict` 开关。需加：默认 warn（打印偏差、返回 0）+ `--strict` 硬失败，`batch_gate.cmd` 第 9 步显式传 `--strict`。 |
| **前置依赖** | 无。建议**排在批次 4/5 之前**——那两批会大量改 `src/`，行数必然漂移，没有 warn 模式时并行窗口会被体量数字卡死。 |
| **风险** | 默认语义从「硬失败」放宽成「warn」，**任何依赖该脚本 exit code 的外部调用会变松**。需确认 CI（`.github/workflows`）里该脚本是否被单独调用、是否已有 `--strict` 口径。 |
| **不可回退点** | 无（脚本改动，可逆）。 |
| **门禁与验收** | 注入验证（R-019）：故意改一处文档数字 ⇒ 默认模式**不失败但打印偏差**，`--strict` 模式**失败并指出位置**；恢复后两者分别为 0 成功。 |
| **可回滚性** | 高。 |

### 2.3 【施工配套】簇内计数写回工具（存卡 `c6460a22`）（✅ 已完成，提交 `62df940f`）

| 维度 | 内容 |
|---|---|
| **改动范围** | `scripts/arch/check_cluster_counts.py`：现状只检查不修（`main()` 只有 `--diagram` 一个参数），需加 `--write`。批次 4/5 改 `src/` 会让 L3 条带 / L4 分桶计数漂移，届时只能手改架构图 HTML。 |
| **前置依赖** | 无。**建议排在批次 4/5 之前**（否则施工中途会卡在「数字对了但要手改 HTML」）。 |
| **风险** | 自动写回架构图 HTML ⇒ 写错会污染图；必须「回写后自动复核、不过则还原」（与 `check_framework_numbers.py --write` 同款契约）。 |
| **不可回退点** | 无（脚本 + 生成的 HTML，可用 git 还原）。 |
| **门禁与验收** | 注入验证：改一处代码行数 ⇒ 门禁红 → `--write` ⇒ 门禁绿 → 手工改坏 ⇒ `--write` 能修回。 |
| **可回滚性** | 高。 |

### 2.4 class 化批次 5 · `settings` → `EnvConfig`（最重）

| 维度 | 内容 |
|---|---|
| **改动范围（实测）** | **src 侧**：50 个文件 import `foundation.config.settings`；**92 处 API 调用**（别名形态：`_settings.` 88 处、`settings.` 14 处、`config_cmd.py` 里 `S.` 一组）；调用形态含 `get_str` / `get_int` / `get_float` / `get_bool` / `get_legacy` / `is_set` / `known_names` / `unknown_env_vars` / `legacy_names` / `legacy_risk` / `legacy_usage` / `legacy_usage_summary` / `resolve_canonical` / `snapshot` / `reset_warnings` / `ENV_TABLE` / `EXTERNAL_ENV_VARS`。<br>**测试侧**：5 个文件、50 处直接引用（`test_settings.py` 41、`test_m2a_quickfix.py` 3、`test_p0_fixes_regression.py` 3、`test_trace_env_registration.py` 2、`test_attribution.py` 1）。<br>**待归位的实现面**：`settings.py` 28 个模块级函数（16 个公开 API + 12 个私有辅助）、模块级常量 `settings.py:504` `ENV_TABLE` 与 `settings.py:519` `EXTERNAL_ENV_VARS`、模块级告警去重集 `settings.py:657` `_warned_legacy` / `_warned_unknown`、`settings.py:976` `reset_warnings()`。<br>**跨域连带**：`foundation/compact_config.py:148`（`_settings.get_bool`）、`foundation/llm/config.py:454`（`_settings.get_str`）、`foundation/config/paths.py:113`/`:142`（惰性 import `get_legacy`/`get_str`）、`interfaces/api/app.py:41`（`settings_mod.legacy_usage`）、`interfaces/cli/commands/config_cmd.py:45`/`:276`（`S.` 别名）、`kernel/agent/prompt/governance.py:99`（同名 `reset_warnings` 需语义对齐）。 |
| **前置依赖** | ① **必须先有共享实例入口**（否则 50 处各自 `EnvConfig()` ⇒ 告警去重状态分裂 ⇒ 同一条旧名被反复告警 = 告警疲劳）。② `check_env_access.py` 必须同批适配（见下）。③ 建议先于批次 4（见 §4 顺序论证）。 || **风险** | ① **告警去重搬实例后 `reset_warnings()` 语义变化** —— 现有 `test_legacy_env_audit.py` 调 `S.reset_warnings()` 清全局集；搬实例后要改成清实例。**这正是批次 2 踩过的坑**（`ClassVar` 搬完 `importlib.reload` 不再清 ⇒ 跨文件污染），必须补显式隔离夹具。② **`ENV_TABLE` / `EXTERNAL_ENV_VARS` 的读取方有两处硬依赖**：`scripts/arch/check_env_access.py:73` 的 `_load_tables()` 直接取 `settings.ENV_TABLE` 与 `settings.EXTERNAL_ENV_VARS`；若这两个常量搬进类，门禁必须改（读类的类属性）。③ **`check_env_access.py` 的豁免名单**：该脚本第 36 行 `EXEMPT_FILES` 现在豁免 `foundation/config/settings.py` 与 `foundation/config/paths.py`（读取层）；读取层若搬到新模块（如 `foundation/config/env_config.py`），**豁免名单必须同步加新文件**，否则新模块里的 `os.environ.get` 会被判违规。④ 门禁错误文案写的是「应改用 `settings.get_xxx()`」，类化后文案与判据口径都要改。⑤ `legacy_usage` / `legacy_risk` / `legacy_usage_summary` 三个诊断函数被 CLI（`config_cmd.py`）与 API（`app.py`）消费，属诊断面，不能与读取面一起糊。 |
| **不可回退点** | **删除动作**（R-020）：删旧模块级函数必须排在该批**末位**，主体全绿后再删，删完立即复跑全量 + batch_gate，主体与删除**分两个 commit**。否则一旦中途发现要退回旧形态，回滚粒度会被一大坨 diff 淹没。 |
| **门禁与验收** | ① 旧模块级函数**零残留**（AST 断言 + grep）；② 全量 pytest 0 failed；③ `check_env_access.py` **注入违规验证**（R-019）：故意在非豁免文件里直读已登记变量 ⇒ 必须红；④ 豁免名单变更后，确认豁免文件里的直读**仍不被报**（探针别打在豁免文件里，那不是盲区）；⑤ `batch_gate.cmd` ALL GREEN；⑥ `ruff check src scripts/arch`。 |
| **可回滚性** | 中。主体（新增类 + 改调用点）可回滚；删除动作单独成 commit ⇒ 可单独 revert。若主体与删除混在一个 commit，回滚即「整批退回旧形态」，代价大但仍可行。 |
| **实施结果（2026-12-10）** | ✅ 已完成：28 个模块级函数全部归位 `EnvConfig` 实例方法；共享实例入口 `EnvConfig.current()`；`check_env_access.py` 同批适配（登记表改读 `EnvConfig.ENV_TABLE` / `EnvConfig.EXTERNAL_ENV_VARS`）。提交 `e6221f5d`，**已合并进主分支**（合并提交 `3b42c4c7`）。 |

### 2.5 class 化批次 4 · `paths` → `PathsConfig`

| 维度 | 内容 |
|---|---|
| **改动范围（实测）** | **src 侧**：20 个文件 import `foundation.config.paths`；**40 处 API 调用**（`data_dir` / `data_subdir` / `llm_json_path` / `dotenv_path` / `display_*` / `active_profile` / `session_db_filename` / `env_override` / `PROFILES`），分布在 17 个文件。<br>**测试侧**：8 个文件、51 处（`test_default_paths.py` 24、`test_cli_llm_flags.py` 8、`test_init_wizard.py` 7、`test_llm_config_prompt_paths.py` 7、`test_reload_user_dotenv.py` 2 等）；其中 `tests/test_reload_user_dotenv.py:34` 是**monkeypatch 模块级函数**（打 `paths` 模块的 `dotenv_path`）⇒ 类化后**必然静默失效**（R-014 同一坑）。<br>**待归位的实现面**：`paths.py` 10 个模块级纯函数、`PROFILES`（`:67`）、`DEFAULT_PROFILE`、`PROFILE_ENV`、`PROFILE_ENV_LEGACY`、`LEGACY_DIRS`、`DataProfile` 类。<br>**跨域连带**：`foundation/llm/quantnodes_bridge.py:44` 直接 import `PROFILES`；`foundation/storage/session_paths.py:17` import `active_profile`/`session_db_filename`；`foundation/llm/config.py:363` 用 `_paths.dotenv_path()`。 |
| **前置依赖** | ① **必须在批次 5 之后**（`paths.py:113`/`:142` 惰性依赖 `settings` 读入口，settings 类化后这些调用点要一起改，否则 `paths.py` 被改两遍）。② **`PROFILES` 必须留在 `foundation/config/paths.py`** —— `scripts/arch/check_path_literals.py` 的 `EXEMPT_FILES_C` 只豁免这一个文件（品牌目录字面量的唯一合法落点），搬走会让门禁误报。③ `R-005`（`.rules/rules.md`）明写「从 `foundation/config/paths.py::PROFILES` 取」，改落点要同步改规则文本 ⇒ **触发 `gene_locus_inventory.py --check` 漂移**，需重跑 `--write`。 |
| **风险** | ① **「profile 绑实例」会改变 env 读取时点**：现状 `active_profile()`（`paths.py:98`）每次调用都读 env（`AGENTNODES_PROFILE` + 旧名 `AN_DATA_PROFILE`），`data_dir()`（`:131`）每次读 `AGENTNODES_DATA_DIR`。绑到实例 = **env 在实例创建后改变不再反映** ⇒ 行为变化，非纯重构。需拍板口径（见 §6 Q4）。② **测试替身失效**：monkeypatch 打模块级函数 → 类化后打空，测试仍绿但**不再测到东西**（假绿）。③ **`PROFILES` 是跨层共享常量**（foundation/llm、foundation/storage、kernel、interfaces 都在用），搬进类后每次访问要走实例 ⇒ 改法要么保留模块级常量、要么全量改访问形态，后者波及 20 个文件。 |
| **不可回退点** | 同批次 5：**删除排末位、分 commit**。另外「profile 绑实例」若选错口径，回退需同时改回函数签名与 40 处调用点。 |
| **门禁与验收** | ① 旧模块级函数零残留；② `check_path_literals.py` 仍绿（尤其 `.quantnodes` 字面量未被误判）；③ **替身有效性验证**：把 `tests/test_reload_user_dotenv.py:34` 改成打实例方法后，**故意让被 patch 的路径失效，确认测试会红**（否则是假绿）；④ 全量 pytest 0 failed；⑤ `batch_gate.cmd` ALL GREEN；⑥ `ruff check src scripts/arch`。 |
| **可回滚性** | 中（同批次 5 的删除纪律）。 |
| **实施结果（2026-12-11）** | ✅ 已完成。**形态**：10 个模块级纯函数 → `PathsConfig` 实例方法；唯一推荐入口 `PathsConfig.current()`（进程级共享实例）；旧模块级函数**删净、不留转发壳**；`PROFILES` / `DEFAULT_PROFILE` / `PROFILE_ENV` / `PROFILE_ENV_LEGACY` / `LEGACY_DIRS` / `DataProfile` **常量留模块级**（§4.3 K5 裁决已执行）；**profile 不绑实例**（每次调用重读 env ⇒ 零行为变化）。<br>**落地**：提交 `b5ac3a6c`，分支 `feature/s4-paths-config`，隔离工作树 `.worktrees/s3-env-config`，父提交 `3b42c4c7`；42 文件 +683/−336；**已纯快进并入主分支 `refactor/session-lifecycle-kernel`（主分支 tip = `b5ac3a6c`，快进 ⇒ 无合并提交）；未推送**。<br>**验收**：旧函数零残留（AST + grep）；逐值差分 11 种环境态 × 20 项能力 = **220 次比对、0 差异**；全量 pytest **10081 passed / 190 skipped / 13 xfailed / 0 failed**；`batch_gate.cmd` **19/19 ALL GREEN**；体量 **483 文件 / 107,998 行**，跨层边 L1→L4 **88**（不变）。<br>**与本节规划口径的出入**：① 本节只扫了 `src/` + `tests/`，**漏列根级消费者 `install.py` / `install.sh`**（已一并迁移）；② tests 侧 fan-in **实测 12 文件 / 57 处**（本节写 8 文件 / 51 处）；③ src 侧 **实测 39 处函数调用 + 2 处常量引用**（`PROFILES` / `LEGACY_DIRS`），文件数 20 准确（本节写 40 处调用，差异来自口径）。 |

### 2.6 `ConfigHub` facade（组合式，进程级单例）（✅ 已施工 2026-12-13；前置批次 3/4/5 已全部完成）

| 维度 | 内容 |
|---|---|
| **改动范围（实测）** | **已施工**（2026-12-13）：新建 `src/agentnodes/foundation/config/hub.py` + `ConfigHub` 类，组合 5 个域：`env`/`paths`/`llm`/`compact`/`platform`——五个域类均已就位（批次 1–5 已完成），前置依赖已满足。
| **前置依赖** | 批次 3/4/5 **全部完成**（facade 要组合 5 个域类）。 |
| **风险** | （以下为**施工前**的风险评估，实测结论见本节「实施结果」行）① **缓存语义 = 最大的回归风险**（见 §6 Q1）：`LLMConfig.load()` 现在是**每次调用都重新读盘**（`llm/config.py:263`），admin 端 `PUT /system/llm` 写完 llm.json 后 `GET /system/info` 期望立即读到新值。facade 若把 llm/compact 缓存在单例里 ⇒ **「改了配置不生效」**，是明确的回归。② **`compact` 的生效值拿不到**：生效行为轴值要 `task_signature` + workspace 才能由 `assemble()` 解析；facade 里只能放**基线**，不能放「生效值」，否则又是假保证。③ **告警去重状态需要单例**（同批次 5）⇒ facade 的单例化是解药，但也意味着 facade 的引入时机影响告警行为。④ **命名与模块冲突**：`foundation/config/config_hub.py` 已经在（装 `PlatformConfig`），其 docstring 本身就叫「ConfigHub 骨架」；另 `kernel/orchestration/budget_gate.py:12` 与 `contracts.py:98` 的注释里把「ConfigHub」当作「缺省预算提供方」在用（尚未实现的语义承诺）。新建同名类会加剧概念混淆。⑤ **import 路径与规则冲突**：规格写 `from agentnodes.foundation.config import ConfigHub`，但 `foundation/config/__init__.py:31` 明写「本包不做 re-export」（R-014 / agent-dir-structuring-plan §3.3）。 |
| **不可回退点** | 删除 facade 文件与测试（纯新增 ⇒ 可回滚）。**真正不可回退的是「把全仓调用点切到 facade」**——一旦切了，回退要逐个改回，且 monkeypatch 目标全变。建议**先不切调用点**。 |
| **门禁与验收** | ① 单例语义测试：两次 `ConfigHub.current()` 同一实例；② **不缓存测试**：改 llm.json 后再取 `hub.llm` 必须读到新值（若拍板「提供 refresh 语义」，测 refresh）；③ `check_dangling_imports.py --layers`（facade 在 foundation L4，不得上行依赖）；④ `check_env_access.py` 仍绿；⑤ 全量 pytest 0 failed + `batch_gate.cmd` ALL GREEN。 |
| **可回滚性** | 高（纯新增）。若连带切调用点 ⇒ 中（需逐点回退）。 |
| **实施结果（2026-12-13）** | ✅ 已完成。**形态**：新模块 `src/agentnodes/foundation/config/hub.py` + 类 `ConfigHub`（**组合式**，非继承式——继承会静默丢字段并遮蔽 `__post_init__`）；五域经 facade 统一取用；**llm / compact / platform 每次取用都重新装载**（不缓存，§6 Q1 落地）；`env` / `paths` 走进程级共享实例（告警去重集是进程级状态）。**import 走完整路径** `from agentnodes.foundation.config.hub import ConfigHub`，**未在 `foundation/config/__init__.py` 做 re-export**（R-014）。**同名不同义已订正**：`config_hub.py` 的 `PlatformConfig`（平台域值对象）≠ facade（组合它，不替代它），两处 docstring 已写清区别；`kernel/orchestration/budget_gate.py` / `contracts.py` 里「ConfigHub 管缺省预算」的旧说法已订正（该承诺**仍未实现**，facade 不接管预算域，§6 Q5）。**落地**：分支 `feat/auto-20261213-s6-config-hub`，隔离工作树 `.worktrees/feat-auto-20261213-s6-config-hub`，父提交 `e5154089`；**未并入主分支、未推送**。**验收**：新增 11 条 facade 测试，含 admin `PUT /system/llm` → `hub.llm` 立即生效的端到端证明（**故意把 facade 改成缓存 llm 会让 3 条测试转红**——已实测，非假绿）。 |

### 2.7 workspace 枚举能力（存卡 `0678ad01` · 属本次范围）

| 维度 | 内容 |
|---|---|
| **改动范围** | 设计已在 `compact-config-truth-source-20261208.md` §7（集合来源 = 调用方显式 `--workspace` 列表 ∪ 当前 workspace；零扫盘、零写状态、零新配置面；只读入口落在 `foundation/storage/genome_store.py`，**不得构造 `GenomeStore` 实例**——其 `__init__` 会 `mkdir`）。代码未开工。<br>**新增点**：① 只读枚举函数（读 `chain.jsonl`）；② CLI 入口（形态已定，见 §6 Q6 与本节末「实施结果」行）；③ 审计标记字段名——M2 已落地，§7.4 要求的「是否已迁移」判定口径**已定死并回填**（M2 的审计文件 `compaction-migration.jsonl` 已是落地事实）。 |
| **前置依赖** | M2 已落地 ✔；M3 收尾后收益最大（此时「未迁移 workspace」确实存在且行为轴回落默认）。 |
| **风险** | ① **与 M2 的硬约束张力**：M2 规定「只迁当前 workspace」，而本卡的原始设想之一是「迁移命令输出已迁/未迁清单」。若把枚举塞进 M2 命令路径，就给 M2 引入了「集合语义」，与 M2 的单 workspace 语义冲突 ⇒ 建议**独立只读命令**（见 §6 Q6）。② 枚举若扫盘 ⇒ 假安全感（§7.3 已论证）。 |
| **不可回退点** | 无（只读新增）。 |
| **门禁与验收** | 零写状态验证：枚举前后 workspace 目录树文件数不变；未给 `--workspace` ⇒ 退化为「仅当前 workspace」并**成功退出**（不得把「集合为空」当成「没有未迁移的 workspace」）。 |
| **可回滚性** | 高。 |
| **实施结果（2026-12-12）** | ✅ 已完成。<br>**形态**：独立只读命令 `agentnodes gene compaction-status`（§6 Q6 已拍板）——**不改** `gene migrate-compaction` 的命令路径，M2 的「只迁当前 workspace」硬约束不受影响。<br>**只读原语**：L4 `foundation/storage/genome_store.py` 新增两个**模块级纯读函数** `read_chain_versions(root)` / `read_active_version_id(root)`——**不构造 `GenomeStore`**（其 `__init__` 会 mkdir ⇒ 给不存在的 workspace 建目录等于写状态）。<br>**枚举与展示**：L1 `src/agentnodes/interfaces/cli/commands/gene_status.py`。<br>**判定口径（§7.4 已定死）**：**已迁移 ⇔ 基因域版本链里存在 `activated_by_proposal == "migrate-compaction"` 的版本**——以版本链为准；审计文件 `compaction-migration.jsonl` 只作旁证（审计写失败只告警不阻断迁移 ⇒ 审计可能缺失而迁移确实成功）。<br>**集合**：显式 `--an-workspace`（可重复；旧名 `--workspace` 为 hidden alias）∪ 当前 workspace（env `AGENTNODES_WORKSPACE`，否则 cwd；**cwd 恒在集合内**——M2 的默认迁移目标恒是 cwd）。<br>**CLI 形态**：canonical `--an-workspace` + 旧名 `--workspace`（hidden alias，stderr 一次性弃用告警），沿用 `cli-an-prefix-20261111.md` 既有约定；为此在 `interfaces/cli/__init__.py` 追加了 append 版 `_platform_append_arg`（单值版会覆盖而非累积）。<br>**验收**：新增 `tests/test_gene_compaction_status.py` **17 passed**；零写状态实测（枚举前后 workspace 目录树**文件集合一致**；不存在的 workspace **未被创建**）；未给 `--an-workspace` ⇒ 文字警告 + **退出码 0**；链损坏 ⇒ 「读取失败 / 未知」+ **退出码 0**（读取失败 ≠ 未迁移）。全量 pytest 与 `batch_gate.cmd` 见本提交验收记录。<br>**与本节规划口径的出入**：① 集合比 §7.2 多一项——**cwd 恒在集合内**（env 与 cwd 可能都已被迁过，只列一个会漏掉另一个的结论）；② 命令名取 `compaction-status`（§6 Q6 只给了形态示例，未定名）；③ 判定取**任意**带迁移标记的版本，而非 §7.4 原写的「初始版本」——M2 的迁移是**新起一版**（append-only），回滚不改历史 ⇒ 标记留在链上。 |

---

## 3. 文档与代码不一致清单（逐条，含处置）

### 3.1 台账/规格状态行失实

| # | 位置 | 记载 | 实测 | 处置 |
|---|---|---|---|---|
| D1 | 纪要 front-matter + §2 裁决 12 状态 | 「M3 ⏸ 待施工」 | **M3 实现已完整在工作区**（未提交） | 改为「实现已落地于工作区，待验收提交」 |
| D2 | 纪要 §5 表 H1 行 | 「⏸ 后置：4 个目标文件在并行会话在途改动中」 | H1 **已入库**（与同文档裁决 15、§2 表自相矛盾） | 改为 ✅ 已落地 |
| D3 | 纪要 §6.3 批次进度表 批次 3 行 | 「⏸ 15 个模块级函数归位」 | **已完成**，实际 **17 个**函数（规格漏算 2 个） | 改为 ✅（17 个） |
| D4 | `config-domain-classification` front-matter | 「批次 1 已完成；批次 2 施工中」 | 批次 1/2/3 **全完成** | 改为「批次 1–3 已完成，4–5 与 facade 待施工」 |
| D5 | `config-domain-classification` §2 批次表 | 批次 4 fan-in 15 / 批次 5 fan-in 48 | 实测 **20 / 50**（src 文件数） | 按实测回填（并注明 fan-in 口径是「文件数」还是「调用数」） |
| D6 | `foundation-param-layers` §11.5 表 | 「H1 ⏸ 后置」 | H1 已落地 | 改为 ✅ |
| D7 | `foundation-param-layers` §7 施工顺序表 | 3b 行未标 M1/M2/M3 状态；3c 行 H1 未标 ✅ | M1/M2 ✅、M3 在途、H1 ✅ | 回填 |
| D8 | `compact-config-truth-source` front-matter | 「M3 未施工」 | 同 D1 | 回填 |
| D9 | `compact-config-truth-source` §6.6 | 「当前树复核：HEAD `d592c80c`（工作区干净）」 | HEAD 已是 `5af4f85f`，工作区**不干净**（M3 在途 6 文件） | 该节改标题为「2026-12-09 快照」，另加当前复核 |
| D10 | 纪要 §8.1 待办清单 | 8 行全部无状态标记 | H1/批次 3/M1/M2 已完成；M3 在途 | 补状态列 |
| D11 | 三份规格的体量数字 | 480 文件 / 107,623 行 | 实测 **480 / 107,665**（M3 在途未提交所致） | M3 收尾时按「提交树口径」回填 |

> **2026-12-11 复核**：D1–D11 的处置**均已随各批次回填**（纪要 / 规格 / 三层文档的对应状态行已订正，体量数字已按提交树口径回写）。§3.2 的 C1–C5 是**规划期识别的冲突**：C3（「profile 绑实例」改变 env 读取时点）已按 §6 Q4 的推荐口径**不绑值**消解；C1 / C2 随 S6 facade 开工时处理。

### 3.2 规格与代码的实质冲突（非状态行）

| # | 冲突 | 说明 |
|---|---|---|
| C1 | **facade import 路径 vs「不做 re-export」** | 规格写 `from agentnodes.foundation.config import ConfigHub`；本仓 `foundation/config/__init__.py:31` 明写不做 re-export（R-014 教训：re-export 让 monkeypatch 静默失效）⇒ 规格示例**违反本仓既有规则**。见 §6 Q2。 |
| C2 | **「ConfigHub」一名两义** | `foundation/config/config_hub.py` 已在（装 `PlatformConfig`），其 docstring 自称「ConfigHub 骨架」；另 `kernel/orchestration/budget_gate.py:12`/`contracts.py:98` 的注释把 ConfigHub 当「缺省预算提供方」。新建同名类会加剧混淆。 |
| C3 | **「profile 绑实例」改变 env 读取时点** | 现状每次调用读 env；绑实例后实例创建后的 env 变化不反映 ⇒ 不是纯重构。见 §6 Q4。 |
| C4 | **批次 4/5 的规格数字偏轻** | fan-in 15/48 vs 实测 20/50（src 文件），且规格未计入「测试替身失效面」（批次 4 有 1 处 monkeypatch 必改、批次 5 有 5 个测试文件 50 处引用）。 |
| C5 | **批次 4 与批次 5 的实施顺序在规格里是 4→5，但依赖方向相反** | `paths.py` 依赖 `settings` 的读入口 ⇒ 规格顺序会让 `paths.py` 被改两遍。见 §4。 |

---

## 4. 施工顺序：串行 / 并行 / 冲突点

### 4.1 建议顺序

规格的顺序是 H1 → 批次 3 → M1 → M2 → M3 → 批次 4/5 → facade。建议在 M3 之后**调整批次 4/5 的先后**，并把两张门禁卡插到前面：

```
S0  M3 收尾（验收 + 体量回填 + 文档回填 + 提交）        ← 串行，最先      ✅ 6b384931
S1  体量门禁 --strict（6720fb25）                     ← 可与 S0 并行     ✅ fb0c9ebd
S2  簇内计数写回工具（c6460a22）                      ← 可与 S0 并行     ✅ 62df940f
S3  class 化批次 5（settings → EnvConfig）             ← 串行（依赖 S0）  ✅ e6221f5d → 已并入主分支 3b42c4c7
S4  class 化批次 4（paths → PathsConfig）              ← 串行（依赖 S3）  ✅ b5ac3a6c（已快进并入主分支 / 未推送）
S5  workspace 枚举（0678ad01）                        ← 可与 S3/S4 并行  ✅ 已完成（2026-12-12）
S6  ConfigHub facade                                   ← 串行（依赖 S3+S4）✅ 已完成（2026-12-13，未并入主分支）
```

**为什么批次 5 先于批次 4（与规格相反）**：`paths.py:113` 与 `:142` 惰性 import `settings.get_legacy`/`get_str`。若先做批次 4（`paths` 类化，settings 仍是模块函数），批次 5 再把 settings 改成类方法 ⇒ `paths.py` 的内部调用点必须**二次修改**，且这两批的 diff 会在同一个文件上打架。先做批次 5，`paths.py` 在批次 4 里一次性改成新形态。

### 4.2 可并行的组合

| 组合 | 依据 |
|---|---|
| S0 ∥ S1、S0 ∥ S2 | 分别动 `src/agentnodes/` 与 `scripts/arch/`，无文件交集。 |
| S5 ∥ S3/S4 | 枚举只读、落 `foundation/storage/genome_store.py` + CLI；但**若采纳「枚举并入 migrate-compaction 输出」的口径，则与 M2 命令同文件 ⇒ 不可并行**（见 §6 Q6）。 |

### 4.3 必须串行的组合与冲突点

| 冲突点 | 冲突内容 | 消解 |
|---|---|---|
| **K1（历史冲突，已消）** | M1/M3 与批次 3 都改 `llm/config.py::_build_compact_config` | **已消**：批次 3 已把该函数归位为 `LLMConfig.build_compact_config`（`llm/config.py:543`），M1/M3 改的是类方法 ⇒ 裁决 12 的冲突点不再存在。 |
| **K2（现存）** | M3 在途改动 vs 批次 4/5 对 `llm/config.py` 的改动（`_paths`/`_settings` 导入行与两个调用点） | S0 先提交，M3 与批次 4/5 分属不同 commit ⇒ 不冲突。 |
| **K3（现存）** | 批次 4（paths）vs 批次 5（settings）在 `paths.py` 上的二次改动 | 顺序 5→4 消解（§4.1）。 |
| **K4（现存）** | 批次 5 改 `settings.py` 的公开读取面 vs `scripts/arch/check_env_access.py:73` `_load_tables()` 直接取 `settings.ENV_TABLE`/`settings.EXTERNAL_ENV_VARS` | 门禁适配必须与批次 5 **同一个 commit**，否则中间态门禁红。 |
| **K5（现存）** | 批次 4 搬 `PROFILES` vs `scripts/arch/check_path_literals.py` 豁免名单（只豁免 `foundation/config/paths.py`）+ `R-005` 规则文本 | **不搬 `PROFILES`**（保留模块级常量）⇒ K5 消失；仅需在批次 4 内说明「常量留模块级」的取舍。 |
| **K6（现存）** | 任何改 `src/` 的批次 vs 体量数字门禁 | 先做 S1（--strict），并行窗口 warn、提交前 strict。 |
| **K7（现存）** | facade 新建 vs `foundation/config/config_hub.py` 既有模块 + `kernel/orchestration` 注释里的「ConfigHub」语义 | 见 §6 Q2 / Q5。 |

---

## 5. 存卡分类（纪要 §8.2）

| 卡 | 内容 | 是否属本次范围 | 处置 |
|---|---|---|---|
| `0678ad01` | workspace 枚举能力（裁决 14 另立） | ✅ **属于** | 纳入规划（§2.7）。它正是 M3「未迁移 workspace 回落默认」这一后果的缓解手段；M2 已落地 ⇒ §7.4 要求的「是否已迁移」判定口径现在可定死。**已排 S5 并完成施工**（2026-12-12，见 §2.7 实施结果行）。 |
| `6720fb25` | 体量门禁加 `--strict` 开关（并行窗口 warn / 提交前 strict） | ✅ **属于** | 纳入规划（§2.2）。批次 4/5 会大量改 `src/`，没有 warn 模式时并行窗口会被体量数字卡死。**建议排 S1**。 |
| `c6460a22` | 簇内计数门禁只检查不修，仓内无写回工具 | 🟡 **施工配套**（不属三层体系语义） | 纳入执行（§2.3）：批次 4/5 会让簇内计数漂移，没有写回工具就只能手改架构图 HTML。**建议排 S2**。 |
| `0b357388` | `foundation-param-layers` 页面的体量数字无门禁覆盖 | 🟡 **施工配套** | 页面（`docs/foundation-param-layers-20261207.html`）确实带体量数字且不被 `check_framework_numbers.py` 覆盖（该脚本只钉框架 md + 框架 html）。本轮三层文档会改（状态回填）⇒ **建议同一批把页面数字也纳入门禁或至少纳入回填清单**，但不单独排期。 |
| `d79deb12` | `core.py` 零引用重复常量 `_TOOL_OUTPUT_MAX_CHARS` | ❌ **不属于** | 实测仍在（`kernel/agent/compact/core.py:333`，仍零引用）。与三层参数体系无关（是压缩层的死常量清理）。**单列说明、不纳入本规划**；若顺手处理，按 R-020 删除排末位、单独 commit。 |
| `3d2700be` | llm.json `compact` 段未知键静默丢弃 | ❌ **不属于**（已完成） | 实测已落地 ⇒ **可 dismiss**。 |
| `01244613` | onboard 路径档位与 .env 显示不一致 | ❌ **不属于**（已覆盖） | 已覆盖 ⇒ **可 dismiss**。 |

---

## 6. 需要你拍板的问题（含推荐）

| # | 问题 | 推荐选项 | 理由 |
|---|---|---|---|
| **Q1** | **facade 是否缓存 llm/compact 的值？** | **不缓存**（facade 只提供入口，`hub.llm` 每次取都重新 `LLMConfig.load()`；或显式 `refresh()`） | 现在 `LLMConfig.load()` 每次调用都重读盘，且 admin `PUT /system/llm` 写完 llm.json 后 `GET /system/info` 期望立即生效（`interfaces/api/routers/system.py` 4 处 `LLMConfig.load()`）。缓存 ⇒「改了配置不生效」，是明确回归。facade 的价值是**统一入口**，不是缓存层。 |
| **Q2** | **facade 放哪、叫什么、怎么 import？** | 新建 `src/agentnodes/foundation/config/hub.py`，类名 `ConfigHub`，import 走 `from agentnodes.foundation.config.hub import ConfigHub`（**不 re-export**）；或改名为 `ConfigFacade` 以避开与 `config_hub.py` 的同名 | 规格示例 `from agentnodes.foundation.config import ConfigHub` 违反本仓 `foundation/config/__init__.py:31` 的「不做 re-export」（R-014 教训：re-export 让 monkeypatch 静默失效）。另 `config_hub.py` 已在且自称「ConfigHub 骨架」，同名类加剧混淆。 |
| **Q3** | **EnvConfig 的共享实例入口在批次 5 里就建，还是等 facade？** | **批次 5 内建**（例如 `EnvConfig.current()` 或模块级默认实例），facade 复用它 | 告警去重集（`settings.py:657`）搬实例后，若 50 处调用各自 new ⇒ 同一条旧名被反复告警（告警疲劳）。等 facade 意味着批次 5 落地时状态是分裂的，facade 之前的窗口期就在漏告警。 |
| **Q4** | **「profile 绑实例」怎么定？** | **先只做「函数 → 类方法」，不绑值**：profile 的解析仍在调用时读 env；若确需绑实例，则绑的是「profile 名」而非「profile 值」。**或直接放弃「绑实例」** | 现状每次调用读 env（`paths.py:98`/`:131`）；绑实例后 env 变化不反映 ⇒ 行为变化而非纯重构。影响 onboarding、CLI 多 profile、`AGENTNODES_DATA_DIR` 覆盖等场景。**推荐把「语义变更」与「形态变更」拆开**。 |
| **Q5** | **facade 是否要接管 `kernel/orchestration` 注释里「ConfigHub 管缺省预算」的语义承诺？** | **本轮不接管**，只在 facade docstring 里标注该承诺仍未实现，另立事项 | `budget_gate.py:14`/`contracts.py:98` 的注释把 ConfigHub 当缺省预算提供方，但仓库里没有任何实现。批 0 已把 `DEFAULT_SESSION_BUDGET` 登记为三层盘点 Agent 运行层静态项（`static:DEFAULT_SESSION_BUDGET`），但本批不开放 env 覆盖，facade 仍不接管。 |
| **Q6** | **workspace 枚举的 CLI 形态：独立命令 vs 并入 `gene migrate-compaction` 输出？** | **独立只读命令**（如 `agentnodes gene compaction-status --workspace ... [--workspace ...]`），**不改 M2 命令路径** | M2 的硬约束是「只迁当前 workspace」；把集合语义塞进 M2 会给一次性迁移引入「多 workspace 集合」语义，且 M2 明确「不枚举其它 workspace」。独立命令也让枚举**不可用时不阻塞迁移**（§7.5 退化语义）。 |
| **Q7** | **M3 是否连同 `compact-config-truth-source` §6.0 的评测交叉覆盖缺陷一起修？** | **是**，至少在 M3 收尾后紧邻修 | M3 之后行为轴**只剩**基因域一个来源；§6.0 的缺陷（评测里装配用任务目录 workspace 而非 harness workspace）会让行为轴取到错误 workspace 的值 ⇒ 从「评测内部偏差」升级为「唯一真值源出错」。修法面小（把 harness workspace 传到装配点，参照 `src/agentnodes/evals/run_evals_llm.py:186`/`:212` 现有写法）。 |

---

## 7. 附录：本次核实的实测口径与命令

**核实方式**：全部只读。未改任何产品代码、未 `git add`、未提交、未推送。工作区现有 6 个未提交文件（M3 在途）与本次核实无关，**未触碰**。（**2026-12-11 更新**：M3 已入库，工作区不再有这 6 个在途文件；见本文头部回填表。）

**口径更正（2026-12-11 · 批次 4 施工时实测）**：下表是 2026-12-10 的规划口径。批次 4 施工时重扫的结果为：`paths` fan-in 的 src 侧 **39 处函数调用 + 2 处常量引用**（`PROFILES` / `LEGACY_DIRS`），文件数 **20** 不变（下表写 40 处调用，差异来自口径）；tests 侧 **12 文件 / 57 处**（下表写 8 文件 / 51 处）；另**漏列根级消费者 `install.py` / `install.sh`**（已一并迁移）。

**实测到的规模（本文引用的所有数字）**

| 口径 | 实测值 | 测量方法 |
|---|---|---|
| `paths` fan-in | src **20 个文件** / **40 处** API 调用（17 个文件） | 全量匹配 `foundation.config.paths` 导入与 `paths.*()` 调用 |
| `settings` fan-in | src **50 个文件** / **92 处** API 调用（49 个文件） | 同上，API 名白名单匹配（避免把无关 `S.` 别名算进来） |
| `settings` 测试耦合 | **5 个文件 / 50 处** | `tests/` 内 `settings.ENV_TABLE` 等直接引用 |
| `paths` 测试耦合 | **8 个文件 / 51 处** | 同上 |
| `llm/config.py` 顶层函数 | **0**；`LLMConfig` 类成员 **22** | AST 解析 |
| `settings.py` 模块级函数 | **28**（16 公开 + 12 私有） | AST 解析 |
| `paths.py` 模块级函数 | **10** | AST 解析 |
| `LLMConfig.load()` 调用点 | **42 处 / 23 文件** | grep |
| `PlatformConfig.load()` 调用点 | **2 处** | grep |
| 层体量（当前工作区） | 480 文件 / **107,665 行**（L1 122/23,730 · L4 67/13,250） | `check_framework_numbers.py` 实测输出 |

**跑过的门禁 / 测试（只读）**

| 命令 | 结果 |
|---|---|
| `pytest tests/test_llm_config.py tests/test_compact_show_cli.py tests/test_gene_migrate_compaction.py -q -p no:hypothesispytest -p no:hypothesis` | **65 passed** |
| `scripts/arch/check_env_access.py` | [OK] 0 问题 |
| `scripts/arch/check_doc_links.py` | [OK] 1009 条相对链接可达（579 md） |
| `scripts/arch/check_doc_code_refs.py` | [OK] 1958 条引用可解析（既有漂移 182 条为基线） |
| `scripts/dev/gene_locus_inventory.py --check` | [OK] locus 集合未变 |
| `scripts/arch/check_framework_numbers.py` | **[X]** 3 处体量数字漂移 + 跨层边 86→87 ⇒ **返回 1（当前树为红，因 M3 在途）** |
| `git status --short` | 6 个文件（M3 在途），无 stash |

**提交前必跑（本仓 `.rules/rules.md` §2）**：全量 pytest（Python 3.13，`-n 12 --dist loadgroup`，必带 `-p no:hypothesispytest -p no:hypothesis`）→ `scripts\batch_gate.cmd` ALL GREEN（19 步）→ 架构图/体量数字同步 → `check_doc_code_refs.py` → `gene_locus_inventory.py --check`。
