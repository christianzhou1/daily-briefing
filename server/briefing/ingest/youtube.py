"""YouTube channel lookup and upload ingest.

The public Atom upload feed is the no-key path:
https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID
That host has been returning intermittent 503s. When YOUTUBE_API_KEY is set,
a failed feed falls through to the Data API uploads playlist before the
channel videos page.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import HTTPError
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


def _api_get(path: str, params: dict[str, str], api_key: str) -> dict[str, Any]:
    """GET one Data API list method. Public channel data needs only an API key."""
    query = urlencode({**params, "key": api_key})
    req = Request(
        f"https://www.googleapis.com/youtube/v3/{path}?{query}",
        headers={"User-Agent": USER_AGENT},
    )
    try:
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        # Keep the key out of the error text. The request URL includes it.
        raise RuntimeError(f"YouTube Data API {path} failed with HTTP {exc.code}") from None


def uploads_playlist_id(channel_id: str, api_key: str) -> str:
    """Return the channel's uploads playlist id from channels.list."""
    payload = _api_get("channels", {"part": "contentDetails", "id": channel_id}, api_key)
    items = payload.get("items") or []
    if not items:
        raise RuntimeError(f"YouTube Data API found no channel {channel_id}")
    playlist_id = ((items[0].get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
    if not playlist_id:
        raise RuntimeError(f"YouTube Data API found no uploads playlist for {channel_id}")
    return str(playlist_id)


def rows_from_playlist_items(payload: dict[str, Any], source: dict[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    """Map playlistItems.list JSON to the same item shape as the Atom parser."""
    rows: list[dict[str, Any]] = []
    for item in payload.get("items") or []:
        status = (item.get("status") or {}).get("privacyStatus")
        if status and status != "public":
            continue
        snippet = item.get("snippet") or {}
        details = item.get("contentDetails") or {}
        video_id = details.get("videoId") or (snippet.get("resourceId") or {}).get("videoId")
        title = snippet.get("title") or ""
        if not video_id or not title or title == "Private video" or title == "Deleted video":
            continue
        url = f"https://www.youtube.com/watch?v={video_id}"
        description = snippet.get("description") or title
        published = details.get("videoPublishedAt") or snippet.get("publishedAt") or ""
        rows.append(
            {
                "id": item_id_for_url(url),
                "kind": "video",
                "title": title,
                "source": source["id"],
                "source_title": source.get("title") or source["id"],
                "section": source.get("section") or "other",
                "excerpt": description[:280],
                "body": description[:4000],
                "url": url,
                "cluster": cluster_key(title),
                "published_at": published,
                "headline_only": False,
                "show": "",
            }
        )
        if len(rows) >= limit:
            break
    return rows


def fetch_uploads_via_api(
    channel_id: str,
    source: dict[str, Any],
    api_key: str,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Fetch recent uploads through the Data API.

    The uploads playlist id is cached on the subscription so later runs skip
    the extra channels.list call. Each list request costs about one quota unit.
    """
    playlist_id = source.get("uploads_playlist_id") or uploads_playlist_id(channel_id, api_key)
    source["uploads_playlist_id"] = playlist_id
    payload = _api_get(
        "playlistItems",
        {
            "part": "snippet,contentDetails,status",
            "playlistId": str(playlist_id),
            "maxResults": str(limit),
        },
        api_key,
    )
    return rows_from_playlist_items(payload, source, limit=limit)


def fetch_uploads(
    channel_id: str,
    source: dict[str, Any],
    xml_text: str | None = None,
    api_key: str | None = None,
) -> list[dict[str, Any]]:
    feed_source = source
    feed_source["kind"] = "video"
    if xml_text is not None:
        return parse_feed(xml_text, feed_source)
    try:
        xml_text = fetch_text(channel_feed_url(channel_id))
        return parse_feed(xml_text, feed_source)
    except Exception as feed_exc:
        key = api_key if api_key is not None else os.environ.get("YOUTUBE_API_KEY")
        api_exc: Exception | None = None
        if key:
            try:
                return fetch_uploads_via_api(channel_id, feed_source, key)
            except Exception as exc:
                api_exc = exc
        # Last resort when the feed is down and the Data API is unavailable.
        try:
            html = fetch_text(f"https://www.youtube.com/channel/{channel_id}/videos")
            return parse_channel_videos_page(html, feed_source)
        except Exception as page_exc:
            if api_exc is not None:
                raise RuntimeError(f"{api_exc}; channel page fallback also failed: {page_exc}") from page_exc
            raise RuntimeError(f"{feed_exc}; channel page fallback also failed: {page_exc}") from page_exc
