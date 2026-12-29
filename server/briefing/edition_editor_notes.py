"""Optional LLM editor's notes for a morning edition layout.

The model writes prose only. It must not pick, drop, or regroup items.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable

from briefing.edition_groups import (
    ITEM_ID_RE,
    _ground_tokens,
    _unsupported_claims,
)

NoteWriterFn = Callable[[dict[str, Any]], dict[str, Any]]

EDITOR_NOTE_MAX_LEN = 320


def note_item_fields(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "title": item.get("title") or "",
            "excerpt": item.get("excerpt") or "",
            "source": item.get("source_title") or item.get("source") or "",
            "kind": item.get("kind") or "article",
            "url": item.get("url") or "",
        }
        for item in items
    ]


def edition_note_payload(items: list[dict[str, Any]]) -> dict[str, Any]:
    return {"scope": "edition", "items": note_item_fields(items)}


def group_note_payload(group_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "scope": "group",
        "group_id": group_id,
        "items": note_item_fields(items),
    }


def validate_editor_note(
    note: str,
    cited_ids: list[str],
    items: list[dict[str, Any]],
) -> list[str]:
    errors: list[str] = []
    allowed = {item["id"] for item in items}
    if not isinstance(note, str) or not note.strip():
        return ["editor note is empty"]
    if len(note.strip()) > EDITOR_NOTE_MAX_LEN:
        errors.append("editor note is too long")
    if not cited_ids:
        errors.append("editor note must cite item ids")
    for cited in cited_ids:
        if cited not in allowed:
            errors.append(f"cited id {cited} is outside the allowed items")
    ground = _ground_tokens(
        [item for item in items if item["id"] in set(cited_ids)] or items
    )
    extra = _unsupported_claims(note, ground, allowed)
    if extra:
        errors.append("editor note claims unsupported facts: " + ", ".join(extra))
    mentioned = {token for token in ITEM_ID_RE.findall(note) if token in allowed}
    if not mentioned and not any(cited in note for cited in cited_ids):
        errors.append("editor note does not cite an item id in the prose")
    return errors


def default_note_writer() -> NoteWriterFn | None:
    key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        try:
            from briefing.env import load_env

            load_env()
        except RuntimeError:
            pass
        key = (os.environ.get("OPENAI_API_KEY") or "").strip()
    if not key:
        return None

    def writer(payload: dict[str, Any]) -> dict[str, Any]:
        from briefing.agent.openai_model import complete_json

        system = (
            "You write one short editor's note for a morning reader edition. "
            "You may not pick, drop, merge, or split items. "
            "Return JSON only: {\"editor_note\": \"...\", \"cited_ids\": [\"id\", ...]}. "
            "Use only facts from the item titles and excerpts you receive. "
            "The note must mention at least one cited item id from cited_ids."
        )
        user = json.dumps(payload, ensure_ascii=True)
        return complete_json(system=system, user=user, api_key=key)

    return writer


def try_editor_note(
    payload: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    note_writer: NoteWriterFn | None | bool = None,
) -> str:
    """Return a validated note or empty string."""
    if note_writer is False:
        return ""
    chosen = default_note_writer() if note_writer is None else note_writer
    if chosen is None:
        return ""
    try:
        raw = chosen(payload)
    except Exception:
        return ""
    if not isinstance(raw, dict):
        return ""
    note = str(raw.get("editor_note") or "").strip()
    cited_ids = list(raw.get("cited_ids") or [])
    if validate_editor_note(note, cited_ids, items):
        return ""
    return note