"""Save the sources the user chose: RSS, OPML podcasts, and YouTube channels."""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import urlparse

from briefing.catalog import catalog_by_id
from briefing.ingest.feeds import parse_opml
from briefing.ingest.youtube import channel_feed_url, resolve_channel
from briefing.repo.state import StateStore

CATEGORY_SECTION = {
    "Technology": "tech",
    "Business and markets": "economy",
    "World and politics": "politics",
}


def source_id_for(prefix: str, key: str) -> str:
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}-{digest}"


def section_for(category: str | None) -> str:
    return CATEGORY_SECTION.get(category or "", "other")


def add_catalog_source(store: StateStore, catalog_id: str) -> dict[str, Any]:
    row = catalog_by_id(catalog_id)
    if row is None:
        raise ValueError(f"Unknown catalog source: {catalog_id}")
    if row.get("blocked"):
        raise ValueError(row.get("blocked_reason") or "This source is not available for automated ingest.")
    source = {
        "id": f"rss-{row['id']}",
        "type": "rss",
        "kind": row.get("kind") or "article",
        "title": row["title"],
        "url": row["url"],
        "category": row.get("category") or "Other",
        "section": section_for(row.get("category")),
        "headline_only": bool(row.get("headline_only")),
        "catalog_id": row["id"],
    }
    return store.add_subscription(source)


def add_rss_feed(
    store: StateStore,
    url: str,
    *,
    title: str | None = None,
    kind: str = "article",
    headline_only: bool = False,
    category: str = "Other",
) -> dict[str, Any]:
    feed_url = url.strip()
    parsed = urlparse(feed_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Paste a full RSS or Atom URL.")
    if kind not in {"article", "podcast", "newsletter"}:
        raise ValueError("RSS kind must be article, podcast, or newsletter.")
    source = {
        "id": source_id_for("rss", feed_url),
        "type": "rss",
        "kind": kind,
        "title": (title or parsed.netloc).strip(),
        "url": feed_url,
        "category": category,
        "section": section_for(category),
        "headline_only": headline_only,
    }
    return store.add_subscription(source)


def import_opml(store: StateStore, xml_text: str, *, kind: str = "podcast") -> list[dict[str, Any]]:
    added = []
    for feed in parse_opml(xml_text):
        added.append(add_rss_feed(store, feed["url"], title=feed["title"], kind=kind))
    if not added:
        raise ValueError("That OPML file had no feed URLs.")
    return added


def add_youtube_channel(
    store: StateStore,
    raw: str,
    *,
    title: str | None = None,
    api_key: str | None = None,
    channel_id: str | None = None,
) -> dict[str, Any]:
    if channel_id:
        resolved = {"channel_id": channel_id, "title": title or channel_id}
    else:
        resolved = resolve_channel(raw, api_key)
    cid = resolved["channel_id"]
    source = {
        "id": f"yt-{cid}",
        "type": "youtube",
        "kind": "video",
        "title": title or resolved["title"],
        "url": channel_feed_url(cid),
        "channel_id": cid,
        "category": "YouTube",
        "section": "other",
        "headline_only": False,
        # Adding a channel here does not subscribe the user on YouTube.
        "youtube_subscribe": False,
    }
    return store.add_subscription(source)
