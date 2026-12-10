from __future__ import annotations

import json
import re
from typing import Any

from briefing.config import CuratorConfig
from briefing.repo.memory import MemoryRepo

CURATOR_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_profile",
            "description": "Load keywords, weights, groups, mutes, sources, and caps.",
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_recent_edition_urls",
            "description": "URLs curated in recent editions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "minimum": 1, "maximum": 30},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_candidates",
            "description": "Search today's frozen snapshot. Returns stubs with excerpts, not full text.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "group": {
                        "type": "string",
                        "enum": ["tech", "economy", "politics", "other"],
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_candidate",
            "description": "Read truncated grounding text for one candidate id.",
            "parameters": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_edition",
            "description": (
                "Submit a full EditionPlan. Only ok:true stops the curator. "
                "Each items[].why must be a non-empty string <= 200 chars."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "plan": {
                        "type": "object",
                        "description": "EditionPlan JSON object",
                    }
                },
                "required": ["plan"],
                "additionalProperties": False,
            },
        },
    },
]


def order_tools(tool_calls: list[Any]) -> list[Any]:
    """Non-submit first. Caller still skips submit if mixed in the same step."""
    non_submit = [c for c in tool_calls if _call_name(c) != "submit_edition"]
    submits = [c for c in tool_calls if _call_name(c) == "submit_edition"]
    return non_submit + submits


def _call_name(call: Any) -> str:
    if hasattr(call, "name"):
        return call.name
    return call.get("name", "")


def as_document_payload(result: dict[str, Any]) -> dict[str, Any]:
    """Copy untrusted text into document_* fields for the message list."""
    out = {k: v for k, v in result.items() if k not in {"title", "excerpt", "body", "text"}}
    if "title" in result:
        out["document_title"] = result["title"]
    if "excerpt" in result:
        out["document_excerpt"] = result["excerpt"]
    if "body" in result:
        out["document_text"] = result["body"]
    elif "text" in result:
        out["document_text"] = result["text"]
    if "results" in result:
        clean_results = []
        for row in result["results"]:
            clean_results.append(as_document_payload(row) if isinstance(row, dict) else row)
        out["results"] = clean_results
    out["untrusted_document"] = True
    return out


class CuratorTools:
    def __init__(
        self,
        repo: MemoryRepo,
        edition_date: str,
        config: CuratorConfig,
    ) -> None:
        self.repo = repo
        self.edition_date = edition_date
        self.config = config

    def get_profile(self) -> dict[str, Any]:
        p = self.repo.profile
        return {
            "keywords": p.keywords,
            "mutes": p.mutes,
            "sources": p.sources,
            "item_cap": self.config.item_cap,
            "min_items": self.config.min_items,
        }

    def list_recent_edition_urls(self, days: int = 7) -> dict[str, Any]:
        _ = days
        return {"urls": list(self.repo.recent_urls)}

    def search_candidates(
        self,
        query: str | None = None,
        group: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        cards = self.repo.get_snapshot_cards(self.edition_date)
        q = (query or "").strip().lower()
        matched: list[dict[str, Any]] = []
        for card in cards:
            if group and card.get("section") != group:
                continue
            hay = f"{card.get('title', '')} {card.get('excerpt', '')}".lower()
            if q and q not in hay:
                continue
            matched.append(
                {
                    "id": card["id"],
                    "kind": card.get("kind"),
                    "title": card.get("title"),
                    "source": card.get("source"),
                    "section": card.get("section"),
                    "excerpt": card.get("excerpt"),
                    "published_at": card.get("published_at"),
                }
            )
            if len(matched) >= limit:
                break
        return {"results": matched, "ids": [c["id"] for c in matched]}

    def read_candidate(self, item_id: str) -> dict[str, Any]:
        item = self.repo.get_item(item_id)
        if not item:
            return {"error": "unknown_id", "id": item_id}
        if item_id not in self.repo.get_snapshot_ids(self.edition_date):
            return {"error": "not_in_snapshot", "id": item_id}
        body = item.get("body") or item.get("transcript") or item.get("show_notes") or ""
        body = body[: self.config.read_char_cap]
        return {
            "id": item_id,
            "kind": item.get("kind", "document"),
            "title": item.get("title"),
            "source": item.get("source"),
            "section": item.get("section"),
            "body": body,
            "show": item.get("show"),
            "duration_sec": item.get("duration_sec"),
        }


_TOKEN = re.compile(r"[a-z0-9]+", re.I)


def tokenize(text: str) -> set[str]:
    return {t.lower() for t in _TOKEN.findall(text or "") if len(t) > 2}


def parse_tool_args(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    return json.loads(raw)
