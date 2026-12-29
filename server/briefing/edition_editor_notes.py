"""Optional LLM editor's notes for a morning edition layout.

The model writes prose only. It must not pick, drop, or regroup items.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Callable

from briefing.edition_groups import (
    STOPWORDS,
    _claim_supported,
    _ground_tokens,
    _stem,
    tokenize,
)

NoteWriterFn = Callable[[dict[str, Any]], dict[str, Any]]

EDITOR_NOTE_MAX_LEN = 320

# Generic morning-edition framing; not story facts.
EDITOR_NOTE_GLUE = frozenset(
    """
    morning today tonight yesterday weekday weekend week ahead back
    meanwhile together across amid among between after before while during
    still also both another other more most several few pair pairs
    mix mixed roundup snapshot briefing edition reader readers read reading
    headline headlines highlight highlights worth noting note notes watch
    story stories thread threads theme themes angle angles thread
    local regional national international world global city cities town towns
    say says said tell tells told expect expects expected likely may might
    could will would should see sees seen show shows leave leaves left keep
    keeps kept start starts started begin begins began end ends ended
    early late later soon first next last new latest update updates
    power restored restore restoring outage outages blackout blackouts back
    night nights same shared good covers cover covered covering waiting wait
    lists listed has have had inspect inspects inspected inspecting crews crew
    start starts started begins began runs run running later holiday holidays
    stays stay staying open opened opens posts posted post await awaits awaiting
    reports report reported reporting says
    holiday holidays year years day days month months season seasons
    ask asks asked asking whether plus put puts share shares shared sharing
    under add adds added look looks looking
    isn't aren't wasn't weren't hasn't haven't hadn't doesn't don't didn't
    can't cannot couldn't shouldn't won't wouldn't
  """.split()
)

APOSTROPHE_RE = re.compile(r"[\u2018\u2019\u201B\u2032`]")


def _normalize_apostrophes(text: str) -> str:
    return APOSTROPHE_RE.sub("'", text or "")


def _expand_ground(ground: set[str]) -> set[str]:
    expanded = set(ground)
    for token in list(ground):
        if "'" not in token:
            continue
        expanded.add(token.replace("'", ""))
        for part in token.split("'"):
            if len(part) >= 3 and part not in STOPWORDS:
                expanded.add(part)
    return expanded


def _editor_stem(word: str) -> str:
    stemmed = _stem(word)
    if stemmed != word:
        return stemmed
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _editor_claim_supported(token: str, ground: set[str]) -> bool:
    if _claim_supported(token, ground):
        return True
    if token in EDITOR_NOTE_GLUE or token in STOPWORDS:
        return True
    if "'" in token:
        compact = token.replace("'", "")
        if compact in ground or compact in EDITOR_NOTE_GLUE:
            return True
        parts = [part for part in token.split("'") if part]
        if parts and all(
            part in ground or part in EDITOR_NOTE_GLUE or part in STOPWORDS or len(part) < 3
            for part in parts
        ):
            return True
    stemmed = _editor_stem(token)
    if stemmed != token and (
        stemmed in ground
        or stemmed in EDITOR_NOTE_GLUE
        or any(_editor_stem(word) == stemmed for word in ground)
    ):
        return True
    for word in ground:
        if len(word) >= 4 and (
            token.startswith(word) or word.startswith(token[: max(len(token), 4)])
        ):
            return True
    return False


def _editor_unsupported_claims(
    text: str, ground: set[str], allowed_ids: set[str]
) -> list[str]:
    cleaned = _normalize_apostrophes(text)
    for item_id in allowed_ids:
        cleaned = cleaned.replace(item_id, " ")
    ground = _expand_ground({_normalize_apostrophes(token) for token in ground})
    bad = []
    for token in tokenize(cleaned):
        if not _editor_claim_supported(token, ground):
            bad.append(token)
    return bad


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
    extra = _editor_unsupported_claims(note, ground, allowed)
    if extra:
        errors.append("editor note claims unsupported facts: " + ", ".join(extra))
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
            "editor_note must be readable morning prose under 220 characters. "
            "Do not put raw item ids in editor_note; put ids only in cited_ids. "
            "Reuse names and wording from the titles, excerpts, and source names. "
            "Copy short phrases from those fields when you can. "
            "Do not introduce people, places, events, or nouns those fields do not already use."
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

    def _attempt(request: dict[str, Any]) -> tuple[str, list[str], list[str]]:
        try:
            raw = chosen(request)
        except Exception:
            return "", [], ["editor note writer failed"]
        if not isinstance(raw, dict):
            return "", [], ["editor note writer failed"]
        note = str(raw.get("editor_note") or "").strip()
        cited_ids = list(raw.get("cited_ids") or [])
        return note, cited_ids, validate_editor_note(note, cited_ids, items)

    note, cited_ids, errors = _attempt(payload)
    if not errors:
        return note
    if errors == ["editor note writer failed"]:
        return ""
    retry_payload = dict(payload)
    retry_payload["rewrite"] = (
        "The previous note was rejected: "
        + "; ".join(errors)
        + ". Rewrite using only wording from the item titles, excerpts, and source names."
    )
    note, cited_ids, errors = _attempt(retry_payload)
    if errors:
        return ""
    return note