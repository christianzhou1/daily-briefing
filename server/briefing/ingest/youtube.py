"""YouTube channel lookup and public upload feeds.

The upload feed is the public Atom URL documented for YouTube push notifications:
https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

from briefing.ingest.feeds import USER_AGENT, parse_feed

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


def resolve_channel(raw: str, api_key: str | None) -> dict[str, str]:
    channel_id = channel_id_from_input(raw)
    if channel_id:
        return {"channel_id": channel_id, "title": channel_id}
    handle = handle_from_input(raw)
    if not handle:
        raise ValueError("Paste a YouTube channel URL, channel id, or @handle.")
    if not api_key:
        raise ValueError("Resolving an @handle needs YOUTUBE_API_KEY. A /channel/UC… URL works without it.")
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


def fetch_uploads(channel_id: str, source: dict[str, Any], xml_text: str | None = None) -> list[dict[str, Any]]:
    if xml_text is None:
        req = Request(channel_feed_url(channel_id), headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=20) as resp:
            xml_text = resp.read().decode("utf-8", errors="replace")
    feed_source = dict(source)
    feed_source["kind"] = "video"
    return parse_feed(xml_text, feed_source)
