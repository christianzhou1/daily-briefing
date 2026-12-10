from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from briefing.agent.types import CuratorFail, CuratorOk, ModelError, ModelResponse, ToolCall
from briefing.config import CuratorConfig
from briefing.curator.prompts import CURATOR_PROMPT, build_user_prompt
from briefing.curator.tools import (
    CURATOR_TOOL_SCHEMAS,
    CuratorTools,
    as_document_payload,
    order_tools,
    parse_tool_args,
)
from briefing.curator.validate import validate_and_maybe_persist
from briefing.repo.memory import MemoryRepo

ModelFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], ModelResponse]


def call_model_with_retries(
    model_fn: ModelFn,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    config: CuratorConfig,
) -> ModelResponse:
    last_err: Exception | None = None
    attempts = max(1, config.model_retries)
    for attempt in range(1, attempts + 1):
        try:
            return model_fn(messages, tools)
        except ModelError as exc:
            last_err = exc
            if attempt == attempts:
                raise
            time.sleep(config.model_retry_backoff_sec * attempt)
    assert last_err is not None
    raise last_err


def run_curator(
    edition_date: str,
    exclude_ids: list[str] | None,
    *,
    repo: MemoryRepo,
    model_fn: ModelFn,
    config: CuratorConfig | None = None,
) -> CuratorOk | CuratorFail:
    config = config or CuratorConfig()
    exclude_ids = list(exclude_ids or [])
    tools_api = CuratorTools(repo, edition_date, config)
    pool_size = len(repo.get_snapshot_ids(edition_date))

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": CURATOR_PROMPT},
        {
            "role": "user",
            "content": build_user_prompt(
                edition_date,
                pool_size,
                exclude_ids,
                config.item_cap,
                config.min_items,
            ),
        },
    ]

    reads_used = 0
    submit_fails = 0
    bare_replies = 0
    inspected_ids: set[str] = set()
    last_errors: list[dict[str, Any]] = []

    try:
        for _step in range(1, config.max_steps + 1):
            response = call_model_with_retries(
                model_fn, messages, CURATOR_TOOL_SCHEMAS, config
            )
            messages.append(_assistant_message_dict(response))

            if not response.tool_calls:
                bare_replies += 1
                if bare_replies == 1:
                    messages.append(
                        {
                            "role": "system",
                            "content": "Call a tool or submit_edition.",
                        }
                    )
                    continue
                repo.save_trace(edition_date, messages)
                return CuratorFail(
                    reason="bare_reply",
                    errors=last_errors,
                    messages=messages,
                )

            bare_replies = 0
            ordered = order_tools(response.tool_calls)
            has_submit = any(c.name == "submit_edition" for c in ordered)
            has_other = any(c.name != "submit_edition" for c in ordered)
            skip_submit = has_submit and has_other

            for call in ordered:
                if call.name == "submit_edition" and skip_submit:
                    messages.append(
                        _tool_message(
                            call.id,
                            {
                                "error": "submit_must_be_alone",
                                "detail": "submit alone next step after these results",
                            },
                        )
                    )
                    continue

                if call.name == "read_candidate":
                    if reads_used >= config.read_budget:
                        result: dict[str, Any] = {"error": "read_budget"}
                    else:
                        item_id = str(call.arguments.get("id", ""))
                        result = tools_api.read_candidate(item_id)
                        reads_used += 1
                        if "error" not in result:
                            inspected_ids.add(item_id)
                    messages.append(
                        _tool_message(call.id, as_document_payload(result))
                    )

                elif call.name == "search_candidates":
                    result = tools_api.search_candidates(
                        query=call.arguments.get("query"),
                        group=call.arguments.get("group"),
                        limit=int(call.arguments.get("limit") or 5),
                    )
                    inspected_ids.update(result.get("ids") or [])
                    messages.append(
                        _tool_message(call.id, as_document_payload(result))
                    )

                elif call.name == "get_profile":
                    result = tools_api.get_profile()
                    messages.append(_tool_message(call.id, result))

                elif call.name == "list_recent_edition_urls":
                    result = tools_api.list_recent_edition_urls(
                        int(call.arguments.get("days") or 7)
                    )
                    messages.append(_tool_message(call.id, result))

                elif call.name == "submit_edition":
                    plan = call.arguments.get("plan")
                    if plan is None and "theme" in call.arguments:
                        plan = call.arguments
                    result = validate_and_maybe_persist(
                        plan if isinstance(plan, dict) else {},
                        inspected_ids,
                        exclude_ids,
                        repo=repo,
                        edition_date=edition_date,
                        config=config,
                    )
                    messages.append(_tool_message(call.id, result))
                    if result.get("ok"):
                        repo.save_trace(edition_date, messages)
                        return CuratorOk(plan=result["plan"], messages=messages)
                    submit_fails += 1
                    last_errors = list(result.get("errors") or [])
                    if submit_fails >= config.max_submit_fails:
                        repo.save_trace(edition_date, messages)
                        return CuratorFail(
                            reason="submit_budget",
                            errors=last_errors,
                            messages=messages,
                        )
                    break

                else:
                    messages.append(
                        _tool_message(
                            call.id, {"error": "unknown_tool", "name": call.name}
                        )
                    )

        repo.save_trace(edition_date, messages)
        return CuratorFail(
            reason="step_budget",
            errors=last_errors,
            messages=messages,
        )
    except ModelError as exc:
        repo.save_trace(edition_date, messages)
        return CuratorFail(
            reason="hard_error",
            errors=last_errors
            + [{"code": "model_api_error", "detail": str(exc)[:500]}],
            messages=messages,
        )


def _assistant_message_dict(response: ModelResponse) -> dict[str, Any]:
    msg: dict[str, Any] = {
        "role": "assistant",
        "content": response.content,
    }
    if response.tool_calls:
        msg["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments),
                },
            }
            for tc in response.tool_calls
        ]
    return msg


def _tool_message(tool_call_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": tool_call_id,
        "content": json.dumps(payload),
    }


def tool_call_from_openai_shaped(raw: Any) -> ToolCall:
    """Helper if adapting a real OpenAI tool_call object later."""
    name = raw.function.name
    args = parse_tool_args(raw.function.arguments)
    return ToolCall(id=raw.id, name=name, arguments=args)
