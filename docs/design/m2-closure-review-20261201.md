# M2 收官复核（2026-12-01）

> **性质**：里程碑复核记录（进入 M3 前的关账检查）。
> **方法**：独立 Explore agent 逐项实读复核（不信任实施记录，file:line
> 级验证 17+2 项）+ 计划验收条款对照 + 真机 12 项回归抽查。
> **范围**：M2-A `2ab2cafb` / M2-B `69b9c3e4` / M2-C `f2549e72` /
> M2-D `d569b7ff` 四批 + 复核微修。

## 1. 独立复核结果（agent 实读判定）

**17+2 项全部落地，无回归**。逐项 file:line 证据见复核 agent 输出
（摘要）：

- M2-A 六项：consumer lifespan 统一（旧直启已删、全仓唯一调用点在
  lifespan）/ attempts 收敛自管短连接 / goal kill-switch 唯一 canonical /
  plan 请求级工具收敛（kernel 本地集合，无 L3→L2）/ tool.denied 两分支
  emit / path_scope create+executor 双点校验 —— 全落地；
- M2-B 三项：cancel_pending 按 owner 清理 + `_resolve_future_threadsafe`
  跨 loop 分派 / on_result 唯一出口（cancel 不重复 emit）/
  /cancel 接线带 cancelled_pending —— 全落地；
- M2-C 三项：migration v8 表+索引 / Persister Protocol 两触发点
  best-effort / SQLite 实现短连接 + sweep + history 归属校验 —— 全落地；
- M2-D 五项：token_epoch 补列 / ver 签发校验（无 ver=0 兼容）/
  middleware 四态一次查询 / auth 端点四件 + 依赖二次校验 /
  admin reset bump —— 全落地；
- 无循环 import、无层向违规、无遗漏调用点；四个新测试文件引用符号与
  实现逐一对应。

### 复核发现（均不构成回归）

| # | 发现 | 处置 |
|---|---|---|
| 1 | `verify_token(expected_ver=)` 产品代码无人用（middleware 与依赖改用 `token_version` 自行比对），仅测试引用 | 保留（兼容 API，删除反破坏测试）；记录 |
| 2 | `PermissionGateway.pending` 类型注解漂移（实为元组） | **已修**（本次复核顺手） |
| 3 | `get_current_user_id` 二次校验只认 Bearer 头，query param token 不触发 | 记录——`/api/auth/*` 无 SSE 端点，实际影响可忽略 |

## 2. 真机回归抽查（12/12 PASS，后端 PID 636 运行 M2-D 代码）

后端健康 / epoch 版登录 / me 端点校验 / 伪造签名 token 401 / 匿名 401 /
审批 history 端点 / refresh 端点 / 源会话消息完好（10 条）/
logout-all 端点 / 旧 token 拒绝 / 重登恢复 / SSE 事件流握手。

## 3. 计划验收对照（agent-capability-gap-closure-plan §5 A2/A3）

| 验收条款 | 证据 | 判定 |
|---|---|---|
| A2 未授权访问无受保护副作用 | enforce 覆盖齐全 + G2 kill-switch 收敛至 canonical + G11 workspace 校验；workflow definitions 的共享语义已在复核中定性为 by-design（团队资产） | ✓ |
| A2 拒绝审批无受保护副作用 | deny → `PermissionDeniedError` → 工具失败，无部分执行（既有 + M2-B cancel 路径同一出口） | ✓ |
| A2 授权撤销生效 | M2-D epoch：改密/重置/logout-all → 旧 token 立即 401（真机五步） | ✓ |
| A2 高风险操作按披露策略处理 | shell=主机级、网络无限制、隔离 worker 未接线——部署披露见 m2a-quickfix-plan §8 | ✓ |
| A2 Plan/审批不代替 OS 沙箱 | G9 请求级禁 shell + 披露明示「审批规则不是安全边界」 | ✓ |
| A3 断线重连不重复执行/不丢终态 | SSE Last-Event-ID + replay.done + 前端幂等（fa896315 契约）| ✓（既有） |
| A3 取消×审批竞争结果确定 | M2-B：cancel → future 收到 DENY(cancelled) 确定值，无 300s 挂起；迟到 respond 因条目已 pop 返回 False | ✓ |
| A3 Plan 越权失败可观察 | A3-G8 `tool.denied` 事件（此前仅 error envelope） | ✓ |
| A3 重启恢复 | attempts 收敛（M2-A）+ 审批 pending→interrupted（M2-C）——「标记中断+手动 resume」= 业界基准 | ✓ |
| A3 排队/取消/审批/成功/失败语义统一 | FOLLOWUP 队列（既有）+ 取消三终态 + attempts/审批两表终态落库 | ✓ |

## 4. 基线缺口 19 项状态终表（m2-baseline-findings §3）

| 缺口 | 状态 | 去向 |
|---|---|---|
| A3-G2 lifespan consumer | **已修** | M2-A |
| A3-G1 僵尸行收敛 | **已修** | M2-A |
| A3-G5 取消×审批 | **已修** | M2-B |
| A3-G8 工具拒绝事件 | **已修** | M2-A |
| A3-G9 双轨漂移 | 待清理批 | D2=b（另立方案） |
| A3-? 审批×consumer 桥接未验证 | **已验证+修复** | M2-B（真机揪出跨 loop 缺陷） |
| G1 workflow definitions 归属 | 关闭（by-design） | 复核降级；D1=b 多租户时重开 |
| G2 IDOR kill-switch | **已收紧** | M2-A |
| G3 审批持久化 | **已修** | M2-C |
| G7 kernel 纵深 | 关闭（D4=a） | G2/G11/G9 已修；4 wrapper 仅审计记录 |
| G8 token 吊销 | **已修** | M2-D |
| G10 symlink/TOCTOU | 遗留（低概率） | 不阻塞 M3；随沙箱专项一并评估 |
| G11 schedule workspace | **已修** | M2-A |
| G4 shell 沙箱 / G5 隔离 worker / G6 网络限制 | 另立项 | D1=a + 部署披露（m2a-quickfix-plan §8） |
| A3-G3 持久化队列 | 另立项 | L 级；workers 恒 1 现状披露 |

## 5. 裁决兑现核对（D1-D5）

| 裁决 | 兑现 |
|---|---|
| D1=a 可信自托管 | ✓ 部署披露落档；G4/G5/G6 移出 |
| D2=b legacy 另立清理批删除 | 批次未开工（下一批，需单独方案） |
| D3=a 审批完整落 DB | ✓ M2-C（含诚实边界：执行级恢复另立项） |
| D4=a 只修实际缺口 | ✓（4 wrapper 审计记录：goal 旁路已收紧；study-404/permission 条件/workflow 短路为有意豁免，随 D1=b 重审） |
| D5 五批切分 | ✓ M2-A/B/C/D 已交付；清理批待开工 |

## 6. M3 前置结论

- **M2 验收达成**：A2/A3 验收条款逐条有据；19 项基线缺口中 9 项已修、
  3 项关闭（by-design/裁决）、1 项待清理批、6 项另立项（披露/专项）、
  其余随批消化；
- **不阻塞 M3 的遗留**：G10（低概率）、前端 permission_result/审批历史
  UI 接线、jti denylist、执行级恢复、持久化队列——均已记录去向；
- **下一批（M3 之前可选）**：D2=b 清理批（删 legacy 双轨）——独立方案
  另立，不与本记录混合；
- **M3（编码闭环 A5/A6/A7）可开工**。

## 7. 测试与门禁终态

- 串行全量 **8403 passed / 0 failed**（M2 四批累计 +52 例）；
- batch_gate ALL GREEN（collect 8590 锚 / 架构数字 / token hygiene / …）；
- 架构 467 文件 / 99,460 行（复核顺手修注解后微涨，提交时同步）；
- 未 push（既有纪律）。
