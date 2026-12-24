# 入口 import 冷启动优化（2026-12-24）

> 性质：实施设计（性能 P1，承接结构评估报告 §1.2）。

## 1. 现状实测（基线：origin/main `ebadcd81`，本机 Python 3.13，新进程最优 2 次）

| 入口 / 模块 | import 耗时 |
|---|---:|
| `agentnodes`（空包） | 28.2 ms |
| `agentnodes.foundation.llm` | 420.7 ms |
| `agentnodes.kernel.agent.loop.core` | 495.9 ms |
| `agentnodes.kernel.session.service` | 389.4 ms |
| `agentnodes.kernel.agent.context.core` | 316.8 ms |
| `agentnodes.kernel.agent.factory.chat_loop` | 389.4 ms |
| `agentnodes.interfaces.cli` | 431.7 ms |
| `agentnodes.interfaces.cli.__main__`（console 入口） | 831.3 ms |
| `agentnodes.interfaces.api.app` | 453.9 ms（fastapi/pydantic 等第三方 ~250 ms） |

归因（`-X importtime` + 逐模块复测 + import hook 调用栈）：

- 关键放大器：`httpx 0.28.1` 的 `__init__` 会连带加载 `click` / `rich` / `pygments` / `email`，
  单独 `import httpx` 在本机约 190–250 ms。
- `foundation/llm/__init__.py` 顶层 `from ...openai_client import OpenAICompatClient` → 导入
  `httpx`。而且任何子模块（`llm.config` / `llm.parser` / `llm.quantnodes_bridge`）都会先执行
  包的 `__init__`，于是内核多处 `from agentnodes.foundation.llm import LLMConfig` 都在为 httpx 付费。
- `kernel/agent/loop/core.py:39` 顶层导入 `LLMConfig, LLMResponse, OpenAICompatClient, ToolCall`
  （其中仅 `OpenAICompatClient` 在 `_init_tools_and_controls` 运行期构造；其余只做注解）。
  `kernel/session/service.py:25`、`kernel/agent/context/core.py:22` 顶层 `LLMConfig` 只做注解。
- CLI：`interfaces/cli/__init__.py` 顶层 `import yaml`（仅 `cmd_status`/`cmd_reproduce` 用）；
  `commands/__init__.py` 顶层 re-export `help/show/slash_*`（顶层 `from rich... import`）；
  `interfaces/cli/__main__.py:38-40` 顶层导入 `cli.main`、`interactive.main`、`tui.app.ResearchApp`，
  导致任何子命令（`agentnodes status` 等）都拉起 Textual / rich / interactive。

## 2. 方案取舍

| 方案 | 结论 |
|---|---|
| A. 换/降级 httpx 依赖 | 不做：依赖面大，且 `httpx.__init__` 拉 click/rich 是上游行为 |
| B. `foundation.llm.__init__` 对 `OpenAICompatClient` 做 PEP 562 懒导出 | 采纳 |
| C. 热模块去掉运行期不需要的顶层 llm 导入（注解移 TYPE_CHECKING） | 采纳 |
| D. CLI：`__main__` 懒解析入口三符号、`commands/__init__` 改懒 re-export、`yaml` 移入函数 | 采纳 |
| E. API app 懒加载 router/fastapi | 不做：app 构造需要全部路由；agentnodes 自身只占 ~30 ms |

### 2.1 改动清单（行为不变，import 路径全部保留）

- `foundation/llm/__init__.py`：只保留 `LLMConfig` / errors / parser 的 eager 导入；
  `OpenAICompatClient` 改 `__getattr__` 懒加载并缓存到 globals；`TYPE_CHECKING` 导入保留类型。
- `kernel/agent/loop/core.py`：`LLMConfig/LLMResponse/ToolCall` 移入 `TYPE_CHECKING`；
  `OpenAICompatClient` 移入 `_init_tools_and_controls` 函数内局部 import。
- `kernel/session/service.py`：顶层 `LLMConfig` 移入 `TYPE_CHECKING`（运行期已有函数内 `LLMConfig.load()`）；
  `kernel/agent/context/core.py`：同样把仅注解用的 `LLMConfig` 移入 `TYPE_CHECKING`。
- `interfaces/cli/commands/__init__.py`：改 `__getattr__` 懒 re-export（`_LAZY_EXPORTS` 映射），
  `__all__` 不变；`TYPE_CHECKING` 保留静态导入。
- `interfaces/cli/__main__.py`：顶层三符号改为模块 `__getattr__` 懒解析 + `_resolve(name)` 取值
  （`mock.patch.object(entry, ...)` 仍可覆盖：patch 写入 globals 后 `_resolve` 返回补丁值）。
- `interfaces/cli/__init__.py`：`import yaml` 移入 `cmd_status` / `cmd_reproduce` 函数体。

### 2.2 明确不做 / 风险

- 不改 `httpx` 版本与调用方式；不改 `interfaces/__init__.py` 的 `gateway_wiring` 自注册时机；
- 不改 `api.app`（其瓶颈为 fastapi/pydantic/opentelemetry 第三方 import）；
- 保留所有旧 import 形态（`from agentnodes.foundation.llm import OpenAICompatClient`、
  `from agentnodes.interfaces.cli.commands import render_help_table`、
  `from agentnodes.interfaces.cli.__main__ import ResearchApp` 等）经 `__getattr__` 可用；
- 风险：monkeypatch 打在旧模块命名空间时仍生效（懒加载缓存进 module globals）；
  `from ... import *` 仍按 `__all__` 触发全部加载（不常见）。

## 3. 验证

- 新增 `tests/test_import_cold_start.py`（子进程 fresh import 断言）：
  `foundation.llm` / `kernel.session.service` / `kernel.agent.loop.core` / `kernel.agent.context.core`
  不加载 `httpx`/`rich`；`interfaces.cli` 不加载 `httpx`/`rich`/`yaml`；`interfaces.cli.__main__` 不加载
  `httpx`/`rich`/`textual`/`yaml`；懒导出符号仍可按旧路径导入并可用。
- 新增 `scripts/dev/bench_import_cold_start.py`：对每个入口新进程测 2 次取最优，打印耗时与
  是否加载重模块（httpx/rich/textual/yaml），供 PR 前后对照。
- 回归：CLI 相关测试（test_cli_entry_dispatch / test_cli_llm_flags / test_cli_session_* /
  test_cli_commands 等）、loop/session/context 相关测试、ruff、pyright 基线 219（不新增）。

## 4. 实测结果（回填，2026-12-24）

### 4.1 改动落地

- `foundation/llm/__init__.py`：`OpenAICompatClient` 改 PEP 562 `__getattr__` 懒导出（首次访问
  才 import `openai_client` → `httpx`），`LLMConfig` / errors / parser 保持 eager；
  `TYPE_CHECKING` 保留静态符号。
- `kernel/agent/loop/core.py`：`LLMConfig/LLMResponse/ToolCall` 移入 `TYPE_CHECKING`；
  `OpenAICompatClient` 移入 `_init_tools_and_controls` 局部 import。
- `kernel/session/service.py` / `kernel/agent/context/core.py`：仅注解的 `LLMConfig` 移入 `TYPE_CHECKING`。
- `interfaces/cli/commands/__init__.py`：`__getattr__` 懒 re-export（`_LAZY_EXPORTS` 21 项，`__all__` 不变；
  `TYPE_CHECKING` 保留静态导入）。
- `interfaces/cli/__main__.py`：`_cli_main` / `_interactive_main` / `ResearchApp` 改模块 `__getattr__`
  懒解析 + `_resolve(name)` 取值（`mock.patch.object(entry, ...)` 仍生效，测试已覆盖）。
- `interfaces/cli/__init__.py`：`import yaml` 移入 `cmd_status` / `cmd_reproduce`。
- 新增 `tests/test_import_cold_start.py`（11 用例）与 `scripts/dev/bench_import_cold_start.py`。

### 4.2 冷启动基准前后对照（本机 Python 3.13，新进程最优 2 次，同法测量）

| 入口 / 模块 | 改动前 | 改动后 | 备注 |
|---|---:|---:|---|
| `agentnodes`（空包） | 28.2 ms | 7.5 ms | — |
| `agentnodes.foundation.llm` | 420.7 ms | 58.5 ms | 7.2× |
| `agentnodes.kernel.agent.context.core` | 316.8 ms | 67.9 ms | 4.7× |
| `agentnodes.kernel.session.service` | 389.4 ms | 148.3 ms | 2.6× |
| `agentnodes.kernel.agent.loop.core` | 495.9 ms | 167.4 ms | 3.0× |
| `agentnodes.kernel.agent.factory.chat_loop` | 389.4 ms | 171.5 ms | 2.3× |
| `agentnodes.interfaces.cli` | 431.7 ms | 98.5 ms | 4.4× |
| `agentnodes.interfaces.cli.__main__`（console 入口） | 831.3 ms | 99.5 ms | 8.4× |
| `agentnodes.interfaces.api.app` | 453.9 ms | 332.0 ms | 主要剩 fastapi/pydantic 第三方；本项未改 app |

重模块加载集（`scripts/dev/bench_import_cold_start.py` 输出）：改动后所有入口的
`httpx/rich/yaml/textual/click/pygments` 均为 `-`（零加载）；参考基线 `import httpx` 176.3 ms
（连带 click/pygments/rich）、`import textual.app` 248.2 ms（连带 rich/textual）、`rich.console` 47.5 ms。

### 4.3 验证（本地）

- 新增 `tests/test_import_cold_start.py` 11 passed：8 个入口 fresh import 不加载重模块；
  旧 import 路径（`from agentnodes.foundation.llm import OpenAICompatClient`、
  `from agentnodes.interfaces.cli.commands import render_help_table, cmd_show`、
  `from agentnodes.interfaces.cli.__main__ import ResearchApp, _cli_main, _interactive_main`）
  仍解析且访问时才加载重依赖；`__getattr__` 属性访问/callable；宽松时间预算（best-of-2：
  `foundation.llm` < 250ms、`context.core` < 300ms、`session.service`/`loop.core`/`cli.__main__` < 350ms）。
- 回归：CLI 43 文件 + loop/session/llm 相关 126 文件，**2,211 passed, 26 skipped, 2 xfailed**；
  `test_cli_entry_dispatch.py`（`mock.patch.object(entry, ResearchApp/... )`）通过。
- ruff（全部改动文件 + 新测试/脚本）：干净；pyright errors=219（基线 219，Δ0）；collect 锚 11,072 → 11,083。
- 兼容性核对：全仓既有具名 import 仍可解析；仅 `from pkg import <submodule>` 形态（如
  `from ...commands import merged` / `from ...llm import model_hub`）由 Python 子模块导入机制照常工作，非回归。

### 4.4 风险与明确不做

- `__getattr__` 懒导出对 `from ... import *` 会按 `__all__` 全量加载（罕见；行为等价）。
- monkeypatch 打在旧模块命名空间仍生效：懒加载结果缓存进 module globals；`cli.__main__` 的
  `_resolve` 保证 `mock.patch.object` 覆盖优先。
- 明确不做：不动 httpx 依赖版本（`httpx.__init__` 拉 click/rich 是上游行为）；不动 `interfaces/__init__.py`
  的 `gateway_wiring` 自注册时机（~70ms，本次未改）；不动 `api.app` 的 fastapi/pydantic 第三方加载。
