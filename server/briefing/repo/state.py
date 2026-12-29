"""Local JSON store for the MVP reader.

Items are never deleted. A subscription list, item records, and per-item
skip memory live in one file so the morning job and the reader share state.
Tokens stay in this file, which is gitignored.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

ITEM_STATES = frozenset({"unseen", "shown", "read", "skipped", "saved"})

DEFAULT_STATE: dict[str, Any] = {
    "subscriptions": [],
    "items": {},
    "item_state": {},
    "editions": {},
    "calendar_events": [],
    "reminders": [],
    "notifications": [],
    "youtube_token": None,
    "calendar_token": None,
    "gaps": [],
    "demo": False,
    "demo_history_applied": False,
}


class StateStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.data = deepcopy(DEFAULT_STATE)
        if self.path.exists():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            self.data.update(loaded)
            for key, value in DEFAULT_STATE.items():
                self.data.setdefault(key, deepcopy(value))

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def subscriptions(self) -> list[dict[str, Any]]:
        return list(self.data["subscriptions"])

    def add_subscription(self, source: dict[str, Any]) -> dict[str, Any]:
        existing = {row["id"] for row in self.data["subscriptions"]}
        if source["id"] in existing:
            for row in self.data["subscriptions"]:
                if row["id"] == source["id"]:
                    return row
        self.data["subscriptions"].append(source)
        self.save()
        return source

    def remember_item(self, item: dict[str, Any]) -> bool:
        """Store a new item as unseen. Existing items are left unchanged."""
        item_id = item["id"]
        if item_id in self.data["items"]:
            return False
        self.data["items"][item_id] = item
        self.data["item_state"][item_id] = "unseen"
        return True

    def set_state(self, item_id: str, state: str) -> None:
        if item_id not in self.data["items"]:
            raise KeyError(item_id)
        if state not in ITEM_STATES:
            raise ValueError(state)
        self.data["item_state"][item_id] = state

    def state_of(self, item_id: str) -> str:
        return self.data["item_state"].get(item_id, "unseen")

    def item(self, item_id: str) -> dict[str, Any] | None:
        row = self.data["items"].get(item_id)
        return deepcopy(row) if row else None

    def items_with_state(self, *states: str) -> list[dict[str, Any]]:
        wanted = set(states)
        rows = []
        for item_id, item in self.data["items"].items():
            if self.state_of(item_id) in wanted:
                row = deepcopy(item)
                row["state"] = self.state_of(item_id)
                rows.append(row)
        return rows

    def record_gap(self, gap: dict[str, Any]) -> None:
        self.data["gaps"].append(gap)

    def add_notification(self, note: dict[str, Any]) -> dict[str, Any]:
        self.data["notifications"].append(note)
        return note
