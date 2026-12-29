"""Lay out a picked slate into plain cards and real multi-item groups.

Slate selection stays in `pick_reader_slate()`. When a model is available, it
forms focused groups for shared stories and general categories for loosely
related items. Any leftover items follow as plain cards under one cited note.

Without a model, or when its answer is unusable, a real group is either a
same-story cluster of two or more items or a refined recent topic shared by
two or more slate items. Same-story wins over a weaker keyword. Leftovers stay
as plain cards with no "Other" heading.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

from briefing.edition_categories import STORY_KIND, categorize_slate, resolve_categorizer
from briefing.edition_editor_notes import (
    default_note_writer,
    edition_note_payload,
    group_note_payload,
    try_cited_note,
    try_editor_note,
    uncategorized_note_payload,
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
from briefing.edition_reports import REPORT_VERSION, try_report
from briefing.repo.state import StateStore

SMALL_POOL_ITEM_CAP = 12
CATEGORY_GROUPING = "category"
FOCUSED_GROUPING = "focused"
# Raise this when the grouping or note style changes, so stored editions regroup.
CATEGORY_LAYOUT_VERSION = 2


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


def build_category_sections(
    slate: list[dict[str, Any]],
    categorizer: Any,
) -> list[dict[str, Any]] | None:
    """Focused stories, then categories, then leftovers with no heading."""
    result = categorize_slate(slate, categorizer)
    if result is None:
        return None
    categories, leftover = result
    sections = [
        _group_record(
            index,
            label,
            members,
            grouping=FOCUSED_GROUPING if kind == STORY_KIND else CATEGORY_GROUPING,
        )
        for index, (label, kind, members) in enumerate(categories, start=1)
    ]
    if leftover:
        sections.append(
            {
                "kind": "plain",
                "uncategorized": True,
                "editor_note": "",
                "cited_ids": [],
                "items": leftover,
            }
        )
    return sections


def _section_note_payload(section: dict[str, Any]) -> dict[str, Any] | None:
    items = section.get("items") or []
    if section.get("kind") == "group":
        payload = group_note_payload(str(section["id"]), items)
        if section.get("grouping") in (FOCUSED_GROUPING, CATEGORY_GROUPING):
            payload["heading"] = section.get("label") or ""
            payload["group_kind"] = (
                STORY_KIND if section["grouping"] == FOCUSED_GROUPING else "category"
            )
        return payload
    if section.get("uncategorized"):
        return uncategorized_note_payload(items)
    return None


def section_wants_note(section: dict[str, Any]) -> bool:
    return section.get("kind") == "group" or bool(section.get("uncategorized"))


def writes_reports(writer: Any) -> bool:
    return callable(getattr(writer, "write_report", None))


def apply_layout_notes(
    sections: list[dict[str, Any]],
    *,
    rewrite: bool = False,
    note_writer: Any = None,
) -> tuple[list[dict[str, Any]], str]:
    """Attach editor notes. Returns sections and edition-level note."""
    edition_note = ""
    all_plain = (
        len(sections) == 1
        and sections[0].get("kind") == "plain"
        and not sections[0].get("uncategorized")
    )
    writer = default_note_writer() if note_writer is None else note_writer
    writer = writer or False

    def fill(section: dict[str, Any]) -> dict[str, Any]:
        row = dict(section)
        payload = _section_note_payload(row)
        if payload is None:
            return row
        existing = str(row.get("editor_note") or "").strip()
        if existing:
            row["editor_note"] = existing
            if not rewrite or row.get("report"):
                return row
        if writes_reports(writer):
            report = try_report(payload, row.get("items") or [], writer)
            if report:
                row["report"] = report
                row["editor_note"] = " ".join(s["text"] for s in report)
                row["cited_ids"] = list(
                    dict.fromkeys(i for s in report for i in s["cited_ids"])
                )
                return row
            if existing:
                return row
        note, cited_ids = try_cited_note(
            payload, row.get("items") or [], note_writer=writer
        )
        row["editor_note"] = note
        if row.get("uncategorized"):
            row["cited_ids"] = cited_ids
        return row

    if len(sections) > 1 and writer:
        with ThreadPoolExecutor(max_workers=6) as pool:
            updated = list(pool.map(fill, sections))
    else:
        updated = [fill(section) for section in sections]

    if all_plain:
        items = updated[0].get("items") or []
        edition_note = try_editor_note(
            edition_note_payload(items),
            items,
            note_writer=writer,
        )

    return updated, edition_note


def layout_from_sections(
    sections: list[dict[str, Any]],
    slate: list[dict[str, Any]],
    *,
    note_writer: Any = None,
    categorized: bool = False,
) -> dict[str, Any]:
    sections, edition_note = apply_layout_notes(sections, note_writer=note_writer)
    layout = {
        "sections": sections,
        "editor_note": edition_note,
        "groups": [section for section in sections if section.get("kind") == "group"],
        "small_pool": len(slate) <= SMALL_POOL_ITEM_CAP,
    }
    if categorized:
        layout["grouping"] = CATEGORY_GROUPING
        layout["version"] = CATEGORY_LAYOUT_VERSION
        layout["report_version"] = REPORT_VERSION
    return layout


def layout_is_current(layout: dict[str, Any]) -> bool:
    return (
        layout.get("grouping") == CATEGORY_GROUPING
        and layout.get("version") == CATEGORY_LAYOUT_VERSION
    )


def build_edition_layout(
    slate: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
    edition_date: str | None = None,
    recent_items: list[dict[str, Any]] | None = None,
    note_writer: Any = None,
    categorizer: Any = None,
) -> dict[str, Any]:
    sections = build_category_sections(slate, resolve_categorizer(categorizer, note_writer))
    if sections is not None:
        return layout_from_sections(
            sections, slate, note_writer=note_writer, categorized=True
        )

    if recent_items is not None:
        history_rows = recent_items
    elif store is not None and edition_date:
        history_rows = recent_history_rows(store, edition_date)
    else:
        history_rows = list(slate)

    sections = build_layout_sections(slate, history_rows, store=store)
    return layout_from_sections(sections, slate, note_writer=note_writer)


def layout_slate_item_ids(layout: dict[str, Any]) -> list[str]:
    seen: list[str] = []
    for section in layout.get("sections") or []:
        for item in section.get("items") or []:
            seen.append(item["id"])
    return seen