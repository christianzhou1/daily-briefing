"""Extract future dates that a source actually stated."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
NAMED = re.compile(
    r"\b(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,\s*(20\d{2}))?\b",
    re.IGNORECASE,
)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def extract_dates(text: str, *, today: date) -> list[date]:
    found: list[date] = []
    for match in ISO.finditer(text or ""):
        parsed = _safe_date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        if parsed and parsed >= today:
            found.append(parsed)
    for match in NAMED.finditer(text or ""):
        month = MONTHS[match.group(1).lower().rstrip(".")]
        year = int(match.group(3) or today.year)
        parsed = _safe_date(year, month, int(match.group(2)))
        if parsed and parsed < today and not match.group(3):
            parsed = _safe_date(year + 1, month, int(match.group(2)))
        if parsed and parsed >= today:
            found.append(parsed)
    unique: list[date] = []
    for item in found:
        if item not in unique:
            unique.append(item)
    unique.sort()
    return unique


def coming_up_from_items(items: list[dict[str, Any]], *, today: date) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for item in items:
        blob = " ".join(
            [str(item.get("title") or ""), str(item.get("excerpt") or ""), str(item.get("body") or "")]
        )
        for when in extract_dates(blob, today=today):
            events.append(
                {
                    "id": f"{item['id']}:{when.isoformat()}",
                    "date": when.isoformat(),
                    "title": item.get("title") or "",
                    "item_id": item["id"],
                    "url": item.get("url") or "",
                    "source": item.get("source_title") or item.get("source") or "",
                    "stated_in": item.get("title") or "",
                }
            )
    events.sort(key=lambda row: (row["date"], row["title"]))
    return events


def parse_today(edition_date: str) -> date:
    return datetime.strptime(edition_date, "%Y-%m-%d").date()
