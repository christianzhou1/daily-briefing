"""Parse RSS and Atom into edition items. Network fetch stays optional."""

from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from briefing.ingest.rss import cluster_key, item_id_for_url

USER_AGENT = "daily-briefing-mvp/0.1"


def fetch_text(url: str, timeout: float = 20.0, *, retries: int = 3) -> str:
    """Fetch a feed body. Retry 503s: YouTube's public upload feed uses that for blips."""
    last_error: Exception | None = None
    for attempt in range(retries):
        req = Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except HTTPError as exc:
            last_error = exc
            if exc.code != 503 or attempt == retries - 1:
                raise
        except URLError as exc:
            last_error = exc
            if attempt == retries - 1:
                raise
        time.sleep(0.6 * (attempt + 1))
    raise last_error or RuntimeError(f"fetch failed: {url}")


def _text(node: ET.Element | None) -> str:
    if node is None:
        return ""
    raw = "".join(node.itertext())
    return re.sub(r"\s+", " ", raw).strip()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(node: ET.Element, name: str) -> ET.Element | None:
    for child in list(node):
        if _local(child.tag) == name:
            return child
    return None


def _children(node: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(node) if _local(child.tag) == name]


def _published(entry: ET.Element) -> str:
    for name in ("published", "updated", "pubDate", "date"):
        raw = _text(_child(entry, name))
        if not raw:
            continue
        try:
            return parsedate_to_datetime(raw).isoformat()
        except (TypeError, ValueError, IndexError):
            return raw
    return ""


def _link(entry: ET.Element) -> str:
    # Atom often has several <link> nodes. Prefer the alternate page URL.
    alternate = ""
    first = ""
    for link in _children(entry, "link"):
        href = link.attrib.get("href") or _text(link)
        if not href:
            continue
        if not first:
            first = href.strip()
        if link.attrib.get("rel", "alternate") == "alternate":
            alternate = href.strip()
            break
    if alternate or first:
        return alternate or first
    for enc in _children(entry, "enclosure"):
        href = enc.attrib.get("url")
        if href:
            return href.strip()
    return ""


def _summary(entry: ET.Element) -> str:
    for name in ("description", "summary", "content"):
        raw = _text(_child(entry, name))
        if raw:
            return re.sub(r"<[^>]+>", " ", raw)
    # YouTube Atom puts the description under media:group/media:description.
    for node in entry.iter():
        if _local(node.tag) == "description" and node is not _child(entry, "description"):
            raw = _text(node)
            if raw:
                return raw
    return ""


def _kind_for(entry: ET.Element, source: dict[str, Any]) -> str:
    if source.get("kind") in {"video", "podcast", "newsletter", "article"}:
        return source["kind"]
    for enc in _children(entry, "enclosure"):
        mime = (enc.attrib.get("type") or "").lower()
        if mime.startswith("audio/"):
            return "podcast"
    return "article"


def parse_feed(xml_text: str, source: dict[str, Any], *, limit: int = 8) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    entries = [node for node in root.iter() if _local(node.tag) in {"item", "entry"}]
    rows: list[dict[str, Any]] = []
    for entry in entries[:limit]:
        url = _link(entry)
        title = _text(_child(entry, "title")) or url
        if not url or not title:
            continue
        summary = re.sub(r"\s+", " ", _summary(entry)).strip()
        # Headline-only sources keep title and link. Short bodies are still stored.
        body = title if source.get("headline_only") else (summary or title)
        kind = _kind_for(entry, source)
        row = {
            "id": item_id_for_url(url),
            "kind": kind,
            "title": title,
            "source": source["id"],
            "source_title": source.get("title") or source["id"],
            "section": source.get("section") or "other",
            "excerpt": (summary or title)[:280],
            "body": body[:4000],
            "url": url,
            "cluster": cluster_key(title),
            "published_at": _published(entry),
            "headline_only": bool(source.get("headline_only")),
            "show": source.get("title") if kind == "podcast" else "",
        }
        rows.append(row)
    return rows


def parse_opml(xml_text: str) -> list[dict[str, str]]:
    root = ET.fromstring(xml_text)
    feeds: list[dict[str, str]] = []
    for node in root.iter():
        if _local(node.tag) != "outline":
            continue
        url = node.attrib.get("xmlUrl") or node.attrib.get("xmlurl")
        if not url:
            continue
        title = node.attrib.get("title") or node.attrib.get("text") or url
        feeds.append({"title": title, "url": url})
    return feeds
