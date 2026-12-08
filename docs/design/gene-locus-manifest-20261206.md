# 基因位点清单（只读盘点）

> 由 `scripts/dev/gene_locus_inventory.py` 生成；**不修改** `AGENTS.md` / `.rules/rules.md`。
> 生成日期：2026-12-06 · 口径：原则即最小单元；四字段为结构 slot，不单独编号
> 清单指纹：`3f73fe13eabb9d6abb83b735f89ecf6d21046e1de62b7b70ecc99b72a0c92965`

共 **30** 个原则级 locus（原则 10 + 规则 20），另登记 2 个结构区块（不计数）。

## 原则（AGENTS.md）

| locus | 标题 | 行 | 哈希（前 12） | 字符 |
|---|---|---|---|---|
| `L0-P01` | Think Before Coding（编码前思考） | 10–13 | `45fbe6b6d02f` | 107 |
| `L0-P02` | Simplicity First（简洁优先） | 15–17 | `c4f4c05d8a85` | 70 |
| `L0-P03` | Surgical Changes（精准修改） | 19–23 | `780f20ebf8ce` | 135 |
| `L0-P04` | Goal-Driven Execution（目标驱动） | 25–27 | `b474d32e58f4` | 83 |
| `L0-P05` | Context First（上下文优先） | 29–32 | `30f181dc51c0` | 82 |
| `L0-P06` | Verify-Then-Proceed（改完即验） | 34–37 | `b58b97c5a959` | 107 |
| `L0-P07` | Loop Until Done（循环到目标） | 39–41 | `a4fd07541ed0` | 77 |
| `L0-P08` | Memory Hygiene（记忆清洁） | 43–46 | `d622e3dc81d4` | 129 |
| `L0-P09` | Safety First（破坏性操作红线） | 48–60 | `478789761807` | 536 |
| `L0-P10` | Git First, Doc First（先 git，先文档） | 62–66 | `3f22910a559f` | 186 |

## 规则（.rules/rules.md）

| locus | 标题 | 级别 | 行 | 哈希（前 12） | 字符 |
|---|---|---|---|---|---|
| `R-001` | 四层单向依赖 | MUST | 13–31 | `a07dc0b94e2a` | 811 |
| `R-002` | 环境变量只经 settings 读 | MUST / 禁止直读 | 33–49 | `f6e53199d66e` | 749 |
| `R-003` | 旧名降级为诊断事实，不做读取回退 | MUST | 51–61 | `e79be92a3786` | 578 |
| `R-004` | 删兼容层前先建只读审计 | MUST | 63–70 | `d83072fef1aa` | 203 |
| `R-005` | 目录名只从 PROFILES 取 | 禁止硬编码 | 72–79 | `cac213b91b75` | 325 |
| `R-006` | LLM 配置三路径链，坏文件不跳过 | MUST | 81–98 | `3e82b3ff49c2` | 473 |
| `R-007` | 提交前三件套：全量 pytest + batch_gate + 架构图 | MUST | 104–249 | `3d6b6535e9b8` | 6442 |
| `R-008` | LLM 替身要挂满全部 4 个入口 | MUST | 257–284 | `37a35f5174df` | 1304 |
| `R-009` | 断言必须有正向前提，且不许靠对照物 | MUST | 286–308 | `27a9ee475493` | 856 |
| `R-010` | 不提交红测试，用 strict xfail 钉目标状态 | MUST | 310–317 | `da7f64c2a974` | 356 |
| `R-011` | 门禁绿 ≠ 无违规，改名/批量替换后必须做 diff 上下文复核 | MUST | 319–352 | `7b6a23067892` | 1213 |
| `R-017` | 并行下失败的测试先判「隔离」还是「真实缺陷」 | MUST | 354–371 | `61b6d9246bef` | 871 |
| `R-018` | 安全断言要覆盖真实入口形态，不能只测"构造出来的漂亮输入" | MUST | 373–394 | `15ae4be25cfb` | 1041 |
| `R-019` | 门禁的价值 = 注入违规后会不会红，不是"当前 0 违规" | MUST | 396–406 | `ef3cda95f2e4` | 472 |
| `R-014` | Loop 结构变更前必须先给方案 | MUST | 412–425 | `c66e34373eba` | 545 |
| `R-016` | 删 fallback 之前，先有覆盖「所有出口」的网 | MUST | 427–434 | `71a26404971f` | 305 |
| `R-015` | 删任何"接线对象"之前必须满足四项 | MUST | 436–446 | `3903f8104d98` | 353 |
| `R-020` | 死代码删除必须是任务的最后一个工序 | MUST | 448–462 | `39eae351d925` | 517 |
| `R-012` | 先文档后代码，且必须回填实测数字 | MUST | 464–492 | `5f0cce36656d` | 711 |
| `R-013` | 一批准一个 commit，message 写"为什么" | MUST | 498–508 | `25565a1a0919` | 488 |

## 结构区块（登记但不计入 30）

| locus | 内容 | 行 | 哈希（前 12） |
|---|---|---|---|
| `L0-S01` | Before Acting Checklist（操作前清单） | 68–78 | `05133d380525` |
| `L0-S02` | 分层加载 + 晋升细则（元规则） | 82–111 | `c3f1f6f7607e` |

## 如何 diff

```bash
python scripts/dev/gene_locus_inventory.py --check   # 有变化返回 1
python scripts/dev/gene_locus_inventory.py --write   # 重新生成清单
git diff src/agentnodes/kernel/evolution/gene-locus-manifest-20261206.json
```

单条 locus 变化 → 对应 `content_sha256` 变；增删条目 → `loci` 长度与 `locus_set_sha256` 变。

结构区块（L0-S01 / L0-S02）同样逐条比对：正文变了会打印「内容变化: <ID>」并返回 1；
`counts` 与条目对不上同样算漂移。
