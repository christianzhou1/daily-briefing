"""YouTube channel lookup and public upload feeds.

The upload feed is the public Atom URL documented for YouTube push notifications:
https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from briefing.ingest.feeds import USER_AGENT, fetch_text, parse_feed
from briefing.ingest.rss import cluster_key, item_id_for_url

CHANNEL_ID = re.compile(r"^UC[\w-]{22}$")


def channel_feed_url(channel_id: str) -> str:
    return f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"


def channel_id_from_input(raw: str) -> str | None:
    text = raw.strip()
    if CHANNEL_ID.match(text):
        return text
    parsed = urlparse(text if "://" in text else f"https://{text}")
    query = parse_qs(parsed.query)
    if query.get("channel_id"):
        candidate = query["channel_id"][0]
        return candidate if CHANNEL_ID.match(candidate) else None
    parts = [part for part in parsed.path.split("/") if part]
    if "channel" in parts:
        candidate = parts[parts.index("channel") + 1] if parts.index("channel") + 1 < len(parts) else ""
        return candidate if CHANNEL_ID.match(candidate) else None
    return None


def handle_from_input(raw: str) -> str | None:
    text = raw.strip()
    if text.startswith("@"):
        return text[1:]
    parsed = urlparse(text if "://" in text else f"https://{text}")
    parts = [part for part in parsed.path.split("/") if part]
    if parts and parts[0].startswith("@"):
        return parts[0][1:]
    return None


def channel_id_from_public_page(html: str) -> str | None:
    """Read the channel id YouTube publishes on the channel page.

    Prefer the upload-feed link and the canonical /channel/UC… URL. Other
    channelId strings on the page can belong to recommended channels.
    """
    rss = re.search(r"feeds/videos\.xml\?channel_id=(UC[\w-]{22})", html)
    if rss:
        return rss.group(1)
    canon = re.search(r'rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"', html)
    if canon:
        return canon.group(1)
    return None


def resolve_channel(raw: str, api_key: str | None) -> dict[str, str]:
    channel_id = channel_id_from_input(raw)
    if channel_id:
        return {"channel_id": channel_id, "title": channel_id}
    handle = handle_from_input(raw)
    if not handle:
        raise ValueError("Paste a YouTube channel URL, channel id, or @handle.")
    if api_key:
        query = urlencode({"part": "snippet", "forHandle": handle, "key": api_key})
        req = Request(
            f"https://www.googleapis.com/youtube/v3/channels?{query}",
            headers={"User-Agent": USER_AGENT},
        )
        with urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("items") or []
        if not items:
            raise ValueError(f"No YouTube channel found for @{handle}.")
        item = items[0]
        return {"channel_id": item["id"], "title": item.get("snippet", {}).get("title") or handle}

    # No API key: the public channel page still advertises the upload feed.
    req = Request(f"https://www.youtube.com/@{handle}", headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    channel_id = channel_id_from_public_page(html)
    if not channel_id:
        raise ValueError(f"Could not read a channel id for @{handle}.")
    return {"channel_id": channel_id, "title": handle}


def relative_age_to_iso(age: str, *, now: datetime | None = None) -> str:
    """Turn YouTube's '1d ago' labels into timestamps the slate sorter can compare."""
    match = re.fullmatch(r"\s*(\d+)\s*(s|m|h|d|w|mo|y)\s+ago\s*", age or "", re.IGNORECASE)
    if not match:
        return ""
    amount = int(match.group(1))
    unit = match.group(2).lower()
    delta = {
        "s": timedelta(seconds=amount),
        "m": timedelta(minutes=amount),
        "h": timedelta(hours=amount),
        "d": timedelta(days=amount),
        "w": timedelta(weeks=amount),
        "mo": timedelta(days=30 * amount),
        "y": timedelta(days=365 * amount),
    }[unit]
    current = now or datetime.now(timezone.utc)
    return (current - delta).isoformat()


def parse_channel_videos_page(html: str, source: dict[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    """Read recent uploads from the public channel videos page.

    Used only when the documented Atom upload feed is unavailable. The page
    still publishes title, video id, and relative age for each upload.
    """
    match = re.search(r"ytInitialData\s*=\s*(\{.*?\});</script>", html)
    if not match:
        return []
    data = json.loads(match.group(1))
    lockups: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "lockupViewModel" in node:
                lockups.append(node["lockupViewModel"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for lockup in lockups:
        video_id = str(lockup.get("contentId") or "")
        title = (
            ((lockup.get("metadata") or {}).get("lockupMetadataViewModel") or {})
            .get("title") or {}
        ).get("content") or ""
        if not video_id or not title or video_id in seen:
            continue
        seen.add(video_id)
        url = f"https://www.youtube.com/watch?v={video_id}"
        age = ""
        rows_meta = (
            (((lockup.get("metadata") or {}).get("lockupMetadataViewModel") or {}).get("metadata") or {})
            .get("contentMetadataViewModel") or {}
        ).get("metadataRows") or []
        for row in rows_meta:
            for part in row.get("metadataParts") or []:
                text = ((part.get("text") or {}).get("content") or "")
                if "ago" in text:
                    age = text
        excerpt = f"{title}. {age}".strip()
        rows.append(
            {
                "id": item_id_for_url(url),
                "kind": "video",
                "title": title,
                "source": source["id"],
                "source_title": source.get("title") or source["id"],
                "section": source.get("section") or "other",
                "excerpt": excerpt[:280],
                "body": excerpt[:4000],
                "url": url,
                "cluster": cluster_key(title),
                "published_at": relative_age_to_iso(age) or age,
                "headline_only": False,
                "show": "",
            }
        )
        if len(rows) >= limit:
            break
    return rows


def fetch_uploads(channel_id: str, source: dict[str, Any], xml_text: str | None = None) -> list[dict[str, Any]]:
    feed_source = dict(source)
    feed_source["kind"] = "video"
    if xml_text is None:
        try:
            xml_text = fetch_text(channel_feed_url(channel_id))
        except Exception:
            # YouTube's public RSS host sometimes returns 503. The channel
            # videos page is the public listing of the same uploads.
            html = fetch_text(f"https://www.youtube.com/channel/{channel_id}/videos")
            return parse_channel_videos_page(html, feed_source)
    return parse_feed(xml_text, feed_source)
