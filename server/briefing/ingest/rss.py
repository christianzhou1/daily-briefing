from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class FeedSpec:
    url: str
    source: str
    section: str  # tech | economy | politics | other
    kind: str = "document"
    max_entries: int = 5


# Public feeds for local experiments. Swap freely in feeds.json later.
DEFAULT_FEEDS: list[FeedSpec] = [
    FeedSpec(
        "https://openai.com/blog/rss.xml",
        source="openai",
        section="tech",
    ),
    FeedSpec(
        "https://www.ycombinator.com/blog/feed/",
        source="yc",
        section="tech",
    ),
    FeedSpec(
        "https://feeds.bbci.co.uk/news/technology/rss.xml",
        source="bbc-tech",
        section="tech",
    ),
    FeedSpec(
        "https://feeds.bbci.co.uk/news/business/rss.xml",
        source="bbc-business",
        section="economy",
    ),
    FeedSpec(
        "https://feeds.bbci.co.uk/news/politics/rss.xml",
        source="bbc-politics",
        section="politics",
    ),
    FeedSpec(
        "https://www.federalreserve.gov/feeds/press_all.xml",
        source="federal-reserve",
        section="economy",
        max_entries=4,
    ),
]


def item_id_for_url(url: str) -> str:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    return f"c_{digest}"


def cluster_key(title: str) -> str:
    norm = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")
    return norm[:80] or "unknown"


def _published_at(entry: Any) -> str | None:
    for key in ("published", "updated", "created"):
        raw = entry.get(key)
        if not raw:
            continue
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError, IndexError):
            continue
    return None


def _entry_url(entry: Any) -> str | None:
    link = entry.get("link")
    if link:
        return str(link).strip()
    links = entry.get("links") or []
    for item in links:
        href = item.get("href")
        if href:
            return str(href).strip()
    return None


def _entry_summary(entry: Any) -> str:
    summary = entry.get("summary") or entry.get("description") or ""
    return re.sub(r"<[^>]+>", " ", str(summary))
    # collapse whitespace below


def extract_main_text(url: str, timeout_sec: float = 20.0) -> str:
    import httpx
    import trafilatura

    try:
        with httpx.Client(
            timeout=timeout_sec,
            follow_redirects=True,
            headers={"User-Agent": "daily-briefing-local/0.1"},
        ) as client:
            resp = client.get(url)
            resp.raise_for_status()
            html = resp.text
    except Exception:
        return ""

    text = trafilatura.extract(html, include_comments=False, include_tables=False) or ""
    return re.sub(r"\s+", " ", text).strip()


def fetch_feed_entries(feed: FeedSpec) -> list[dict[str, Any]]:
    import feedparser

    parsed = feedparser.parse(feed.url)
    rows: list[dict[str, Any]] = []
    for entry in parsed.entries[: feed.max_entries]:
        url = _entry_url(entry)
        if not url:
            continue
        title = (entry.get("title") or "").strip() or url
        summary = re.sub(r"\s+", " ", _entry_summary(entry)).strip()
        body = extract_main_text(url)
        if len(body) < 400:
            # Fall back to summary if page extract is thin/blocked
            body = summary
        if len(body) < 400:
            continue
        excerpt = summary[:280] if summary else body[:280]
        rows.append(
            {
                "id": item_id_for_url(url),
                "kind": feed.kind,
                "title": title,
                "source": feed.source,
                "section": feed.section,
                "excerpt": excerpt,
                "body": body[:20000],
                "url": url,
                "cluster": cluster_key(title),
                "show": "",
                "published_at": _published_at(entry) or "",
            }
        )
        time.sleep(0.15)  # be polite between article fetches
    return rows


def build_rows_from_feeds(
    feeds: list[FeedSpec] | None = None,
    *,
    max_total: int = 40,
) -> tuple[list[dict[str, Any]], list[str]]:
    feeds = feeds or list(DEFAULT_FEEDS)
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_urls: set[str] = set()
    seen_hosts: set[str] = set()

    for feed in feeds:
        try:
            batch = fetch_feed_entries(feed)
        except Exception as exc:
            errors.append(f"{feed.source}: {exc}")
            continue
        if not batch:
            errors.append(f"{feed.source}: no usable entries")
        for row in batch:
            url = row["url"]
            if url in seen_urls:
                continue
            seen_urls.add(url)
            host = urlparse(url).netloc
            seen_hosts.add(host)
            rows.append(row)
            if len(rows) >= max_total:
                return rows, errors
    return rows, errors
