"""Lay out a picked slate into plain cards and real multi-item groups.

Slate selection stays in `pick_reader_slate()`. A real group is either a
same-story cluster of two or more items or a refined recent topic shared by
two or more slate items. Same-story wins over a weaker keyword. Leftovers stay
as plain cards with no "Other" heading.
"""

from __future__ import annotations

from typing import Any

from briefing.edition_editor_notes import (
    edition_note_payload,
    group_note_payload,
    try_editor_note,
)
from briefing.edition_groups import (
    _cite_group_items,
    cluster_slate,
    fallback_label,
)
from briefing.edition_topic_groups import (
    assign_items_to_topics,
    banned_tokens,
    is_topic_heading,
    ranked_topics_for_slate,
    recent_history_rows,
    topic_label,
)
from briefing.repo.state import StateStore

SMALL_POOL_ITEM_CAP = 12


def _story_multi_clusters(items: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    return [cluster for cluster in cluster_slate(items) if len(cluster) >= 2]


def _topic_multi_clusters(
    remaining: list[dict[str, Any]],
    history_rows: list[dict[str, Any]],
    store: StateStore | None,
) -> list[tuple[str, list[dict[str, Any]]]]:
    banned = banned_tokens(store)
    ranked = ranked_topics_for_slate(history_rows, remaining, banned)
    buckets, _leftovers = assign_items_to_topics(remaining, ranked, banned)
    clusters: list[tuple[str, list[dict[str, Any]]]] = []
    for key, _, _ in ranked:
        cluster = buckets.get(key) or []
        if len(cluster) < 2:
            continue
        if not is_topic_heading(key, store):
            continue
        if len(cluster) == 1 and " " not in key:
            continue
        clusters.append((key, cluster))
    return clusters


def _group_record(
    index: int,
    label: str,
    cluster: list[dict[str, Any]],
    *,
    grouping: str,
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
        "kind": "group",
        "id": f"g{index}",
        "label": label,
        "editor_note": "",
        "item_ids": [item["id"] for item in cluster],
        "items": cluster,
        "sources": sources,
        "kinds": kinds,
        "citations": _cite_group_items(cluster),
        "grouping": grouping,
    }


def assign_real_groups(
    slate: list[dict[str, Any]],
    history_rows: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
) -> dict[str, dict[str, Any]]:
    """Map item id -> group record for multi-item groups only."""
    by_item: dict[str, dict[str, Any]] = {}
    assigned: set[str] = set()
    group_index = 1

    for cluster in _story_multi_clusters(slate):
        label = fallback_label(cluster)
        record = _group_record(group_index, label, cluster, grouping="story")
        group_index += 1
        for item in cluster:
            assigned.add(item["id"])
            by_item[item["id"]] = record

    remaining = [item for item in slate if item["id"] not in assigned]
    for key, cluster in _topic_multi_clusters(remaining, history_rows, store):
        cluster = [item for item in cluster if item["id"] not in assigned]
        if len(cluster) < 2:
            continue
        record = _group_record(group_index, topic_label(key), cluster, grouping="topic")
        group_index += 1
        for item in cluster:
            assigned.add(item["id"])
            by_item[item["id"]] = record

    return by_item


def build_layout_sections(
    slate: list[dict[str, Any]],
    history_rows: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
) -> list[dict[str, Any]]:
    by_item = assign_real_groups(slate, history_rows, store=store)
    sections: list[dict[str, Any]] = []
    plain_buffer: list[dict[str, Any]] = []
    emitted_groups: set[str] = set()

    def flush_plain() -> None:
        nonlocal plain_buffer
        if plain_buffer:
            sections.append({"kind": "plain", "items": list(plain_buffer)})
            plain_buffer = []

    for item in slate:
        record = by_item.get(item["id"])
        if record is None:
            plain_buffer.append(item)
            continue
        group_id = record["id"]
        if group_id in emitted_groups:
            continue
        flush_plain()
        sections.append(record)
        emitted_groups.add(group_id)

    flush_plain()
    if not sections and slate:
        sections.append({"kind": "plain", "items": list(slate)})
    return sections


def apply_layout_notes(
    sections: list[dict[str, Any]],
    *,
    note_writer: Any = None,
) -> tuple[list[dict[str, Any]], str]:
    """Attach editor notes. Returns sections and edition-level note."""
    edition_note = ""
    all_plain = len(sections) == 1 and sections[0].get("kind") == "plain"
    slate_items = []
    for section in sections:
        if section.get("kind") == "plain":
            slate_items.extend(section.get("items") or [])
        elif section.get("kind") == "group":
            slate_items.extend(section.get("items") or [])

    updated: list[dict[str, Any]] = []
    for section in sections:
        row = dict(section)
        if row.get("kind") == "group":
            existing = str(row.get("editor_note") or "").strip()
            if existing:
                row["editor_note"] = existing
            else:
                items = row.get("items") or []
                note = try_editor_note(
                    group_note_payload(str(row["id"]), items),
                    items,
                    note_writer=note_writer,
                )
                row["editor_note"] = note
        updated.append(row)

    if all_plain:
        items = updated[0].get("items") or []
        edition_note = try_editor_note(
            edition_note_payload(items),
            items,
            note_writer=note_writer,
        )

    return updated, edition_note


def build_edition_layout(
    slate: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
    edition_date: str | None = None,
    recent_items: list[dict[str, Any]] | None = None,
    note_writer: Any = None,
) -> dict[str, Any]:
    if recent_items is not None:
        history_rows = recent_items
    elif store is not None and edition_date:
        history_rows = recent_history_rows(store, edition_date)
    else:
        history_rows = list(slate)

    sections = build_layout_sections(slate, history_rows, store=store)
    sections, edition_note = apply_layout_notes(sections, note_writer=note_writer)
    headed = [section for section in sections if section.get("kind") == "group"]
    return {
        "sections": sections,
        "editor_note": edition_note,
        "groups": headed,
        "small_pool": len(slate) <= SMALL_POOL_ITEM_CAP,
    }


def layout_slate_item_ids(layout: dict[str, Any]) -> list[str]:
    seen: list[str] = []
    for section in layout.get("sections") or []:
        for item in section.get("items") or []:
            seen.append(item["id"])
    return seen