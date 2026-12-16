"""阶段 5 批② 的模型替身：只换「模型」，不换被检验的代码路径。

**为什么必须这样替**（设计 §2.10 / §5.3 批②）：既有 ``tests/test_subagent_tool.py``
把 ``AgentExecutor.execute`` 整个 patch 掉了 —— 于是「子 agent 拿到什么工具」这条
路径从来没被真跑过，D-b（空 registry）藏了整整一版。本模块只替换
``OpenAICompatClient`` 的四个入口（chat/achat/stream/astream），委托链
（``SubAgentTool.execute`` → ``AgentExecutor.execute`` → ``_exec_llm`` →
``AgentLoop`` → registry 解析 → 工具执行）保持真实，且**不联网、不要密钥**。

父 / 子 agent 用「请求里有没有 task 工具」区分：父 agent 的工具面含 task，
子 agent 的没有（D-b 修复后这叫「父集减 task」）。
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from agentnodes.foundation.llm import LLMResponse, ToolCall
from agentnodes.foundation.llm.openai_client import OpenAICompatClient
from agentnodes.foundation.llm.parser import StreamChunk


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """跑一条 git（测试仓库是临时的，失败即报错）。"""
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True,
    )


def make_repo(root: Path) -> Path:
    """建一个真实 git 仓库（isolation=worktree 的前提）。"""
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tester")
    # 与生产仓库一致：.agentnodes/ 整体被忽略（lease / 变更集 / 备份都在这）
    (root / ".gitignore").write_text(".agentnodes/\n", encoding="utf-8")
    (root / "strategies").mkdir()
    (root / "strategies" / "seed.txt").write_text("seed-content\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "seed")
    return root


def branch_of(text: str) -> str:
    """从请求体里认分支（测试用 task 文本里带「分支A」/「分支B」）。"""
    if "分支A" in text:
        return "A"
    if "分支B" in text:
        return "B"
    return "S"


def _last_tool_text(messages_text: str) -> str:
    """从「请求体 JSON 文本」里捞最后一条工具结果的片段（测试用回声）。

    子 agent 的第二次调用会把上一轮 read 的结果塞进 messages；只要片段里出现
    ``from-A`` / ``from-B``，就能证明它读到的正是**自己**那份内容。
    """
    marker = "from-"
    idx = messages_text.rfind(marker)
    if idx < 0:
        return "no-echo"
    return messages_text[idx: idx + len(marker) + 1]


class ScriptedModel:
    """父 / 子共用的脚本化模型。

    * 父 agent：第一次调用返回 ``task_calls``，之后返回文本收尾；
    * 子 agent：第一次调用按 ``child_action`` 发 read / write 工具调用，之后收尾；
    * ``barrier``：子 agent 的第一次调用先在此集合 —— 串行执行会超时（从而
      让「真的并行」可判定，而不是靠耗时猜）；
    * ``boom_branch``：让某一支在模型层直接抛错（验证失败支不连坐）。
    """

    def __init__(self) -> None:
        self.task_calls: list[ToolCall] = []
        self.child_action = "read"
        self.boom_branch: str | None = None
        self.barrier: threading.Barrier | None = None
        self.seen: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._parent_calls = 0
        self._child_calls: dict[str, int] = {}
        # 并发探针：子 agent 第一次模型调用期间同时进入的支数（串行 ⇒ 恒为 1）
        self._current = 0
        self.max_concurrency = 0
        self.hold_s = 0.0

    # ── 入口 ──
    def reply(self, kind: str, messages: list[dict], kwargs: dict) -> LLMResponse:
        names = [
            t.get("function", {}).get("name")
            for t in (kwargs.get("tools") or [])
        ]
        with self._lock:
            self.seen.append({"kind": kind, "tools": names})
        text = json.dumps(messages, ensure_ascii=False)
        if "task" in names:
            return self._parent()
        return self._child(text)

    def _parent(self) -> LLMResponse:
        with self._lock:
            self._parent_calls += 1
            n = self._parent_calls
        if n == 1 and self.task_calls:
            return LLMResponse(content="", tool_calls=list(self.task_calls),
                               finish_reason="tool_calls")
        return LLMResponse(content="parent done", tool_calls=[],
                           finish_reason="stop")

    def _child(self, text: str) -> LLMResponse:
        with self._lock:
            self._current += 1
            self.max_concurrency = max(self.max_concurrency, self._current)
        try:
            branch = branch_of(text)
            with self._lock:
                count = self._child_calls.get(branch, 0) + 1
                self._child_calls[branch] = count
            if branch == self.boom_branch:
                raise RuntimeError(f"child boom {branch}")
            if count == 1 and self.hold_s:
                # 让「同时进入」可被观测：串行执行时永远不会 >1
                time.sleep(self.hold_s)
            if count == 1 and self.barrier is not None:
                self.barrier.wait(timeout=10)
            if count == 1:
                return LLMResponse(content="", tool_calls=[self._first_tool(branch)],
                                   finish_reason="tool_calls")
            if self.child_action == "write" and count == 2:
                # 回读自己刚写的文件：用来证明「两支各写各的 lease，内容没被盖掉」
                return LLMResponse(
                    content="",
                    tool_calls=[ToolCall(
                        id=f"r2-{branch}", name="read",
                        arguments={"path": "strategies/out.txt"},
                    )],
                    finish_reason="tool_calls",
                )
            return LLMResponse(content=f"完成-{branch}|{_last_tool_text(text)}",
                               tool_calls=[], finish_reason="stop")

        finally:
            with self._lock:
                self._current -= 1
    def _first_tool(self, branch: str) -> ToolCall:
        if self.child_action == "write":
            return ToolCall(
                id=f"w-{branch}", name="write",
                arguments={"path": "strategies/out.txt", "content": f"from-{branch}"},
            )
        return ToolCall(
            id=f"r-{branch}", name="read",
            arguments={"path": "strategies/seed.txt"},
        )


def install_model(monkeypatch: Any, model: ScriptedModel) -> None:
    """把模型替身挂到 ``OpenAICompatClient`` 的四个入口（类级，子 agent 共用）。"""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-delegation")
    # 别读到本机真实 LLM 配置（provider 可能是 anthropic 等）；不存在的路径即回默认
    monkeypatch.setenv(
        "AGENTNODES_LLM_CONFIG", str(Path("no-such-llm-config-for-tests.json")),
    )

    def chat(self, messages, **kwargs):
        return model.reply("chat", messages, kwargs)

    async def achat(self, messages, **kwargs):
        return model.reply("achat", messages, kwargs)

    def _chunks(resp: LLMResponse):
        if resp.tool_calls:
            for i, tc in enumerate(resp.tool_calls):
                yield StreamChunk(delta_tool_calls=[{
                    "index": i,
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments),
                    },
                }], finish_reason=resp.finish_reason)
            return
        yield StreamChunk(delta_content=resp.content,
                          finish_reason=resp.finish_reason)

    def stream(self, messages, **kwargs):
        yield from _chunks(model.reply("stream", messages, kwargs))

    async def astream(self, messages, **kwargs):
        for chunk in _chunks(model.reply("astream", messages, kwargs)):
            yield chunk

    for name, fn in (("chat", chat), ("achat", achat),
                     ("stream", stream), ("astream", astream)):
        monkeypatch.setattr(OpenAICompatClient, name, fn)


def task_payloads(result: Any) -> dict[str, dict]:
    """按 tool_call_id 取回 task 的返回 JSON（顺序无关）。"""
    out: dict[str, dict] = {}
    for msg in getattr(result, "messages", []) or []:
        if msg.get("role") != "tool":
            continue
        try:
            out[str(msg.get("tool_call_id"))] = json.loads(msg.get("content") or "")
        except (TypeError, ValueError):
            continue
    return out


def task_payloads_from_events(events: Any) -> dict[str, dict]:
    """按 call_id 取回 task 的返回 JSON（读 ``tool_result`` 事件，不做历史压缩）。

    为什么不读 ``result.messages``：``_append_tool_results`` 之后会走历史裁剪
    （``render_history_output``），长 payload 会被截断 —— 截断后的 JSON 解析不出来，
    断言就会「少一支」而不是「这支错了」。事件里的 ``result`` 是完整原文。
    """
    out: dict[str, dict] = {}
    for event_type, data in events:
        if event_type != "tool_result" or (data or {}).get("tool") != "task":
            continue
        try:
            parsed = json.loads((data or {}).get("result") or "")
        except (TypeError, ValueError):
            continue
        key = (data or {}).get("id") or (data or {}).get("call_id")
        out[str(key)] = parsed
    return out

__all__ = [
    "ScriptedModel",
    "branch_of",
    "git",
    "install_model",
    "make_repo",
    "task_payloads",
    "task_payloads_from_events",
]
