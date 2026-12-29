from __future__ import annotations

import json
import os
import re
from typing import Any

from briefing.agent.types import ModelError, ModelResponse, ToolCall
from briefing.env import load_env


def _clean_model_id(raw: str | None) -> str:
    if not raw:
        return "gpt-4.1-mini"
    return raw.strip().strip('"').strip("'")


def _uses_responses_api(model_id: str) -> bool:
    """gpt-6.2-* chat completions reject function tools unless reasoning_effort=none,
    but that value is also unsupported — Responses API is required.
    """
    flag = os.environ.get("CURATOR_USE_RESPONSES", "").strip().lower()
    if flag in {"1", "true", "yes"}:
        return True
    if flag in {"0", "false", "no"}:
        return False
    return bool(re.match(r"^gpt-6\.2", model_id, flags=re.I))


def _chat_tools_to_responses(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for tool in tools:
        if tool.get("type") != "function":
            continue
        fn = tool.get("function") or {}
        out.append(
            {
                "type": "function",
                "name": fn["name"],
                "description": fn.get("description") or "",
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            }
        )
    return out


def _chat_messages_to_responses_input(
    messages: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Map the curator's Chat Completions-shaped history to Responses `input`."""
    items: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role")
        if role in {"system", "developer"}:
            items.append(
                {
                    "role": "developer",
                    "content": msg.get("content") or "",
                }
            )
        elif role == "user":
            items.append({"role": "user", "content": msg.get("content") or ""})
        elif role == "assistant":
            # Prefer structured tool_calls when present.
            tool_calls = msg.get("tool_calls") or []
            if tool_calls:
                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": tc.get("id"),
                            "name": fn.get("name"),
                            "arguments": fn.get("arguments") or "{}",
                        }
                    )
            elif msg.get("content"):
                items.append(
                    {
                        "role": "assistant",
                        "content": msg.get("content") or "",
                    }
                )
        elif role == "tool":
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": msg.get("tool_call_id"),
                    "output": msg.get("content") or "",
                }
            )
    return items


def complete_json(
    *,
    system: str,
    user: str,
    api_key: str | None = None,
    model: str | None = None,
    temperature: float = 0.2,
) -> dict[str, Any]:
    """One JSON object from the existing OpenAI client. Used to name edition groups.

    The morning reader stays stdlib unless a key is set. This helper is the
    same local extra as the curator path; callers must catch failures and fall
    back rather than block the edition.
    """
    try:
        load_env()
    except RuntimeError:
        # A process key is enough. Missing python-dotenv must not block fallback.
        pass
    try:
        from openai import APIConnectionError, APIStatusError, OpenAI, RateLimitError
    except ImportError as exc:
        raise RuntimeError(
            'Install the local extra: pip install -e ".[local]"'
        ) from exc

    client = OpenAI(api_key=api_key or os.environ.get("OPENAI_API_KEY"))
    model_id = _clean_model_id(model or os.environ.get("CURATOR_MODEL"))
    try:
        if _uses_responses_api(model_id):
            resp = client.responses.create(
                model=model_id,
                input=[
                    {"role": "developer", "content": system},
                    {"role": "user", "content": user},
                ],
                text={"format": {"type": "json_object"}},
            )
            parts: list[str] = []
            for item in resp.output or []:
                if getattr(item, "type", None) != "message":
                    continue
                for part in getattr(item, "content", None) or []:
                    text = getattr(part, "text", None)
                    if text:
                        parts.append(text)
            raw = "\n".join(parts)
        else:
            resp = client.chat.completions.create(
                model=model_id,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                response_format={"type": "json_object"},
            )
            raw = resp.choices[0].message.content or ""
    except (RateLimitError, APIConnectionError, APIStatusError) as exc:
        raise ModelError(str(exc)) from exc

    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ModelError("model did not return a JSON object")
    return parsed


def make_openai_model_fn(
    *,
    model: str | None = None,
    api_key: str | None = None,
    temperature: float = 0.3,
):
    """Return model_fn(messages, tools) -> ModelResponse for the curator loop."""
    load_env()
    try:
        from openai import APIConnectionError, APIStatusError, OpenAI, RateLimitError
    except ImportError as exc:
        raise RuntimeError(
            'Install the local extra: pip install -e ".[local]"'
        ) from exc

    client = OpenAI(api_key=api_key or os.environ.get("OPENAI_API_KEY"))
    model_id = _clean_model_id(model or os.environ.get("CURATOR_MODEL"))
    use_responses = _uses_responses_api(model_id)

    def model_fn(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> ModelResponse:
        try:
            if use_responses:
                return _call_responses(client, model_id, messages, tools)
            return _call_chat(
                client, model_id, messages, tools, temperature=temperature
            )
        except (RateLimitError, APIConnectionError, APIStatusError) as exc:
            raise ModelError(str(exc)) from exc

    return model_fn


def _call_chat(
    client: Any,
    model_id: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    *,
    temperature: float,
) -> ModelResponse:
    resp = client.chat.completions.create(
        model=model_id,
        messages=messages,
        tools=tools,
        temperature=temperature,
    )
    msg = resp.choices[0].message
    tool_calls: list[ToolCall] = []
    for tc in msg.tool_calls or []:
        raw = tc.function.arguments or "{}"
        try:
            args = json.loads(raw)
        except json.JSONDecodeError:
            args = {}
        tool_calls.append(
            ToolCall(id=tc.id, name=tc.function.name, arguments=args)
        )
    return ModelResponse(content=msg.content, tool_calls=tool_calls)


def _call_responses(
    client: Any,
    model_id: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> ModelResponse:
    # gpt-6.2-sol rejects temperature on Responses; omit it.
    resp = client.responses.create(
        model=model_id,
        input=_chat_messages_to_responses_input(messages),
        tools=_chat_tools_to_responses(tools),
    )
    content_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    for item in resp.output or []:
        item_type = getattr(item, "type", None)
        if item_type == "function_call":
            raw = getattr(item, "arguments", None) or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except json.JSONDecodeError:
                args = {}
            tool_calls.append(
                ToolCall(
                    id=getattr(item, "call_id"),
                    name=getattr(item, "name"),
                    arguments=args,
                )
            )
        elif item_type == "message":
            for part in getattr(item, "content", None) or []:
                text = getattr(part, "text", None)
                if text:
                    content_parts.append(text)
    return ModelResponse(
        content="\n".join(content_parts) if content_parts else None,
        tool_calls=tool_calls,
    )
