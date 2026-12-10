from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from briefing.config import Profile


@dataclass
class MemoryRepo:
    """In-memory stand-in for Dynamo + S3 until AWS is wired."""

    profile: Profile = field(default_factory=Profile)
    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    # item_id -> full record including body / show / source / section / url
    snapshots: dict[str, list[str]] = field(default_factory=dict)
    # edition_date -> ordered candidate ids
    editions: dict[str, dict[str, Any]] = field(default_factory=dict)
    # edition_date -> edition meta + items
    traces: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    recent_urls: list[str] = field(default_factory=list)

    def edition_exists(self, edition_date: str, statuses: set[str]) -> bool:
        ed = self.editions.get(edition_date)
        return bool(ed and ed.get("status") in statuses)

    def get_snapshot_ids(self, edition_date: str) -> list[str]:
        return list(self.snapshots.get(edition_date, []))

    def get_snapshot_cards(self, edition_date: str) -> list[dict[str, Any]]:
        cards = []
        for item_id in self.get_snapshot_ids(edition_date):
            item = self.items.get(item_id)
            if not item:
                continue
            cards.append(
                {
                    "id": item_id,
                    "kind": item.get("kind", "document"),
                    "title": item.get("title", ""),
                    "source": item.get("source", ""),
                    "section": item.get("section", "other"),
                    "excerpt": item.get("excerpt", ""),
                    "published_at": item.get("published_at"),
                    "url": item.get("url"),
                    "show": item.get("show"),
                    "cluster": item.get("cluster"),
                }
            )
        return cards

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        item = self.items.get(item_id)
        return deepcopy(item) if item else None

    def set_snapshot(self, edition_date: str, item_ids: list[str]) -> None:
        self.snapshots[edition_date] = list(item_ids)

    def persist_edition(
        self,
        edition_date: str,
        plan: dict[str, Any],
        *,
        status: str,
        curation_mode: str,
        report: str | None = None,
    ) -> None:
        self.editions[edition_date] = {
            "edition_date": edition_date,
            "status": status,
            "curation_mode": curation_mode,
            "theme": plan.get("theme"),
            "gist": plan.get("gist"),
            "must_read_ids": list(plan.get("must_read_ids") or []),
            "coverage": dict(plan.get("coverage") or {}),
            "gaps": list(plan.get("gaps") or []),
            "items": deepcopy(plan.get("items") or []),
            "report": report if report is not None else plan.get("gist"),
        }

    def save_trace(self, edition_date: str, messages: list[dict[str, Any]]) -> None:
        self.traces[edition_date] = deepcopy(messages)
