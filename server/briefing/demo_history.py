"""Demo-only reading history over already ingested items.

A fresh demo ingest leaves almost every item unseen. After demo seed, this
pass paints older published days with a mix of shown, read, skipped, and a
small saved backlog, while the newest day stays mostly unseen. It never
runs on a non-demo store, and it never deletes items.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from briefing.history import item_day, parse_published, toronto_now
from briefing.repo.state import StateStore

# Keep enough unseen items for today's slate (cap 12) and catch-up.
MIN_UNSEEN_AFTER_PASS = 16
SAVED_BACKLOG = 3


def is_demo_store(store: StateStore) -> bool:
    return bool(store.data.get("demo"))


def _bucket(item_id: str, salt: str) -> int:
    digest = hashlib.sha256(f"{salt}:{item_id}".encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 100


def _item_sort_key(item: dict[str, Any]) -> tuple[str, str]:
    published = parse_published(item.get("published_at"), fallback=None)
    stamp = published.isoformat() if published else ""
    return (stamp, str(item.get("id") or ""))


def _older_state(item_id: str, *, days_ago: int) -> str:
    """Deterministic mix. Older days get more shown/read/skipped."""
    bucket = _bucket(item_id, "older")
    if days_ago <= 1:
        # Yesterday: the reader opened the edition and left most of it.
        if bucket < 8:
            return "skipped"
        if bucket < 16:
            return "read"
        if bucket < 48:
            return "shown"
        return "unseen"
    if days_ago <= 3:
        if bucket < 10:
            return "skipped"
        if bucket < 22:
            return "read"
        if bucket < 62:
            return "shown"
        return "unseen"
    # Older than three days: more of the backlog was opened, still not mostly read.
    if bucket < 12:
        return "skipped"
    if bucket < 28:
        return "read"
    if bucket < 78:
        return "shown"
    return "unseen"


def apply_demo_history(store: StateStore, *, now: datetime | None = None) -> dict[str, Any]:
    """Paint demo reading history onto unseen items. No-op for other stores."""
    if not is_demo_store(store):
        return {"applied": False, "reason": "not a demo store"}
    if store.data.get("demo_history_applied"):
        return {"applied": False, "reason": "already applied"}
    if not store.data.get("items"):
        return {"applied": False, "reason": "no items yet"}

    current = toronto_now(now)
    dated: list[tuple[date | None, str, dict[str, Any]]] = []
    for item_id, item in store.data["items"].items():
        day = item_day(item, now=current)
        dated.append((day, item_id, item))

    observed = [day for day, _item_id, _item in dated if day is not None]
    newest = max(observed) if observed else current.date()

    planned: dict[str, str] = {}
    for day, item_id, _item in dated:
        if store.state_of(item_id) != "unseen":
            continue
        if day is None:
            days_ago = 4
        else:
            days_ago = (newest - day).days
        if days_ago <= 0:
            planned[item_id] = "unseen"
            continue
        planned[item_id] = _older_state(item_id, days_ago=days_ago)

    # Save only a few older items that the pass already treated as opened.
    save_candidates = [
        item_id
        for item_id, state in planned.items()
        if state in {"shown", "read"}
    ]
    save_candidates.sort(
        key=lambda item_id: (
            _bucket(item_id, "saved"),
            store.data["items"][item_id].get("published_at") or "",
            item_id,
        )
    )
    for item_id in save_candidates[:SAVED_BACKLOG]:
        planned[item_id] = "saved"

    unseen_after = sum(1 for state in planned.values() if state == "unseen")
    unseen_after += sum(
        1
        for item_id in store.data["items"]
        if item_id not in planned and store.state_of(item_id) == "unseen"
    )
    if unseen_after < MIN_UNSEEN_AFTER_PASS:
        # Restore the newest planned non-unseen items until the slate can fill.
        restore = [
            item_id
            for item_id, state in planned.items()
            if state != "unseen"
        ]
        restore.sort(
            key=lambda item_id: _item_sort_key(store.data["items"][item_id]),
            reverse=True,
        )
        for item_id in restore:
            if unseen_after >= MIN_UNSEEN_AFTER_PASS:
                break
            if planned[item_id] == "saved":
                continue
            planned[item_id] = "unseen"
            unseen_after += 1

    counts: dict[str, int] = defaultdict(int)
    for item_id, state in planned.items():
        if state != "unseen":
            store.set_state(item_id, state)
        counts[state] += 1

    store.data["demo_history_applied"] = True
    store.save()
    return {
        "applied": True,
        "newest_day": newest.isoformat(),
        "counts": dict(counts),
        "item_count": len(store.data["items"]),
    }
