"""Build a finite grouped morning edition from unseen items.

The reader picks a finite newest-first slate, then groups those items,
cites them, and adds a one-line catch-up for sources that still have
unseen items off the slate.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from briefing.coming_up import coming_up_from_items, parse_today
from briefing.config import CuratorConfig
from briefing.repo.state import StateStore
from briefing.skip_memory import candidate_items

STOP = frozenset(
    "the a an of to and in on for with from by as at is are was were be this that it its".split()
)
READER_TZ = "America/Toronto"


def edition_date_now(now: datetime | None = None) -> str:
    current = now.astimezone(ZoneInfo(READER_TZ)) if now else datetime.now(ZoneInfo(READER_TZ))
    return current.date().isoformat()


def _group_label(item: dict[str, Any]) -> str:
    # Source title is a stabler group than the first word of a headline.
    if item.get("source_title"):
        return str(item["source_title"])
    words = re.findall(r"[A-Za-z][A-Za-z0-9'-]{2,}", item.get("title") or "")
    kept = [word for word in words if word.lower() not in STOP]
    if kept:
        return kept[0].capitalize()
    return (item.get("kind") or "item").capitalize()


def group_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    order: list[str] = []
    for item in items:
        label = _group_label(item)
        if label not in buckets:
            order.append(label)
        buckets[label].append(item)
    return [{"label": label, "items": buckets[label]} for label in order]


def catch_up_lines(store: StateStore, slate_ids: set[str]) -> list[dict[str, Any]]:
    lines = []
    for source in store.subscriptions():
        unseen = [
            item
            for item_id, item in store.data["items"].items()
            if item.get("source") == source["id"]
            and store.state_of(item_id) == "unseen"
            and item_id not in slate_ids
        ]
        if not unseen:
            continue
        title = source.get("title") or source["id"]
        count = len(unseen)
        noun = "item" if count == 1 else "items"
        lines.append(
            {
                "source_id": source["id"],
                "source_title": title,
                "unseen_count": count,
                "line": f"{title}: {count} unseen {noun} not on today's slate.",
            }
        )
    return lines


def recorded_gaps(store: StateStore, edition_date: str, catch_up: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A skipped fetch with no catch-up is a recorded gap, not a silent drop."""
    catch_sources = {row["source_id"] for row in catch_up}
    gaps = []
    for gap in store.data.get("gaps") or []:
        if gap.get("date") not in {None, edition_date}:
            continue
        source_id = gap.get("source")
        unseen = any(
            item.get("source") == source_id and store.state_of(item_id) == "unseen"
            for item_id, item in store.data["items"].items()
        )
        if unseen or source_id in catch_sources:
            continue
        gaps.append(gap)
    return gaps


def cite_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "title": item.get("title") or "",
            "url": item.get("url") or "",
            "source": item.get("source_title") or item.get("source") or "",
            "kind": item.get("kind") or "article",
        }
        for item in items
    ]


def pick_reader_slate(items: list[dict[str, Any]], config: CuratorConfig) -> list[dict[str, Any]]:
    """Newest unseen items, with the same source cap for RSS and YouTube.

    The old curator fallback sorted oldest first, which buried today's articles
    under older videos. The morning reader wants the current mix.
    """
    ordered = sorted(items, key=lambda item: item.get("published_at") or "", reverse=True)
    picked: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}

    def try_add(item: dict[str, Any]) -> bool:
        source = item.get("source") or "unknown"
        if source_counts.get(source, 0) >= config.source_cap:
            return False
        if any(row["id"] == item["id"] for row in picked):
            return False
        picked.append(item)
        source_counts[source] = source_counts.get(source, 0) + 1
        return True

    def newest_per_source(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        chosen = []
        seen: set[str] = set()
        for item in rows:
            source = item.get("source") or "unknown"
            if source in seen:
                continue
            seen.add(source)
            chosen.append(item)
        return chosen

    videos = newest_per_source([item for item in ordered if item.get("kind") == "video"])
    others = newest_per_source([item for item in ordered if item.get("kind") != "video"])
    # Alternate so a long RSS catalog cannot fill the slate before YouTube.
    while (videos or others) and len(picked) < config.item_cap:
        if others:
            try_add(others.pop(0))
        if videos and len(picked) < config.item_cap:
            try_add(videos.pop(0))

    for item in ordered:
        if len(picked) >= config.item_cap:
            break
        try_add(item)
    return picked[: config.item_cap]


def build_edition(
    store: StateStore,
    *,
    edition_date: str | None = None,
    calendar_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    edition_date = edition_date or edition_date_now()
    existing = store.data["editions"].get(edition_date)
    if existing:
        return existing

    candidates = candidate_items(store)
    pool_size = len(candidates)
    config = CuratorConfig(
        timezone=READER_TZ,
        min_items=min(5, pool_size) if pool_size else 0,
        item_cap=12,
        require_inspected_ids=False,
    )
    if pool_size == 0:
        slate = []
        theme = "No new items this morning."
        gist = "Every saved source was checked. There are no unseen items to put on the slate."
    else:
        picked = pick_reader_slate(candidates, config)
        slate = []
        for item in picked:
            row = dict(item)
            row["why"] = row.get("title") or ""
            row["state"] = store.state_of(row["id"])
            slate.append(row)
        theme = "Morning edition"
        gist = f"Today's slate has {len(slate)} items from your saved sources."
    slate_ids = {item["id"] for item in slate}
    catch_up = catch_up_lines(store, slate_ids)
    gaps = recorded_gaps(store, edition_date, catch_up)

    # Coming Up scans stored items from the user's sources, not only the slate,
    # so a date named in an item still appears if that item was catch-up.
    dated_items = [
        dict(item, id=item_id)
        for item_id, item in store.data["items"].items()
        if store.state_of(item_id) != "skipped"
    ]
    coming = coming_up_from_items(dated_items, today=parse_today(edition_date))
    events = calendar_events if calendar_events is not None else list(store.data.get("calendar_events") or [])
    coming = attach_calendar(coming, events)

    edition = {
        "edition_date": edition_date,
        "status": "ready",
        "theme": theme,
        "gist": gist,
        "groups": group_items(slate),
        "items": slate,
        "citations": cite_items(slate),
        "catch_up": catch_up,
        "gaps": gaps,
        "coming_up": coming,
        "opened": False,
    }
    store.data["editions"][edition_date] = edition
    store.save()
    return edition


def attach_calendar(coming: list[dict[str, Any]], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        day = str(event.get("date") or event.get("start") or "")[:10]
        if day:
            by_date[day].append(event)
    attached = []
    for row in coming:
        matches = by_date.get(row["date"], [])
        attached.append(
            {
                **row,
                "on_calendar": bool(matches),
                "calendar_matches": [
                    {"id": ev.get("id"), "title": ev.get("title") or ev.get("summary") or ""}
                    for ev in matches
                ],
            }
        )
    return attached
