"""Fetch every saved source and store new items. Nothing ingested is deleted."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from briefing.ingest.feeds import fetch_text, parse_feed
from briefing.ingest.youtube import fetch_uploads
from briefing.repo.state import StateStore

FetchFn = Callable[[str], str]


def ingest_subscriptions(
    store: StateStore,
    *,
    fetch: FetchFn = fetch_text,
    edition_date: str | None = None,
) -> dict[str, Any]:
    added = 0
    errors: list[str] = []
    for source in store.subscriptions():
        if source.get("blocked"):
            continue
        try:
            if source.get("type") == "youtube":
                if fetch is fetch_text:
                    rows = fetch_uploads(
                        source["channel_id"],
                        source,
                        api_key=os.environ.get("YOUTUBE_API_KEY"),
                    )
                else:
                    xml_text = fetch(source["url"])
                    rows = fetch_uploads(source["channel_id"], source, xml_text=xml_text)
            else:
                xml_text = fetch(source["url"])
                rows = parse_feed(xml_text, source)
        except Exception as exc:  # network and parse failures stay per source
            errors.append(f"{source.get('title') or source['id']}: {exc}")
            store.record_gap(
                {
                    "source": source["id"],
                    "title": source.get("title"),
                    "date": edition_date,
                    "reason": str(exc),
                }
            )
            continue
        if not rows:
            errors.append(f"{source.get('title') or source['id']}: no usable entries")
            store.record_gap(
                {
                    "source": source["id"],
                    "title": source.get("title"),
                    "date": edition_date,
                    "reason": "no usable entries",
                }
            )
        for row in rows:
            if store.remember_item(row):
                added += 1
    store.save()
    return {"added": added, "errors": errors, "item_count": len(store.data["items"])}
