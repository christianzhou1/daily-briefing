"""Long-term history views derived from stored items.

Topics come from titles and excerpts, not from `cluster`, which is a slug of
the whole title. Story grouping uses overlapping title tokens. Skip memory
controls the slate; every ingested item still belongs in these views.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

from briefing.repo.state import StateStore
from briefing.skip_memory import history_items

READER_TZ = "America/Toronto"
EXCLUSIVE_WAIT_DAYS = 2
MIN_CHART_DAYS = 2
MIN_CHART_ITEMS = 3
MIN_TREND_DAYS = 4
TOP_TOPIC_LIMIT = 12
SOURCE_TOPIC_LIMIT = 5
CLUSTER_WINDOW_DAYS = 7
HISTORY_RECENT_LIMIT = 8
STORY_PREVIEW_LIMIT = 3

# Function words plus a few headline fillers that would otherwise dominate counts.
STOPWORDS = frozenset(
    """
    the a an of to and in on for with from by as at is are was were be been being
    this that it its they them their there here or but if then than so not no nor
    into over after before about more most some any all each every other another
    such only own same too very can will just also than then when where who whom
    which what why how our your his her you we us my me i am do does did done
    has have had having up out off down again further once because until while
    during through against between both few many much new news says said say
    will would could should may might must shall via vs versus per
    episode episodes video videos watch official live full clip clips
    monday tuesday wednesday thursday friday saturday sunday
    january february march april june july august september october november december
    jan feb mar apr jun jul aug sep sept oct nov dec
    ago year years first one day days good comments people
    week weeks hour hours minute minutes month months
    """.split()
)

TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9'-]{1,}")
# YouTube channel pages label uploads as "1d ago", "2w ago", "1mo ago".
AGE_FRAGMENT_RE = re.compile(r"^\d+(s|m|h|d|w|mo|y)$")


def toronto_now(now: datetime | None = None) -> datetime:
    tz = ZoneInfo(READER_TZ)
    if now is None:
        return datetime.now(tz)
    if now.tzinfo is None:
        return now.replace(tzinfo=tz)
    return now.astimezone(tz)


def parse_published(raw: Any, *, fallback: datetime | None = None) -> datetime | None:
    """Parse stored published_at into America/Toronto. Unusable values use fallback."""
    if raw is None or raw == "":
        return fallback
    text = str(raw).strip()
    if not text:
        return fallback
    tz = ZoneInfo(READER_TZ)
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(tz)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(str(raw))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(tz)
    except (TypeError, ValueError, IndexError):
        return fallback


def item_day(item: dict[str, Any], *, now: datetime) -> date | None:
    published = parse_published(item.get("published_at"), fallback=None)
    if published is None:
        return None
    return published.date()


def tokenize(text: str) -> list[str]:
    tokens = []
    for match in TOKEN_RE.finditer(text or ""):
        word = match.group(0).lower().strip("'-")
        if len(word) < 3 or word in STOPWORDS:
            continue
        if word.isdigit() or AGE_FRAGMENT_RE.match(word):
            continue
        tokens.append(word)
    return tokens


def item_topics(item: dict[str, Any]) -> list[str]:
    """Keywords from the title, plus the excerpt when the source provided one.

    Headline-only items often copy the title into excerpt; that still counts
    once because topics are a set per item.
    """
    title = item.get("title") or ""
    excerpt = item.get("excerpt") or ""
    tokens = tokenize(title)
    if excerpt and excerpt.strip() != title.strip():
        tokens.extend(tokenize(excerpt))
    # Source names in an excerpt are not a topic.
    source_tokens = set(tokenize(str(item.get("source_title") or "")))
    # Preserve order while dropping repeats inside one item.
    seen: set[str] = set()
    ordered: list[str] = []
    for token in tokens:
        if token in seen or token in source_tokens:
            continue
        seen.add(token)
        ordered.append(token)
    return ordered


def title_tokens(item: dict[str, Any]) -> set[str]:
    return set(tokenize(item.get("title") or ""))


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _iso_week_label(day: date) -> str:
    year, week, _ = day.isocalendar()
    return f"{year}-W{week:02d}"


def _daterange(start: date, end: date) -> list[date]:
    days = []
    current = start
    while current <= end:
        days.append(current)
        current += timedelta(days=1)
    return days


def _history_rows(store: StateStore, *, now: datetime) -> list[dict[str, Any]]:
    rows = []
    for row in history_items(store):
        day = item_day(row, now=now)
        annotated = dict(row)
        annotated["_day"] = day.isoformat() if day else None
        annotated["_topics"] = item_topics(row)
        annotated["_title_tokens"] = sorted(title_tokens(row))
        rows.append(annotated)
    return rows


def _public_item(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "title": item.get("title") or "",
        "url": item.get("url") or "",
        "source": item.get("source") or "",
        "source_title": item.get("source_title") or item.get("source") or "",
        "kind": item.get("kind") or "article",
        "state": item.get("state") or "",
        "published_at": item.get("published_at") or "",
        "day": item.get("_day"),
    }


def _dated_days(rows: list[dict[str, Any]]) -> list[date]:
    days = sorted({date.fromisoformat(row["_day"]) for row in rows if row.get("_day")})
    return days


def topic_volume(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Count items per topic per Toronto day. Prefer topics seen in more than one item."""
    observed = _dated_days(rows)
    days = _daterange(observed[0], observed[-1]) if observed else []
    item_count = len(rows)
    if item_count == 0:
        return {
            "enough_history": False,
            "empty_reason": "No items in history yet.",
            "days": [],
            "topics": [],
            "default_topic": None,
        }

    topic_items: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        for topic in row.get("_topics") or []:
            topic_items[topic].append(row)

    ranked = sorted(
        topic_items.items(),
        key=lambda pair: (-len({item["id"] for item in pair[1]}), pair[0]),
    )
    repeated = [(topic, items) for topic, items in ranked if len({item["id"] for item in items}) >= 2]
    # A short demo history may not repeat many tokens. Keep one-offs only then.
    chosen = repeated[:TOP_TOPIC_LIMIT]
    if len(chosen) < 3:
        extras = [(topic, items) for topic, items in ranked if (topic, items) not in chosen]
        for pair in extras:
            chosen.append(pair)
            if len(chosen) >= min(TOP_TOPIC_LIMIT, max(3, len(repeated) + 5)):
                break

    day_labels = [day.isoformat() for day in days]
    topics = []
    for topic, items in chosen:
        unique_ids = []
        seen_ids: set[str] = set()
        by_day: dict[str, int] = {label: 0 for label in day_labels}
        for item in items:
            item_id = item["id"]
            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)
            unique_ids.append(item_id)
            day = item.get("_day")
            if day:
                by_day[day] = by_day.get(day, 0) + 1
        daily = [{"day": label, "count": by_day.get(label, 0)} for label in day_labels]
        topics.append(
            {
                "topic": topic,
                "item_count": len(seen_ids),
                "repeated": len(seen_ids) >= 2,
                "daily": daily,
            }
        )

    enough = len(observed) >= MIN_CHART_DAYS and item_count >= MIN_CHART_ITEMS
    empty_reason = None
    if not enough:
        if item_count < MIN_CHART_ITEMS:
            empty_reason = "Too few items to chart topic volume. Counts below are the stored history so far."
        else:
            empty_reason = "History covers too few days to chart a topic trend. Counts below are the stored history so far."

    return {
        "enough_history": enough,
        "empty_reason": empty_reason,
        "days": day_labels,
        "topics": topics,
        "default_topic": topics[0]["topic"] if topics else None,
    }


def _window_counts(day_counts: dict[date, int], end: date, window: int) -> tuple[int, int]:
    recent = 0
    previous = 0
    for offset in range(window):
        recent += day_counts.get(end - timedelta(days=offset), 0)
        previous += day_counts.get(end - timedelta(days=window + offset), 0)
    return recent, previous


def _trend_label(recent: int, previous: int) -> str:
    if previous == 0 and recent == 0:
        return "flat"
    if previous == 0:
        return "up"
    ratio = recent / previous
    if ratio >= 1.25:
        return "up"
    if ratio <= 0.75:
        return "down"
    return "flat"


def source_history(
    store: StateStore,
    rows: list[dict[str, Any]],
    *,
    now: datetime,
) -> dict[str, Any]:
    days = _dated_days(rows)
    span_start = days[0] if days else None
    span_end = days[-1] if days else None
    span_days = ((span_end - span_start).days + 1) if span_start and span_end else 0
    today = now.date()

    by_source: dict[str, list[dict[str, Any]]] = defaultdict(list)
    titles: dict[str, str] = {}
    for source in store.subscriptions():
        source_id = source["id"]
        titles[source_id] = source.get("title") or source_id
        by_source.setdefault(source_id, [])
    for row in rows:
        source_id = row.get("source") or "unknown"
        titles.setdefault(source_id, row.get("source_title") or source_id)
        by_source[source_id].append(row)

    sources = []
    for source_id, items in by_source.items():
        item_days = [date.fromisoformat(row["_day"]) for row in items if row.get("_day")]
        active_days = sorted(set(item_days))
        day_counts: dict[date, int] = Counter(item_days)
        first = active_days[0] if active_days else None
        last = active_days[-1] if active_days else None
        source_span = ((last - first).days + 1) if first and last else 0
        # Consistency is active days over the source's own publishing span.
        consistency = round(len(active_days) / source_span, 3) if source_span else 0.0

        topic_counts: Counter[str] = Counter()
        for row in items:
            for topic in row.get("_topics") or []:
                topic_counts[topic] += 1
        ranked_topics = sorted(topic_counts.items(), key=lambda pair: (-pair[1], pair[0]))
        repeated_topics = [topic for topic, count in ranked_topics if count >= 2]
        top_topics = repeated_topics[:SOURCE_TOPIC_LIMIT]
        if len(top_topics) < 3:
            for topic, _count in ranked_topics:
                if topic not in top_topics:
                    top_topics.append(topic)
                if len(top_topics) >= SOURCE_TOPIC_LIMIT:
                    break

        enough_trend = len(days) >= MIN_TREND_DAYS and len(items) >= MIN_CHART_ITEMS
        trend = None
        trend_reason = None
        window = 7 if len(days) >= 14 else 2
        if enough_trend:
            recent, previous = _window_counts(day_counts, today, window)
            trend = _trend_label(recent, previous)
        else:
            trend_reason = "Not enough days to compare this source with a previous window."

        sources.append(
            {
                "source_id": source_id,
                "source_title": titles.get(source_id) or source_id,
                "item_count": len(items),
                "days_with_items": len(active_days),
                "span_days": source_span,
                "consistency": consistency,
                "first_day": first.isoformat() if first else None,
                "last_day": last.isoformat() if last else None,
                "trend": trend,
                "trend_reason": trend_reason,
                "trend_window_days": window if enough_trend else None,
                "top_topics": top_topics,
            }
        )

    sources.sort(key=lambda row: (-row["item_count"], row["source_title"].lower()))
    enough = len(days) >= MIN_CHART_DAYS and len(rows) >= MIN_CHART_ITEMS
    empty_reason = None
    if not rows:
        empty_reason = "No items in history yet."
    elif not enough:
        empty_reason = "Too few days or items to judge publishing consistency and trend."

    return {
        "enough_history": enough,
        "empty_reason": empty_reason,
        "span_days": span_days,
        "sources": sources,
    }


def _similar_titles(left: dict[str, Any], right: dict[str, Any]) -> bool:
    a = set(left.get("_title_tokens") or title_tokens(left))
    b = set(right.get("_title_tokens") or title_tokens(right))
    if not a or not b:
        return False
    shared = a & b
    if len(shared) >= 2:
        return True
    union = a | b
    if union and (len(shared) / len(union)) >= 0.5 and len(shared) >= 1:
        # One shared distinctive token is enough when the titles are otherwise short.
        token = next(iter(shared))
        return len(token) >= 5
    return False


class _UnionFind:
    def __init__(self, ids: list[str]):
        self.parent = {item_id: item_id for item_id in ids}

    def find(self, item_id: str) -> str:
        parent = self.parent[item_id]
        if parent != item_id:
            self.parent[item_id] = self.find(parent)
        return self.parent[item_id]

    def union(self, left: str, right: str) -> None:
        root_left = self.find(left)
        root_right = self.find(right)
        if root_left != root_right:
            self.parent[root_right] = root_left


def cluster_stories(
    rows: list[dict[str, Any]],
    *,
    same_week: bool = False,
    window_days: int = CLUSTER_WINDOW_DAYS,
) -> list[list[dict[str, Any]]]:
    """Group items whose titles share tokens.

    Shared coverage stays inside one ISO week. Exclusive coverage looks across
    a short day window so a report just after Sunday still counts.
    """
    dated = [row for row in rows if row.get("_day")]
    undated = [row for row in rows if not row.get("_day")]
    ids = [row["id"] for row in dated]
    uf = _UnionFind(ids)
    by_id = {row["id"]: row for row in dated}
    for i, left in enumerate(dated):
        left_day = date.fromisoformat(left["_day"])
        for right in dated[i + 1 :]:
            right_day = date.fromisoformat(right["_day"])
            if same_week:
                if _iso_week_label(left_day) != _iso_week_label(right_day):
                    continue
            elif abs((left_day - right_day).days) > window_days:
                continue
            if _similar_titles(left, right):
                uf.union(left["id"], right["id"])
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item_id in ids:
        groups[uf.find(item_id)].append(by_id[item_id])
    clusters = list(groups.values())
    for row in undated:
        clusters.append([row])
    return clusters


def _cluster_sources(cluster: list[dict[str, Any]]) -> set[str]:
    return {str(item.get("source") or item.get("source_title") or "unknown") for item in cluster}


def _cluster_first_day(cluster: list[dict[str, Any]]) -> date | None:
    days = [date.fromisoformat(item["_day"]) for item in cluster if item.get("_day")]
    return min(days) if days else None


def _cluster_label(cluster: list[dict[str, Any]]) -> str:
    titles = [item.get("title") or "" for item in cluster]
    titles.sort(key=len)
    return titles[0] if titles else "Untitled story"


def shared_coverage(rows: list[dict[str, Any]]) -> dict[str, Any]:
    weeks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cluster in cluster_stories(rows, same_week=True):
        sources = _cluster_sources(cluster)
        if len(sources) < 2:
            continue
        first = _cluster_first_day(cluster)
        if first is None:
            continue
        week = _iso_week_label(first)
        weeks[week].append(
            {
                "label": _cluster_label(cluster),
                "week": week,
                "week_start": _week_start(first).isoformat(),
                "source_count": len(sources),
                "sources": sorted(
                    {
                        item.get("source_title") or item.get("source") or "unknown"
                        for item in cluster
                    }
                ),
                "items": [_public_item(item) for item in cluster],
            }
        )

    week_rows = []
    for week in sorted(weeks, reverse=True):
        stories = sorted(weeks[week], key=lambda row: row["label"].lower())
        week_rows.append({"week": week, "stories": stories})

    empty_reason = None
    if not rows:
        empty_reason = "No items in history yet."
    elif not week_rows:
        empty_reason = "No story this week was covered by two or more of your sources."

    return {"weeks": week_rows, "empty_reason": empty_reason}


def exclusive_coverage(rows: list[dict[str, Any]], *, now: datetime) -> dict[str, Any]:
    """Stories only one followed source covered, after a short wait for a later report."""
    today = now.date()
    listed: list[dict[str, Any]] = []
    held: list[dict[str, Any]] = []
    for cluster in cluster_stories(rows):
        sources = _cluster_sources(cluster)
        if len(sources) != 1:
            continue
        first = _cluster_first_day(cluster)
        if first is None:
            continue
        age_days = (today - first).days
        payload = {
            "label": _cluster_label(cluster),
            "week": _iso_week_label(first),
            "week_start": _week_start(first).isoformat(),
            "first_day": first.isoformat(),
            "source": next(iter(sources)),
            "source_title": cluster[0].get("source_title") or cluster[0].get("source") or "",
            "items": [_public_item(item) for item in cluster],
            "age_days": age_days,
        }
        if age_days < EXCLUSIVE_WAIT_DAYS:
            held.append(payload)
        else:
            listed.append(payload)

    listed.sort(key=lambda row: (row["first_day"], row["label"]), reverse=True)
    held.sort(key=lambda row: (row["first_day"], row["label"]), reverse=True)

    weeks: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for story in listed:
        weeks[story["week"]].append(story)
    week_rows = [{"week": week, "stories": weeks[week]} for week in sorted(weeks, reverse=True)]

    empty_reason = None
    if not rows:
        empty_reason = "No items in history yet."
    elif not listed and held:
        empty_reason = (
            f"Exclusive stories wait {EXCLUSIVE_WAIT_DAYS} days so a later report "
            "from another of your sources is not missed."
        )
    elif not listed:
        empty_reason = "No exclusive stories among your sources yet."

    return {
        "wait_days": EXCLUSIVE_WAIT_DAYS,
        "weeks": week_rows,
        "held": held,
        "empty_reason": empty_reason,
    }


def compact_history_item(item: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    current = toronto_now(now)
    day = item.get("_day")
    if not day:
        parsed = item_day(item, now=current)
        day = parsed.isoformat() if parsed else None
    return {
        "id": item.get("id"),
        "title": item.get("title") or "",
        "url": item.get("url") or "",
        "source": item.get("source") or "",
        "source_title": item.get("source_title") or item.get("source") or "",
        "kind": item.get("kind") or "article",
        "state": item.get("state") or "",
        "published_at": item.get("published_at") or "",
        "day": day,
    }


def history_item_list(
    store: StateStore,
    *,
    now: datetime | None = None,
    expand: bool = False,
    state: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Compact default item list. Stored items are never dropped."""
    current = toronto_now(now)
    rows = history_items(store)
    counts = {name: 0 for name in ("unseen", "shown", "read", "skipped", "saved")}
    for row in rows:
        key = row.get("state") or "unseen"
        counts[key] = counts.get(key, 0) + 1
    wanted = (state or "").strip()
    filtered = [row for row in rows if row.get("state") == wanted] if wanted else rows
    cap = limit
    if cap is None:
        cap = None if expand else HISTORY_RECENT_LIMIT
    sliced = filtered if cap is None else filtered[: max(0, cap)]
    compact = cap is not None and len(filtered) > len(sliced)
    return {
        "history": [compact_history_item(row, now=current) for row in sliced],
        "item_count": len(rows),
        "matched_count": len(filtered),
        "returned_count": len(sliced),
        "counts": counts,
        "compact": compact,
        "filter_state": wanted,
        "recent_limit": HISTORY_RECENT_LIMIT,
        "expand": bool(expand) or cap is None,
    }


def history_views(store: StateStore, *, now: datetime | None = None) -> dict[str, Any]:
    current = toronto_now(now)
    rows = _history_rows(store, now=current)
    days = _dated_days(rows)
    item_count = len(rows)
    enough = len(days) >= MIN_CHART_DAYS and item_count >= MIN_CHART_ITEMS
    empty_reason = None
    if item_count == 0:
        empty_reason = "No items in history yet. Build an edition after adding sources."
    elif not enough:
        empty_reason = "History is still short. Volume, consistency, and trend need more days and items."

    return {
        "timezone": READER_TZ,
        "as_of": current.isoformat(),
        "item_count": item_count,
        "day_count": len(days),
        "enough_history": enough,
        "empty_reason": empty_reason,
        "topic_volume": topic_volume(rows),
        "sources": source_history(store, rows, now=current),
        "shared": shared_coverage(rows),
        "exclusive": exclusive_coverage(rows, now=current),
        "story_preview_limit": STORY_PREVIEW_LIMIT,
    }
