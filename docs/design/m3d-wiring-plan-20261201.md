# M3-D 图片链路接线方案——ast-grep 语义定位版（2026-12-01）

> **性质**：实施方案（doc first，待批准）。基于 ast-grep 0.51.3 结构化
> 定位（非逐文件 grep）。前置：[M3-D 原方案](./m3d-image-input-plan-20261201.md)、
> [收口计划](./m3c-m3d-completion-plan-20261201.md)。

## 0. 语义定位结论（颠覆性简化）

ast-grep 定位显示：**并行工作已把执行侧全部接通**，剩余缺口只有入口一处。

| 链路环节 | 状态 | 证据（ast-grep/实读定位） |
|---|---|---|
| payload["images"] → WorkRequest | **已通** | `api_chat_request` 已有 `images` 参数（entry_adapters.py:33），STEER 拒绝 + FOLLOWUP 强制已内建 |
| payload → 多模态 messages | **已通** | session_controller.py:382-391：`request.payload.get("images")` → `image_message_content` 构建 vision content 数组 |
| 执行时 vision gating | **已通** | session_controller.py:401-409：`model_supports_images(config, catalog)` 不支持 → ValueError（run.failed 可观察） |
| spec.images → ctx.images | **已通** | engine_adapters.py:197 `getattr(spec, "images", None)` → ToolContext |
| ctx.images → 多模态历史 | **已通** | pre_run.py:61-63、engine_adapters.py:203-211（含保真断言 :211） |
| 用户消息 image part 持久化 | **已通** | projection_handlers.py:120-133：`data.get("images")` → image parts（`<mid>:image:<n>`） |
| 历史图片预算 | **已通** | history_convert.py:13 `MAX_HISTORY_IMAGE_URL_CHARS`(28MiB)、:368 裁剪 |
| breakdown image 段 | **已通** | context/breakdown.py（并行已改，token_utils content_text_and_image_count） |
| 校验器 | **已通** | apps/chat/images.py：数量/单张/总量/base64/签名 |
| **SendTurnInput.images 字段** | **缺失** | send_turn.py:121-142 字段清单无 images |
| **message_received 带图** | **缺失** | send_turn.py:321/:525/:537 三处发射只带 content |
| **入口接线** | **缺失** | chat.py:54-65 `_reject_unavailable_images` 校验后**无条件 422**；:196/:888 两个入口 |
| **L1 准入（attempt 前）** | **缺失** | 执行时 gating 在 attempt 之后（session_controller:408）——D1 要求 attempt/事件副作用之前拒绝 |

## 1. 实施（四步，全 S 级）

### 1.1 SendTurnInput 加字段（send_turn.py）

`images: list[str] | None = None`；`gw.entry.submit(api_chat_request(..., images=inp.images))`。

### 1.2 message_received 三处发射带 images（send_turn.py）

:321 publish_sse、:525 emit（持久化事实源）、:537 record_user_message——
`data.get("images")` 时附 `"images": inp.images`（投影 :120-133 自动建
image parts → GET messages 回放自愈）。

### 1.3 入口翻转（chat.py 两个入口）

`_reject_unavailable_images` 拆成两段：
1. `validate_images`（保留——畸形/超限 422）；
2. **删除无条件 422**，改为：解析生效模型（`body.model` 覆盖 > `LLMConfig.load()`）
   → `model_supports_images` 不支持 → **422 明确拒绝**（D1：attempt/事件
   副作用之前；解析与执行端同源——同一 LLMConfig.load() + catalog + 用户覆盖）；
3. SendTurnInput 传 `images=body.images or None`。

### 1.4 历史带图放行（依赖核验）

`ImageHistoryUnavailable` 保护（chat.py:244/579）维持，直到 history_convert
构建 image_url parts 核验通过（并行已改 history_convert——定向测试核验后
翻转；不通过则本项维持拒绝并记录）。

## 2. 测试计划

| 类别 | 用例 |
|---|---|
| 入口 | 纯文本零回归；合法图 → 200 且 user 消息带 image part；非法/超限 → 422（校验文案）；不支持模型 → 422（能力文案）；STEER+图 → 明确拒绝 |
| send_turn | SendTurnInput.images → api_chat_request payload["images"]；message_received 带 images；无图请求零变化 |
| 持久化/回放 | 写后 GET messages 含 image part（url/dataURL）；分叉复制带图会话（图片随事件走） |
| 准入 | body.model 覆盖不支持 → attempt 创建前 422；执行时 gating 二次防线保持 |
| 回归 | 既有 image guard / 入口 / send_turn 测试同步更新（原「拒绝」断言翻转） |

## 3. 不做

- @文件 mention（另立）；前端 Composer 对齐（数量/大小提示，另批）；
- 压缩摘要保留视觉内容（明示不保留）；真实 provider 端到端（D3，需
  支持 vision 的真实模型，MiniMax-M3.1-Flash 是否支持待核）。

## 5. 当前模型能力实测（2026-12-01）

`catalog.get_info('minimax', 'MiniMax-M3.1-Flash')` → **supports_vision:
False**（source=cached，modalities=None）。含义：

- 接线完成后，当前模型发图会被 gating **诚实拒绝**（422「不支持」）——
  这是正确行为，不是缺陷；
- D3 端到端验收需切到 catalog 确认支持 vision 的模型；若用户确认实际
  模型支持视觉，可在 LLM 配置设 `model_supports_vision` 覆盖
  （vision.py:39-41 fail-closed 读取）——覆盖后 gating 放行；
- MiniMax 系模型的真实多模态能力以官方文档为准，catalog 缓存可能滞后。

## 6. 验证与提交

定向测试 → 串行全量 → batch_gate → 架构数字同步 →
路径限定中文 commit（不 push）。D3 端到端需真实 vision provider——
先核 MiniMax-M3.1-Flash 的 modalities，支持则真机发图验收，不支持则
列阻塞待用户切模型。

## 7. 实施状态（2026-12-02）→ **D1/D2 已落地，入口保持拒绝**

### 7.1 四步落地情况

| 步骤 | 状态 | 落点 |
|---|---|---|
| §1.1 `SendTurnInput.images` + payload 透传 | ✅ | `apps/chat/send_turn.py`：`images: list[str] \| None = None`；`api_chat_request(..., images=inp.images)` |
| §1.2 三处发射带 images | ✅ | `seed_user` / persist `emit(message_received)` / `record_user_message` 三处均附 `images`（无图时不出现该键，零回归） |
| §1.3 入口翻转 | ⏸ **按裁决保持拒绝** | `interfaces/api/routers/chat.py::_reject_unavailable_images` 仍在校验后无条件 422。能力准入改由 apps 层 `_admit_images` 承担（attempt / 事件副作用之前），入口翻转留待 D3 受控启用时一次完成 |
| §1.4 历史带图放行 | ✅（模型感知） | `_precheck_history`：含图历史时按「生效模型是否确认支持视觉」判定——支持则放行，不支持/未知 → `ImageHistoryUnavailable` |

### 7.2 新增准入语义（`_admit_images`，apps/chat/send_turn.py）

顺序：**形状/签名/大小校验**（`apps.chat.images.validate_images`）→ **生效
模型解析**（`build_llm_config()` → `inp.model` 覆盖，与执行端
`cfg.model = model` 同语义）→ **fail-closed 能力判定**
（`vision.model_supports_images` + catalog）→ 不通过即
`ImageNotSupportedError`（零 submit、零事件、零 attempt）。

### 7.3 回归

`tests/test_m3d_send_images.py` 9 例：payload 透传 / 无图零变化 / 发射带图 /
无图不发射 / 不支持模型准入拒绝且零副作用 / 畸形图拒绝 / vision 模型放行 /
含图历史放行 / 含图历史在非视觉模型下仍拒。

### 7.4 catalog 源冲突（新发现，D3 前置）

`model_catalog.get_info` 的取值优先级是 **用户配置 → 磁盘缓存(cached) →
bundled → fallback**，磁盘缓存压过 bundled 自策数据。实测：

| 模型 | source | supports_vision |
|---|---|---|
| minimax/MiniMax-M3.1-Flash | **cached** | **False**（但本地 TOML 明确声明 `input = ["text","image","video"]`） |
| moonshotai/kimi-k2.5 | bundled | True |
| openai/gpt-4o-mini | bundled | True |
| alibaba/qwen-plus | bundled | False |

含义：当前模型会被 gating 诚实拒绝（正确行为）；D3 真机验收有三条路——
刷缓存 / 设 `model_supports_vision` 覆盖 / 切 `kimi-k2.5` 或 `gpt-4o-mini`。
缓存压过 bundled 属系统性隐患，建议单独立项治理。

### 7.5 提交范围裁决（2026-12-02，用户裁定）

**整条链路原子提交**：入口侧（`apps/chat/send_turn.py`、
`interfaces/api/routers/chat.py`）依赖两个未跟踪模块
（`apps/chat/images.py`、`foundation/llm/vision.py`）与 15 个未提交的执行侧
文件；只提入口侧会造成「已受理但图片丢失」——D1 明令禁止的失败模式。
故 M3-D 全链路（校验器 + gating + 执行侧 + 投影 + 前端配置 + 回归）与
M3-C 的两处残留（`settings.py` 声明 `AGENTNODES_EDIT_BACKUP_TTL_DAYS`、
`builtin_tools/__init__.py` 注册 `RestoreFileTool`）一次原子提交。

### 7.6 M3-C 残留：HEAD 曾经是红的（2026-12-02 修复）

`edit_backups._prune` 读 `settings.get_int("AGENTNODES_EDIT_BACKUP_TTL_DAYS")`；
未声明的设置名返回 `None`（实测），`if ttl < 0` 抛 `TypeError` →
**已提交的 restore 路径在 HEAD 上必然失败**；同时 `RestoreFileTool` 未注册
（HEAD 工具数 19，工作树 20）。两处均为上次路径限定提交的疏漏，本次一并补齐。
