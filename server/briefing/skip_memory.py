"""Skip memory for the morning edition.

Working rule: shown-and-unread leaves the daily slate and stays in history.
An explicit skip does not come back. Only a saved item is a backlog item.
Nothing ingested is deleted.
"""

from __future__ import annotations

from typing import Any

from briefing.repo.state import StateStore

# Candidate pool for a new edition. Shown, skipped, saved, and read stay out.
CANDIDATE_STATES = frozenset({"unseen"})


def candidate_items(store: StateStore) -> list[dict[str, Any]]:
    return store.items_with_state("unseen")


def mark_shown(store: StateStore, item_ids: list[str]) -> None:
    """Mark slate items shown when the reader opens the edition, not at generation."""
    for item_id in item_ids:
        if item_id not in store.data["items"]:
            continue
        if store.state_of(item_id) == "unseen":
            store.set_state(item_id, "shown")
    store.save()


def skip_item(store: StateStore, item_id: str) -> None:
    store.set_state(item_id, "skipped")
    store.save()


def save_item(store: StateStore, item_id: str) -> None:
    store.set_state(item_id, "saved")
    store.save()


def read_item(store: StateStore, item_id: str) -> None:
    # Saved items stay saved until the user unsaves; reading does not drop a save.
    if store.state_of(item_id) == "saved":
        return
    store.set_state(item_id, "read")
    store.save()


def saved_items(store: StateStore) -> list[dict[str, Any]]:
    return store.items_with_state("saved")


def history_items(store: StateStore) -> list[dict[str, Any]]:
    rows = []
    for item_id, item in store.data["items"].items():
        row = dict(item)
        row["state"] = store.state_of(item_id)
        rows.append(row)
    rows.sort(key=lambda row: row.get("published_at") or "", reverse=True)
    return rows
