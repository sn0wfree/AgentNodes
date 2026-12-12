"""Anthropic Messages API ↔ OpenAI Chat Completions 形状的翻译层。

**为什么单独一个模块**：Anthropic 的协议与 OpenAI 兼容协议在
**端点 / 鉴权头 / 请求体 / 响应体 / 流式事件**五个层面都不同，
不是“加个 header、加个字段”能盖住的差异（判据见 ``provider/base.py``
的协议钩子一节）。框架内部统一用 OpenAI 形状（``parser.py`` 只认这个
形状），所以把协议差异全部收敛在本模块翻译，adapter 只负责声明
“用哪个协议”。

**协议事实源**：Anthropic 官方 SDK 的类型定义
（``anthropic-sdk-python`` 的 ``message_create_params.py``）。

翻译必须守住的四条规则：

1. ``system`` 是**顶层参数**，不在 ``messages`` 里；
2. ``max_tokens`` **必填**（OpenAI 可以不填）；
3. 工具用 ``input_schema``（不是 ``parameters``）；
4. 工具结果是挂在 **user** 消息上的 ``tool_result`` content block
   （Anthropic 没有 OpenAI 的 ``role: "tool"``）。
"""

from __future__ import annotations

import json
from typing import Any

__all__ = [
    "ANTHROPIC_VERSION",
    "convert_messages",
    "convert_payload",
    "convert_response",
    "convert_stream_event",
]

#: Anthropic API 版本头（Messages API 的必需头）。
ANTHROPIC_VERSION = "2023-06-01"

#: Anthropic ``stop_reason`` → OpenAI ``finish_reason``。
_STOP_REASON_MAP = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
    "pause_turn": "stop",
}


def _as_text(content: Any) -> str:
    """把 OpenAI 的 content（str 或 content blocks 列表）压成纯文本。

    **已知限制**：多模态 content 里的图片块会被丢弃——框架内部目前只发
    文本；图片透传需要额外的协议转换（Anthropic 的 image source 结构
    与 OpenAI 的 ``image_url`` 不是一回事）。
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return str(content)


def _parse_arguments(raw: Any) -> dict[str, Any]:
    """OpenAI 的工具参数（JSON 字符串）→ Anthropic 的 ``input`` 对象。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def convert_messages(
    messages: list[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    """OpenAI messages → ``(system 文本, Anthropic messages)``。

    同角色的相邻消息会合并——Anthropic 要求 user / assistant 交替
    （官方 SDK 的 ``message_create_params`` 也是这么合并的）。
    """
    system_parts: list[str] = []
    roles: list[str] = []
    blocks: list[list[dict[str, Any]]] = []

    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user")
        content = msg.get("content")

        if role in ("system", "developer"):
            text = _as_text(content)
            if text.strip():
                system_parts.append(text)
            continue

        if role == "tool":
            # Anthropic 没有 role="tool"——工具结果是 user 消息里的
            # tool_result content block。
            item: list[dict[str, Any]] = [
                {
                    "type": "tool_result",
                    "tool_use_id": str(msg.get("tool_call_id") or ""),
                    "content": _as_text(content),
                },
            ]
            role = "user"
        elif role == "assistant":
            item = []
            text = _as_text(content)
            if text:
                item.append({"type": "text", "text": text})
            for call in msg.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                fn = call.get("function") or {}
                item.append(
                    {
                        "type": "tool_use",
                        "id": str(call.get("id") or ""),
                        "name": str(fn.get("name") or ""),
                        "input": _parse_arguments(fn.get("arguments")),
                    }
                )
            if not item:
                continue
        else:
            text = _as_text(content)
            if not text:
                continue
            item = [{"type": "text", "text": text}]

        if roles and roles[-1] == role:
            blocks[-1].extend(item)
        else:
            roles.append(role)
            blocks.append(item)

    system = "\n\n".join(system_parts)
    out = [{"role": r, "content": b} for r, b in zip(roles, blocks)]
    return system, out


def _convert_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """OpenAI tool → Anthropic tool（``parameters`` → ``input_schema``）。"""
    fn = tool.get("function")
    if not isinstance(fn, dict):
        fn = tool
    schema = fn.get("parameters")
    out: dict[str, Any] = {
        "name": str(fn.get("name") or ""),
        "input_schema": schema if isinstance(schema, dict) else {"type": "object", "properties": {}},
    }
    description = fn.get("description")
    if description:
        out["description"] = str(description)
    return out


def _convert_tool_choice(choice: Any) -> dict[str, Any] | None:
    """OpenAI tool_choice → Anthropic tool_choice。"""
    if isinstance(choice, str):
        if choice == "required":
            return {"type": "any"}
        if choice == "none":
            return {"type": "none"}
        return {"type": "auto"}
    if isinstance(choice, dict):
        ctype = choice.get("type")
        if ctype == "function":
            fn = choice.get("function")
            name = fn.get("name") if isinstance(fn, dict) else None
            return {"type": "tool", "name": str(name)} if name else {"type": "auto"}
        if ctype in ("auto", "any", "tool", "none"):
            out: dict[str, Any] = {"type": ctype}
            if choice.get("name"):
                out["name"] = str(choice["name"])
            return out
    return None


def convert_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """OpenAI 形状的请求体 → Anthropic Messages 请求体。

    **只搬运 Anthropic 认识的字段**——Messages API 是严格 schema，
    多余字段（``frequency_penalty`` / ``presence_penalty`` / ``seed`` /
    ``parallel_tool_calls`` …）会直接 400。
    """
    out: dict[str, Any] = {}

    model = payload.get("model")
    if model:
        out["model"] = str(model)

    # max_tokens 在 Anthropic 是必填项。
    max_tokens = payload.get("max_tokens")
    if isinstance(max_tokens, int) and max_tokens > 0:
        out["max_tokens"] = max_tokens

    system, messages = convert_messages(payload.get("messages") or [])
    if messages:
        out["messages"] = messages
    if system:
        out["system"] = system

    for key in ("temperature", "top_p"):
        value = payload.get(key)
        if value is not None:
            out[key] = value

    stop = payload.get("stop")
    if stop:
        out["stop_sequences"] = [stop] if isinstance(stop, str) else [str(s) for s in stop]

    tools = payload.get("tools")
    if tools:
        converted = [_convert_tool(t) for t in tools if isinstance(t, dict)]
        if converted:
            out["tools"] = converted

    choice = _convert_tool_choice(payload.get("tool_choice"))
    if choice:
        out["tool_choice"] = choice

    return out


def _convert_usage(raw_usage: Any) -> dict[str, int]:
    """Anthropic usage（input/output tokens）→ OpenAI usage 字段名。"""
    if not isinstance(raw_usage, dict):
        return {}
    usage: dict[str, int] = {}
    prompt = raw_usage.get("input_tokens")
    completion = raw_usage.get("output_tokens")
    if isinstance(prompt, (int, float)):
        usage["prompt_tokens"] = int(prompt)
    if isinstance(completion, (int, float)):
        usage["completion_tokens"] = int(completion)
    if usage:
        usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
    return usage


def convert_response(raw: dict[str, Any]) -> dict[str, Any]:
    """Anthropic Messages 响应 → OpenAI Chat Completions 形状。"""
    if not isinstance(raw, dict):
        return raw
    if "choices" in raw:
        # 已是 OpenAI 形状（框架内部会把累积结果再解析一次）→ 原样返回。
        return raw

    text_parts: list[str] = []
    thinking_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []

    for block in raw.get("content") or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_parts.append(str(block.get("text") or ""))
        elif btype == "thinking":
            thinking_parts.append(str(block.get("thinking") or ""))
        elif btype == "tool_use":
            tool_calls.append(
                {
                    "id": str(block.get("id") or ""),
                    "type": "function",
                    "function": {
                        "name": str(block.get("name") or ""),
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                }
            )

    message: dict[str, Any] = {"role": "assistant", "content": "".join(text_parts)}
    if thinking_parts:
        message["reasoning_content"] = "".join(thinking_parts)
    if tool_calls:
        message["tool_calls"] = tool_calls

    finish = _STOP_REASON_MAP.get(str(raw.get("stop_reason") or ""), "stop")
    return {
        "id": str(raw.get("id") or ""),
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": _convert_usage(raw.get("usage")),
    }


def _update_usage(usage: dict[str, int], **fields: Any) -> None:
    """更新累计 usage，并保持 ``total_tokens`` 自洽。"""
    for key, value in fields.items():
        if isinstance(value, (int, float)):
            usage[key] = int(value)
    usage["total_tokens"] = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)


def convert_stream_event(
    payload: dict[str, Any],
    usage: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """Anthropic 流式事件 → OpenAI chunk 形状（None = 忽略该事件）。

    :param usage: 调用方持有的累计 usage（**原地更新**）——Anthropic 把
        ``input_tokens`` 放在 ``message_start``、``output_tokens`` 放在
        ``message_delta``，两条事件合起来才是完整用量。
    """
    if not isinstance(payload, dict):
        return None
    etype = payload.get("type")

    if etype == "message_start":
        message = payload.get("message") or {}
        prompt = (message.get("usage") or {}).get("input_tokens")
        if not isinstance(prompt, (int, float)):
            return None
        if usage is not None:
            _update_usage(usage, prompt_tokens=int(prompt), completion_tokens=0)
        return {
            "usage": {
                "prompt_tokens": int(prompt),
                "completion_tokens": 0,
                "total_tokens": int(prompt),
            }
        }

    if etype == "content_block_start":
        block = payload.get("content_block") or {}
        if block.get("type") != "tool_use":
            return None
        index = payload.get("index", 0)
        return {
            "choices": [
                {
                    "index": 0,
                    "finish_reason": None,
                    "delta": {
                        "tool_calls": [
                            {
                                "index": index,
                                "id": str(block.get("id") or ""),
                                "type": "function",
                                "function": {
                                    "name": str(block.get("name") or ""),
                                    "arguments": "",
                                },
                            }
                        ]
                    },
                }
            ]
        }

    if etype == "content_block_delta":
        delta = payload.get("delta") or {}
        dtype = delta.get("type")
        index = payload.get("index", 0)
        if dtype == "text_delta":
            return {
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": None,
                        "delta": {"content": str(delta.get("text") or "")},
                    }
                ]
            }
        if dtype == "thinking_delta":
            return {
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": None,
                        "delta": {"reasoning_content": str(delta.get("thinking") or "")},
                    }
                ]
            }
        if dtype == "input_json_delta":
            return {
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": None,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": index,
                                    "function": {
                                        "arguments": str(delta.get("partial_json") or ""),
                                    },
                                }
                            ]
                        },
                    }
                ]
            }
        # signature_delta 之类——没有可翻译的内容。
        return None

    if etype == "message_delta":
        delta = payload.get("delta") or {}
        finish = _STOP_REASON_MAP.get(str(delta.get("stop_reason") or ""), None)
        completion = (payload.get("usage") or {}).get("output_tokens")
        if usage is not None and isinstance(completion, (int, float)):
            _update_usage(usage, completion_tokens=int(completion))
        chunk: dict[str, Any] = {
            "choices": [{"index": 0, "delta": {}, "finish_reason": finish}],
        }
        if usage is not None and usage:
            chunk["usage"] = dict(usage)
        return chunk

    return None
