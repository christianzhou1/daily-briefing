from __future__ import annotations

from typing import Any

from briefing.agent.types import ModelResponse, ToolCall


class FakeModel:
    """Yields a scripted sequence of ModelResponse objects."""

    def __init__(self, script: list[ModelResponse]) -> None:
        self._script = list(script)
        self._i = 0

    def __call__(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelResponse:
        _ = (messages, tools)
        if self._i >= len(self._script):
            return ModelResponse(content="(fake model exhausted)")
        response = self._script[self._i]
        self._i += 1
        return response


def tc(name: str, arguments: dict[str, Any], call_id: str | None = None) -> ToolCall:
    return ToolCall(
        id=call_id or f"call_{name}_{abs(hash(str(arguments))) % 10_000}",
        name=name,
        arguments=arguments,
    )
