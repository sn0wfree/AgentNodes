# LLM 调用失败后的 provider 回退链（G-15）

Date: 2026-12-13
性质: 实施设计（能力差距补齐 · G15）
分支: `feat/auto-20261213-fallback-chain`（隔离工作树 `.worktrees/feat-auto-20261213-fallback-chain`）

## 1. 现状（实测）

- `src/agentnodes/foundation/llm/provider/fallback.py` 里的 `FallbackAdapter` **不是回退链**：
  它是「provider 名没注册时的兜底适配器」——只有 `default_base_url` / `default_model`
  这类身份属性，外加「检测到思考标签就 warn」的启发式。
  它不持有第二个 provider，不会在失败后改换端点。
- provider 层（`src/agentnodes/foundation/llm/provider/`）没有任何「调用失败后换 provider」的机制：
  每个 adapter 只描述**一个** provider 的协议差异（端点、鉴权头、请求体、响应体、流式事件）。
- 客户端 `src/agentnodes/foundation/llm/openai_client.py` 的四个入口
  （`chat` / `achat` / `stream` / `astream`）都是**单 provider 单配置**：
  重试（`max_retries`）只发生在**同一个 provider 内部**，重试耗尽后异常直接抛给调用方。
- 配置层 `src/agentnodes/foundation/llm/config.py` 的 `LLMConfig` 没有「备用 provider」这类字段，
  `llm.json` 的 `llm` 段也没有对应键。

结论：**能力缺口确实存在**——主 provider 挂掉时（限流 / 5xx / 网络抖动），调用方只能拿到异常，
没有任何「换一家接着跑」的能力，而本仓已经接了 Anthropic 原生 Messages API
与本地免 key 端点（`ollama` / `lmstudio`），具备跨协议回退的原料。

## 2. 目标

支持在既有配置体系里声明一条**回退链**：主 provider 调用失败（且失败属于「可回退」类）时，
自动退到链上下一个 provider；未配置回退链时**行为完全不变**。

## 3. 口径（本设计要定清的事）

### 3.1 哪些失败算「可回退」

**白名单**制：只有下列异常类可回退，其余一律**直接报错、不退回**。

| 异常类 | 语义 | 可回退 | 理由 |
|---|---|---|---|
| `httpx.TransportError`（含 `ConnectError` / `ReadError` / `RemoteProtocolError`） | 网络层失败 | ✅ | 连接断了 / 对方不可达，换一家有意义 |
| `LLMTimeoutError` | 请求超时 | ✅ | 慢不等于坏，换一家可能更快 |
| `LLMServerError` | 5xx | ✅ | 服务端故障，换一家通常能出结果 |
| `LLMRateLimitError` | 429 限流 | ✅ | 限流是**容量**问题，正是回退链的典型用途 |
| `LLMQuotaError` | 配额 / 计费耗尽 | ✅ | 同上：账号级容量耗尽，换 provider 是标准补救手段 |
| `LLMAuthError` | 401 / 403 鉴权失败 | ❌ | 密钥错 / 权限不足，换一家通常同样失败；退回只会把真实错误掩盖成「别的 provider 的错」 |
| `LLMConfigError` | 配置错误（缺 key / 缺模型） | ❌ | 配置问题不会因为换 provider 而消失 |
| `LLMMalformedResponseError` | 响应解析失败 | ❌ | 协议/实现层 bug，换 provider 大概率同样解析失败 |
| 其它 `LLMError`（如 400 之类未映射状态） | 其它 | ❌ | 白名单之外的默认是「不退回」，避免掩盖错误 |

判据按**异常语义类**而不是原始状态码：MiniMax 把 403 映射成 `LLMQuotaError`（配额）而不是
`LLMAuthError`（鉴权），所以「配额耗尽 → 回退」与「密钥错误 → 不回退」能同时成立。

### 3.2 未配置回退链时行为必须完全不变

- `LLMConfig.fallback_chain` 默认是**空元组**；为空时客户端**走原路径**，
  异常类型、异常消息、重试次数、HTTP 请求数、请求头/请求体全部与改造前逐字一致。
- 改造采用「**回退目标 = 另一个 client 实例**」的接法：主目标仍是当前 client，
  回退目标是同一 client 类、换成回退 provider 配置的实例。默认路径不进入这段逻辑。
- 验收：同一场景（同一 mock 响应序列）在「不配链」与「配链但链不触发」两种配置下，
  观测到的请求数、异常类型、异常消息完全相同（测试钉住）。

### 3.3 回退链的形态与上限

- 链长上限 **3**（含主 provider 之外最多 3 个备选？——**否**：上限 3 = **备选数量上限 3**，
  主 provider 不计入）。超出部分在**解析配置时截断并告警**，不允许静默丢弃。
- 链里允许**跨协议**：OpenAI 兼容 → Anthropic 原生 Messages API → 本地免 key 端点。
  每个回退目标带自己的 adapter（协议差异由 adapter 承担），响应统一归一化成 OpenAI 形状，
  调用方看到的返回结构不变。
- 回退**只换 provider / 模型 / 端点 / 密钥**：prompt、工具定义、采样参数原样重发。

### 3.4 配置形态与落点（复用既有配置体系，不另造加载方式）

落点：`~/.agentnodes/llm.json` 的 `llm` 段，或任一 `profiles.<name>`（profile 级覆盖 base 级，
与既有合并口径一致）。读取路径仍然是既有 bridge（`AGENTNODES_LLM_CONFIG` 单文件覆盖 →
`config.yaml` → `llm.json` 路径链），不新增文件、不新增加载器。

```json
{
  "llm": {
    "provider": "openai",
    "model": "gpt-4o-mini",
    "api_key": "env:OPENAI_API_KEY",
    "fallback_chain": [
      "ollama",
      {
        "provider": "anthropic",
        "model": "claude-sonnet-4-6",
        "api_key": "env:ANTHROPIC_API_KEY"
      },
      {
        "provider": "deepseek",
        "model": "deepseek-chat",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "env:DEEPSEEK_API_KEY"
      }
    ]
  }
}
```

条目两种写法：

| 写法 | 含义 |
|---|---|
| 字符串 `"ollama"` | 只给 provider 名：端点 / 模型取 provider registry 默认值，密钥继承主配置 |
| 对象 `{"provider": ..., "model": ..., "base_url": ..., "api_key": ...}` | 逐项覆盖；`api_key` 支持 `env:VAR` 引用（与 R-006 一致，密钥不内联明文） |

未在条目里给 `api_key` 时：先取主配置的 key；该 provider 若 `requires_api_key()` 为真而 key 为空，
则这一跳按**不可回退的配置错误**失败（`LLMConfigError`），链中止。

### 3.5 可观测

- **日志（主口径）**：每次回退一条 `WARNING`，含：失败方 provider / 模型 / **端点**、
  失败原因（异常类型 + 消息）、退到的 provider / 模型 / **端点**、第几次 / 共几次。
  **端点必须带上——端点才是身份**：同一个 provider 名可以配不同端点
  （OpenRouter / 自建网关），只报 provider 名排障时定位不到是哪条线。
  foundation 层不依赖 kernel 事件总线，日志是唯一真源。
- **异常**：链上全部备选都失败时抛 `LLMFallbackExhaustedError`，携带 `attempts` 列表
  （每次尝试的 provider / 模型 / 错误类型 / 错误消息），`__cause__` 指向最后一次原始异常。
- **不可回退错误**：原样抛出（不改类型、不改消息、不包壳），保证「鉴权失败」这类问题不被掩盖。

## 4. 改动面

| 文件 | 改动 |
|---|---|
| `src/agentnodes/foundation/llm/config.py` | 新增 `FallbackSpec` + `LLMConfig.fallback_chain` 字段 + 解析（list → tuple[FallbackSpec]）+ 掩码 |
| `src/agentnodes/foundation/llm/provider/fallback_chain.py`（新） | 回退目标解析（registry 默认值落地）、错误分类、尝试记录、链长上限 |
| `src/agentnodes/foundation/llm/errors.py` | 新增 `LLMFallbackExhaustedError` |
| `src/agentnodes/foundation/llm/openai_client.py` | 四个入口的回退循环（默认路径不变） |
| `src/agentnodes/foundation/llm/__init__.py` | 导出新错误类型 |
| `tests/test_llm_fallback_chain.py`（新） | 验收标准逐条钉住 |
| `docs/guides/llm-provider-setup.md` | 用户侧配置说明 |

**不扩内置工具表**；不动 provider registry 的既有语义；不新增配置文件或配置加载方式。

## 5. 明确不做（本批边界）

1. 不做**健康度探测 / 熔断器 / 权重 / 粘性会话 / 并行竞速**（bedrock 选最快）——回退是**串行**的。
2. 不做**跨 provider 的会话状态迁移**：回退重发的是**同一份** prompt 与工具定义，
   已经产生的思考 / 工具调用累积不迁移（工具调用中途失败时回退 = 重跑整轮）。
3. 不改单 provider 内部的**重试语义**：仍然是 `max_retries` 次重试，回退发生在重试耗尽之后。
4. 不做**无限链**：链长硬上限 3。
5. 不改默认路径（未配链）下的任何既有语义。

## 6. 验收标准 → 测试映射

| 验收标准 | 测试 |
|---|---|
| 未配置回退链时行为完全不变 | `test_no_chain_*`（默认路径请求数 / 异常类型 / 异常消息 / 请求体逐字比对） |
| 配置后主 provider 失败自动退到下一个并成功返回 | `test_fallback_on_server_error` / `test_fallback_on_network_error` / `test_fallback_on_rate_limit` / `test_fallback_on_timeout` / `test_async_fallback` / `test_stream_fallback_before_first_chunk` |
| 可回退与不可回退区分正确 | `test_auth_error_is_not_fallbackable`（401 不退）、`test_config_error_is_not_fallbackable`、`test_bad_request_is_not_fallbackable` |
| 回退次数与退到的 provider 可见 | `test_fallback_is_logged`（caplog 断言 provider 名 / 端点 / 次数 / 原始原因）、`test_exhausted_error_carries_attempts` |
| 跨协议可回退 | `test_fallback_across_protocol_to_anthropic`（端点 `/v1/messages` + `x-api-key` + block 形状请求体） |
| 链长上限 3 | `test_chain_length_capped_at_three` / `test_cap_logs_warning` |

测试文件：`tests/test_llm_fallback_chain.py`（32 条）。

## 7. 已实施记录（实测，2026-12-13）

| 项 | 实测 |
|---|---|
| 落点 | `feat/auto-20261213-fallback-chain`（隔离工作树 `.worktrees/feat-auto-20261213-fallback-chain`），基于 `refactor/session-lifecycle-kernel` tip `e5154089` |
| 新增测试 | `tests/test_llm_fallback_chain.py` **32 条**（全部绿） |
| 全量 pytest | **10322 passed / 190 skipped / 13 xfailed / 0 failed**（基线 `e5154089` 同口径为 10290 passed；差额 = 本批新增 32 条） |
| 既有 LLM 测试面 | `test_llm_client / config / profiles / retry / retry_logic / quantnodes_bridge / wallclock / max_tokens_auto / parser_edge_cases / request_event / node` 共 **325 passed / 2 skipped**（无回归） |
| batch_gate | **ALL GREEN**（19/19 步全绿；`[cov]` 因无 coverage 日志记 SKIP，非失败） |
| ruff | `ruff check src scripts/arch` → **All checks passed** |
| 体量数字 | `check_framework_numbers.py --write` 回写：L4 76 → **77 文件 / 14,411 → 15,210 行**；总计 491 → **492 文件 / 109,734 → 110,533 行**；`--strict` 复核绿 |
| file:line 引用 | 本次改动位移了 4 处引用（config.py 的 219 / 478 / 423 行、openai_client.py 的 283 行）→ 已按新位置同步（262 / 543 / 774 / 290），`check_doc_code_refs.py` 绿 |

### 7.1 实测中发现的既有脆弱性（与本次改动无关，但必须记在案）

**`tests/test_goal_workflow_v051.py::TestCmdWorkflows::test_path_subcommand` 在
「工作树路径 > 120 字符」时必红。**

- 机理：CLI 用 Rich 控制台打印 preset 路径，`console.export_text()` 拿到的是**折行后**
  的文本（宽度 120 处插入换行）→ `Path(out).exists()` 断言失败。
- 证据：**基线提交 `e5154089`（不含本次任何改动）在长路径工作树下同样红**，
  同一提交在短路径工作树下绿；本次分支在短路径工作树下也绿。
  （长路径 = 131 字符，红；短路径 = 101 字符，绿。）
- 结论：**既有测试脆弱性**，不是本次改动引入；本次分支代码本身在该测试上无回归。
- 未修（超出本批范围，且属于别的会话的待办面）：修法应是断言前 `Path(out.replace(chr(10), ""))`
  或改 CLI 打印宽度无关的路径——留待独立批次。

## 8. 回滚方式

- 代码回滚：revert 本分支提交即可；`fallback_chain` 是可选字段，不配置即回到原行为。
- 配置回滚：删掉 `llm.json` 里的 `fallback_chain` 键即可，无需改代码。
