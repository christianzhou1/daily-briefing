"""Group a picked slate using recent topic volume from stored history.

Slate selection runs first in `pick_reader_slate()`. This module only assigns
those items to headings derived from keywords in stored items over the last few
calendar days in America/Toronto (see RECENT_WINDOW_DAYS). No embeddings, no
LLM, and topic volume does not pick or reorder slate items.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any

from briefing.edition_groups import _cite_group_items
from briefing.history import STOPWORDS, item_day, tokenize
from briefing.repo.state import StateStore
from briefing.skip_memory import history_items
from zoneinfo import ZoneInfo

READER_TZ = "America/Toronto"
# Inclusive window: edition day and the prior RECENT_WINDOW_DAYS - 1 days.
RECENT_WINDOW_DAYS = 5
OTHER_LABEL = "Other"
MAX_KEPT_TOPICS = 24

# Headline glue that History keeps for charts but should not become edition headings.
GENERIC_HEADLINE_WORDS = frozenset(
    """
    update updates latest breaking reports report reported reporting face faces facing
    plan plans planned officials official said says amid after before during under over
    into across around nearly almost still just back set take takes taking makes made make
    chief top high low large small major minor local national global world next last first
    able unable continue continues continued expected expect expects expected expecting
    best worst better worse time times future futures like likes it's its thing things way
    ways people year years month months day days today tonight week weeks read reads watch
    watching video videos show shows episode episodes new news part parts full live
    attack along don due storie stories
    """.split()
)

PHRASE_RE = re.compile(r"\s+")


def _edition_day(edition_date: str) -> date:
    return date.fromisoformat(edition_date)


def source_name_tokens(store: StateStore) -> set[str]:
    banned: set[str] = set()
    for sub in store.subscriptions():
        banned.update(tokenize(str(sub.get("title") or "")))
        banned.update(tokenize(str(sub.get("id") or "").replace("-", " ")))
    return banned


def normalize_topic_token(word: str) -> str:
    """Merge simple near-duplicates such as album/albums."""
    lower = word.lower()
    if (
        lower.endswith("s")
        and len(lower) > 4
        and not lower.endswith("ss")
        and not lower.endswith("us")
    ):
        return lower[:-1]
    return lower


def banned_tokens(store: StateStore | None) -> set[str]:
    banned = set(GENERIC_HEADLINE_WORDS)
    if store is not None:
        banned |= source_name_tokens(store)
    return banned


def refined_token_list(text: str, banned: set[str]) -> list[str]:
    tokens = []
    for raw in tokenize(text or ""):
        if raw.startswith("'") or raw.endswith("'"):
            continue
        token = normalize_topic_token(raw)
        if token in STOPWORDS or token in banned or token in GENERIC_HEADLINE_WORDS:
            continue
        if len(token) < 3:
            continue
        tokens.append(token)
    return tokens


def item_refined_tokens(item: dict[str, Any], banned: set[str]) -> list[str]:
    title = item.get("title") or ""
    excerpt = item.get("excerpt") or ""
    tokens = refined_token_list(title, banned)
    if excerpt and excerpt.strip() != title.strip():
        tokens.extend(refined_token_list(excerpt, banned))
    source_tokens = set(tokenize(str(item.get("source_title") or "")))
    return [t for t in tokens if t not in source_tokens]


def bigrams(tokens: list[str]) -> list[str]:
    if len(tokens) < 2:
        return []
    phrases = []
    for left, right in zip(tokens, tokens[1:]):
        phrases.append(f"{left} {right}")
    return phrases


def topic_label(topic_key: str) -> str:
    if topic_key == OTHER_LABEL:
        return OTHER_LABEL
    parts = topic_key.split()
    if len(parts) == 1:
        return parts[0].capitalize()
    return " ".join(word.capitalize() for word in parts)


class _TopicStat:
    __slots__ = ("item_ids", "sources", "is_phrase")

    def __init__(self, *, is_phrase: bool) -> None:
        self.item_ids: set[str] = set()
        self.sources: set[str] = set()
        self.is_phrase = is_phrase

    def add(self, item: dict[str, Any]) -> None:
        item_id = item["id"]
        self.item_ids.add(item_id)
        source = item.get("source") or item.get("source_title") or ""
        if source:
            self.sources.add(source)


def collect_topic_stats(
    history_rows: list[dict[str, Any]],
    banned: set[str],
) -> dict[str, _TopicStat]:
    stats: dict[str, _TopicStat] = {}
    for row in history_rows:
        tokens = item_refined_tokens(row, banned)
        seen_uni: set[str] = set()
        for token in tokens:
            if token in seen_uni:
                continue
            seen_uni.add(token)
            stats.setdefault(token, _TopicStat(is_phrase=False)).add(row)
        seen_bi: set[str] = set()
        for phrase in bigrams(tokens):
            if phrase in seen_bi:
                continue
            seen_bi.add(phrase)
            stats.setdefault(phrase, _TopicStat(is_phrase=True)).add(row)
    return stats


def topic_score(stat: _TopicStat) -> float:
    score = float(len(stat.item_ids))
    if len(stat.sources) > 1:
        score += 0.75 * (len(stat.sources) - 1)
    if stat.is_phrase:
        score += 1.25
    return score


def item_contains_topic(item: dict[str, Any], topic_key: str, banned: set[str]) -> bool:
    haystack = f"{item.get('title') or ''} {item.get('excerpt') or ''}".lower()
    haystack = PHRASE_RE.sub(" ", haystack).strip()
    if " " in topic_key:
        return topic_key in haystack
    needle = normalize_topic_token(topic_key)
    for raw in tokenize(haystack):
        if normalize_topic_token(raw) == needle:
            return True
    return False


def recent_history_rows(
    store: StateStore,
    edition_date: str,
) -> list[dict[str, Any]]:
    end = _edition_day(edition_date)
    start = end - timedelta(days=RECENT_WINDOW_DAYS - 1)
    tz = ZoneInfo(READER_TZ)
    now = datetime.combine(end, datetime.max.time(), tzinfo=tz)
    rows = []
    for row in history_items(store):
        day = item_day(row, now=now)
        if day is None or day < start or day > end:
            continue
        rows.append(row)
    return rows


def ranked_topics_for_slate(
    history_rows: list[dict[str, Any]],
    slate: list[dict[str, Any]],
    banned: set[str],
) -> list[tuple[str, _TopicStat, float]]:
    stats = collect_topic_stats(history_rows, banned)
    repeated = [
        (key, stat)
        for key, stat in stats.items()
        if len(stat.item_ids) >= 2
    ]
    repeated.sort(
        key=lambda pair: (-topic_score(pair[1]), -len(pair[1].sources), pair[0]),
    )
    kept: list[tuple[str, _TopicStat, float]] = []
    for key, stat in repeated:
        if not any(item_contains_topic(item, key, banned) for item in slate):
            continue
        kept.append((key, stat, topic_score(stat)))
        if len(kept) >= MAX_KEPT_TOPICS:
            break
    return kept


def assign_items_to_topics(
    slate: list[dict[str, Any]],
    ranked: list[tuple[str, _TopicStat, float]],
    banned: set[str],
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    topics = [key for key, _, _ in ranked]
    buckets: dict[str, list[dict[str, Any]]] = {key: [] for key in topics}
    assigned: set[str] = set()
    # Strongest topics claim matching slate items first so shared phrases stay together.
    for key in topics:
        for item in slate:
            if item["id"] in assigned:
                continue
            if item_contains_topic(item, key, banned):
                buckets[key].append(item)
                assigned.add(item["id"])
    leftovers = [item for item in slate if item["id"] not in assigned]
    return buckets, leftovers


def _group_dict(
    index: int,
    label: str,
    cluster: list[dict[str, Any]],
) -> dict[str, Any]:
    sources: list[str] = []
    kinds: list[str] = []
    seen_sources: set[str] = set()
    seen_kinds: set[str] = set()
    for item in cluster:
        source = item.get("source_title") or item.get("source") or ""
        kind = item.get("kind") or "article"
        if source and source not in seen_sources:
            seen_sources.add(source)
            sources.append(source)
        if kind not in seen_kinds:
            seen_kinds.add(kind)
            kinds.append(kind)
    return {
        "id": f"g{index}",
        "label": label,
        "cited_line": "",
        "cited_ids": [],
        "item_ids": [item["id"] for item in cluster],
        "items": cluster,
        "sources": sources,
        "kinds": kinds,
        "citations": _cite_group_items(cluster),
        "naming": "topic",
    }


def build_topic_groups(
    slate: list[dict[str, Any]],
    history_rows: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
) -> list[dict[str, Any]]:
    if not slate:
        return []
    banned = banned_tokens(store)
    ranked = ranked_topics_for_slate(history_rows, slate, banned)
    buckets, leftovers = assign_items_to_topics(slate, ranked, banned)

    groups: list[dict[str, Any]] = []
    index = 1
    for key, _, _ in ranked:
        cluster = buckets.get(key) or []
        if not cluster:
            continue
        # One slate item on a lone keyword usually is not a readable topic heading.
        if len(cluster) == 1 and " " not in key:
            leftovers.extend(cluster)
            continue
        groups.append(_group_dict(index, topic_label(key), cluster))
        index += 1

    if leftovers:
        groups.append(_group_dict(index, OTHER_LABEL, leftovers))
    elif not groups:
        groups.append(_group_dict(1, OTHER_LABEL, list(slate)))

    return groups


def group_slate_by_topic_volume(
    slate: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
    edition_date: str | None = None,
    recent_items: list[dict[str, Any]] | None = None,
    namer: Any = None,
) -> list[dict[str, Any]]:
    """Assign slate items to topic headings from recent stored history."""
    _ = namer  # Topic trial labels headings without a model.
    if recent_items is not None:
        history_rows = recent_items
    elif store is not None and edition_date:
        history_rows = recent_history_rows(store, edition_date)
    else:
        history_rows = list(slate)
    return build_topic_groups(slate, history_rows, store=store)


def is_topic_heading(topic_key: str, store: StateStore | None = None) -> bool:
    """True when topic_key would be kept as a heading (for tests)."""
    if topic_key == OTHER_LABEL:
        return True
    banned = banned_tokens(store)
    token = normalize_topic_token(topic_key)
    if token in banned or token in GENERIC_HEADLINE_WORDS or token in STOPWORDS:
        return False
    return True