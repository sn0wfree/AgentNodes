"""ContextBuilder: build system + user messages for AgentLoop.

Responsibilities:
    - System prompt: role description + tool definitions + workspace state +
                     frozen PersistentMemory snapshot
    - Initial user message: task + <recalled-memories> block (auto-recall)
    - Token estimation (rough chars/4 heuristic)
    - Message formatting for OpenAI Chat Completions

Design notes:
    - Memory snapshot is captured ONCE at ContextBuilder construction (frozen).
      Subsequent memory writes do NOT affect this builder's snapshot.
    - find_relevant is invoked on every build_initial_messages() call (fresh).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentnodes.kernel.agent.prompt.governance import apply_governance_block
from agentnodes.kernel.agent.tools.core import ToolRegistry
from agentnodes.kernel.memory.persistent import PersistentMemory

if TYPE_CHECKING:
    from agentnodes.foundation.llm.config import LLMConfig

logger = logging.getLogger(__name__)

# Rough token estimator: ~4 chars per token for English; ~1.5 chars/token for Chinese.
CHARS_PER_TOKEN = 3.0


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    """Rough token count for messages list (shared impl).

    Args:
        messages: List of {"role": ..., "content": ..., ...} dicts.

    Returns:
        Estimated token count.
    """
    from agentnodes.foundation.utils.token_utils import estimate_tokens as _shared
    return _shared(messages)


class ContextBuilder:
    """Build prompts for AgentLoop.

    Typical usage:
        builder = ContextBuilder(
            config=cfg, registry=registry, memory=mem, workspace=ws,
        )
        system_prompt = builder.build_system_prompt()
        messages = builder.build_initial_messages("improve momentum_20_60")
        # ... loop ...
    """

    SYSTEM_PROMPT_HEADER = """你是任务执行助手，使用工具在 workspace 中完成目标。

工作区: {workspace}

可用工具:
{tool_list}

{memory_snapshot}

工作流程:
1. 读 workspace 当前状态
2. 分析任务所需信息
3. 用合适的工具产出改动（写入工具受路径白名单与 AST guard 保护）
4. 用相应工具执行/验证
5. 用 list_history 列历史对比
6. 用 git_diff 看改动
7. 总结结果

约束:
- 每次只做一个改动，独立验证
- 不要用 subprocess / 网络 / 写 workspace 外的文件
- 保持产出文件的既有格式

{user_section}"""

    def __init__(
        self,
        config: LLMConfig,
        registry: ToolRegistry,
        memory: PersistentMemory | None = None,
        workspace: Path | None = None,
        system_prompt: str | None = None,
        user_message_prefix: str | None = None,
    ):
        self.config = config
        self.registry = registry
        self.memory = memory
        self.workspace = workspace
        self._custom_system_prompt = system_prompt
        self._user_message_prefix = user_message_prefix
        # Snapshot memory ONCE at construction (frozen).
        self._memory_snapshot = memory.snapshot if memory else ""
        self._system_prompt_cache: str | None = None

    # ── Public API ───────────────────────────────

    def build_system_prompt(self) -> str:
        """Build the system prompt. Cached after first call."""
        if self._system_prompt_cache is not None:
            return self._system_prompt_cache

        if self._custom_system_prompt:
            prompt = self._custom_system_prompt
            prompt = prompt.replace("{tool_list}", self._format_tool_list())
            prompt = prompt.replace(
                "{workspace}",
                str(self.workspace) if self.workspace else "(unset)",
            )
        else:
            tool_list = self._format_tool_list()
            workspace_str = str(self.workspace) if self.workspace else "(unset)"

            prompt = self.SYSTEM_PROMPT_HEADER.format(
                workspace=workspace_str,
                tool_list=tool_list,
                memory_snapshot=self._format_memory_snapshot(),
                user_section="",
            )
        # 治理文档快照：在占位符展开之后、缓存之前追加；未启用时原样返回。
        injected = apply_governance_block(prompt, workspace=self.workspace)
        if injected is not None:
            prompt = injected
        self._system_prompt_cache = prompt
        return prompt

    def build_initial_messages(
        self,
        task: str,
        history: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Build initial message list: system + history + user (with recalled memories).

        Args:
            task: The user's task description.
            history: Optional list of prior conversation turns in OpenAI
                ``{"role": ..., "content": ...}`` format. Inserted between
                the system prompt and the current user message so the LLM
                has full conversation context.

        Returns:
            List of message dicts ready for OpenAI Chat Completions.
        """
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.build_system_prompt()},
        ]
        if history:
            messages.extend(history)
        full_task = task
        if self._user_message_prefix:
            full_task = self._user_message_prefix + "\n\n" + task
        user_msg = self._build_user_message(full_task)
        messages.append(user_msg)
        return messages

    def estimate_tokens(self, messages: list[dict[str, Any]]) -> int:
        """Estimate token count for the current messages (including system)."""
        return estimate_tokens(messages)

    # ── Internal helpers ──────────────────────────

    def _format_tool_list(self) -> str:
        """Format tool list for system prompt (paradigm v2 briefs).

        Each tool's registration-time brief is a single lightweight line
        (name, category, one-line purpose, required params, side effects);
        full details are fetched on demand via the tool_help tool.
        """
        try:
            tools = self.registry.all_tools()
        except AttributeError:
            # Legacy registry (e.g. test fakes) without all_tools()
            tools = []
        if not tools:
            definitions = self.registry.get_definitions()
            if not definitions:
                return "(no tools available)"
            lines = []
            for t in definitions:
                fn = t.get("function", {})
                lines.append(f"- {fn.get('name', '?')}: {fn.get('description', '')[:120]}")
            return "\n".join(lines)
        lines = []
        for tool in tools:
            if tool.brief:
                lines.append(tool.brief)
            else:
                lines.append(f"- {tool.name}: {tool.description[:120]}")
        return "\n".join(lines)

    def _format_memory_snapshot(self) -> str:
        """Format memory snapshot block."""
        if not self._memory_snapshot:
            return "## 记忆 (memory)\n(empty)"
        return f"## 记忆 (memory)\n{self._memory_snapshot}"

    def _build_user_message(self, task: str) -> dict[str, Any]:
        """Build user message with auto-recalled memories."""
        content = task
        recalled = self._recall_relevant(task)
        if recalled:
            content += "\n\n<recalled-memories>\n" + recalled + "\n</recalled-memories>"
        return {"role": "user", "content": content}

    def _recall_relevant(self, task: str, max_entries: int = 5) -> str:
        """Find relevant memories and format as text block.

        B4 Step 4-5: the cross-session branch was removed with the legacy
        session stack. ``session_manager`` was threaded through AgentLoop but
        no domain caller ever supplied one (measured: zero assembly points),
        so the branch was dead. PersistentMemory recall is unaffected.
        """
        lines: list[str] = []

        if self.memory:
            try:
                entries = self.memory.find_relevant(task)[:max_entries]
                for e in entries:
                    lines.append(f"- {e.title}: {e.description or '(no desc)'}")
            except Exception as exc:  # noqa: BLE001  记忆检索失败只 warning：本轮无回忆内容，不阻断上下文组装
                logger.warning("memory find_relevant failed: %s", exc)

        return "\n".join(lines[:max_entries])


__all__ = [
    "ContextBuilder",
    "estimate_tokens",
    "CHARS_PER_TOKEN",
]
