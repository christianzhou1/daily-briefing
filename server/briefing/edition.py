"""Build a finite morning edition from unseen items.

The reader picks a finite newest-first slate, lays out plain cards and real
multi-item groups, optionally adds short editor's notes, cites the slate, and
adds per-source catch-up for items not on the slate.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from briefing.coming_up import coming_up_from_items, parse_today
from briefing.config import CuratorConfig
from briefing.edition_categories import resolve_categorizer
from briefing.edition_editor_notes import default_note_writer
from briefing.edition_layout import (
    apply_layout_notes,
    build_category_sections,
    build_edition_layout,
    layout_from_sections,
    layout_is_current,
    layout_slate_item_ids,
    section_wants_note,
    writes_reports,
)
from briefing.edition_reports import REPORT_VERSION
from briefing.repo.state import StateStore
from briefing.skip_memory import candidate_items

READER_TZ = "America/Toronto"


def edition_date_now(now: datetime | None = None) -> str:
    current = now.astimezone(ZoneInfo(READER_TZ)) if now else datetime.now(ZoneInfo(READER_TZ))
    return current.date().isoformat()


def _note_writer_arg(*, namer: Any = None, note_writer: Any = None) -> Any:
    if note_writer is not None:
        return note_writer
    if namer is False:
        return False
    if callable(namer):
        return namer
    return None


def group_items(
    items: list[dict[str, Any]],
    *,
    store: StateStore | None = None,
    edition_date: str | None = None,
    recent_items: list[dict[str, Any]] | None = None,
    namer: Any = None,
    note_writer: Any = None,
    categorizer: Any = None,
) -> dict[str, Any]:
    """Lay out a picked slate into sections and headed groups. Selection runs first."""
    return build_edition_layout(
        items,
        store=store,
        edition_date=edition_date,
        recent_items=recent_items,
        note_writer=_note_writer_arg(namer=namer, note_writer=note_writer),
        categorizer=categorizer,
    )


def catch_up_lines(store: StateStore, slate_ids: set[str]) -> list[dict[str, Any]]:
    lines = []
    for source in store.subscriptions():
        unseen = [
            item
            for item_id, item in store.data["items"].items()
            if item.get("source") == source["id"]
            and store.state_of(item_id) == "unseen"
            and item_id not in slate_ids
        ]
        if not unseen:
            continue
        title = source.get("title") or source["id"]
        count = len(unseen)
        noun = "item" if count == 1 else "items"
        lines.append(
            {
                "source_id": source["id"],
                "source_title": title,
                "unseen_count": count,
                "line": f"{title}: {count} unseen {noun} not on today's slate.",
            }
        )
    return lines


def recorded_gaps(store: StateStore, edition_date: str, catch_up: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A skipped fetch with no catch-up is a recorded gap, not a silent drop."""
    catch_sources = {row["source_id"] for row in catch_up}
    gaps = []
    for gap in store.data.get("gaps") or []:
        if gap.get("date") not in {None, edition_date}:
            continue
        source_id = gap.get("source")
        unseen = any(
            item.get("source") == source_id and store.state_of(item_id) == "unseen"
            for item_id, item in store.data["items"].items()
        )
        if unseen or source_id in catch_sources:
            continue
        gaps.append(gap)
    return gaps


def cite_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "id": item["id"],
            "title": item.get("title") or "",
            "url": item.get("url") or "",
            "source": item.get("source_title") or item.get("source") or "",
            "kind": item.get("kind") or "article",
        }
        for item in items
    ]


def _edition_has_editor_notes(edition: dict[str, Any]) -> bool:
    layout = edition.get("layout") or {}
    if str(layout.get("editor_note") or "").strip():
        return True
    for section in layout.get("sections") or []:
        if str(section.get("editor_note") or "").strip():
            return True
    return False


def _edition_notes_complete(edition: dict[str, Any]) -> bool:
    layout = edition.get("layout") or {}
    sections = list(layout.get("sections") or [])
    noted = [section for section in sections if section_wants_note(section)]
    if noted:
        return all(str(section.get("editor_note") or "").strip() for section in noted)
    if len(sections) == 1 and sections[0].get("kind") == "plain":
        return bool(
            str(layout.get("editor_note") or edition.get("editor_note") or "").strip()
        )
    return _edition_has_editor_notes(edition)


def _edition_has_layout_sections(edition: dict[str, Any]) -> bool:
    layout = edition.get("layout") or {}
    return bool(layout.get("sections"))


def enrich_stored_edition(
    edition: dict[str, Any],
    *,
    store: StateStore | None = None,
    edition_date: str | None = None,
    note_writer: Any = None,
    categorizer: Any = None,
) -> tuple[dict[str, Any], bool]:
    """Attach layout and/or notes to a stored edition without changing its slate."""
    slate = list(edition.get("items") or [])
    if not slate:
        return edition, False

    has_layout = _edition_has_layout_sections(edition)
    has_notes = _edition_has_editor_notes(edition)
    notes_complete = _edition_notes_complete(edition)
    writer = _note_writer_arg(note_writer=note_writer)

    # A fallback or outdated layout gets another chance at model grouping.
    # A current categorized layout is final for that edition.
    if not layout_is_current(edition.get("layout") or {}):
        sections = build_category_sections(slate, resolve_categorizer(categorizer, writer))
        if sections is not None:
            layout = layout_from_sections(
                sections, slate, note_writer=writer, categorized=True
            )
            return {**edition, "layout": layout, "groups": layout["groups"], "editor_note": ""}, True

    # Older notes become cited reports; the slate and groups stay as they are.
    stored = edition.get("layout") or {}
    if layout_is_current(stored) and stored.get("report_version") != REPORT_VERSION:
        reporter = default_note_writer() if writer is None else writer
        if writes_reports(reporter):
            sections, _ = apply_layout_notes(
                list(stored.get("sections") or []), note_writer=reporter, rewrite=True
            )
            if any(row.get("report") for row in sections):
                layout = {
                    **stored,
                    "sections": sections,
                    "groups": [row for row in sections if row.get("kind") == "group"],
                    "report_version": REPORT_VERSION,
                }
                return {**edition, "layout": layout, "groups": layout["groups"]}, True
            return edition, False

    if has_layout and notes_complete:
        return edition, False

    updated = dict(edition)
    if not has_layout:
        layout = build_edition_layout(
            slate,
            store=store,
            edition_date=edition_date,
            note_writer=False if has_notes else writer,
            categorizer=False,
        )
        if has_notes:
            layout = dict(layout)
            preserved = str(
                (edition.get("layout") or {}).get("editor_note")
                or edition.get("editor_note")
                or ""
            ).strip()
            layout["editor_note"] = preserved
        updated["layout"] = layout
        updated["groups"] = layout.get("groups") or []
        updated["editor_note"] = layout.get("editor_note") or ""
    elif not notes_complete:
        layout = dict(edition.get("layout") or {})
        sections, edition_note = apply_layout_notes(
            list(layout.get("sections") or []), note_writer=writer
        )
        if not edition_note:
            edition_note = str(
                layout.get("editor_note") or edition.get("editor_note") or ""
            ).strip()
        layout["sections"] = sections
        layout["editor_note"] = edition_note
        layout["groups"] = [row for row in sections if row.get("kind") == "group"]
        updated["layout"] = layout
        updated["groups"] = layout["groups"]
        updated["editor_note"] = edition_note

    expected_ids = [item["id"] for item in slate]
    found_ids = layout_slate_item_ids(updated.get("layout") or {})
    if sorted(found_ids) != sorted(expected_ids):
        return edition, False

    return updated, True


def pick_reader_slate(items: list[dict[str, Any]], config: CuratorConfig) -> list[dict[str, Any]]:
    """Newest unseen items, with the same source cap for RSS and YouTube.

    The old curator fallback sorted oldest first, which buried today's articles
    under older videos. The morning reader wants the current mix.
    """
    ordered = sorted(items, key=lambda item: item.get("published_at") or "", reverse=True)
    picked: list[dict[str, Any]] = []
    source_counts: dict[str, int] = {}

    def try_add(item: dict[str, Any]) -> bool:
        source = item.get("source") or "unknown"
        if source_counts.get(source, 0) >= config.source_cap:
            return False
        if any(row["id"] == item["id"] for row in picked):
            return False
        picked.append(item)
        source_counts[source] = source_counts.get(source, 0) + 1
        return True

    def newest_per_source(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        chosen = []
        seen: set[str] = set()
        for item in rows:
            source = item.get("source") or "unknown"
            if source in seen:
                continue
            seen.add(source)
            chosen.append(item)
        return chosen

    videos = newest_per_source([item for item in ordered if item.get("kind") == "video"])
    others = newest_per_source([item for item in ordered if item.get("kind") != "video"])
    # Alternate so a long RSS catalog cannot fill the slate before YouTube.
    while (videos or others) and len(picked) < config.item_cap:
        if others:
            try_add(others.pop(0))
        if videos and len(picked) < config.item_cap:
            try_add(videos.pop(0))

    for item in ordered:
        if len(picked) >= config.item_cap:
            break
        try_add(item)
    return picked[: config.item_cap]


def build_edition(
    store: StateStore,
    *,
    edition_date: str | None = None,
    calendar_events: list[dict[str, Any]] | None = None,
    namer: Any = None,
    note_writer: Any = None,
    categorizer: Any = None,
) -> dict[str, Any]:
    edition_date = edition_date or edition_date_now()
    existing = store.data["editions"].get(edition_date)
    if existing:
        enriched, changed = enrich_stored_edition(
            existing,
            store=store,
            edition_date=edition_date,
            note_writer=_note_writer_arg(namer=namer, note_writer=note_writer),
            categorizer=categorizer,
        )
        if changed:
            store.data["editions"][edition_date] = enriched
            store.save()
        return enriched

    candidates = candidate_items(store)
    pool_size = len(candidates)
    config = CuratorConfig(
        timezone=READER_TZ,
        min_items=min(5, pool_size) if pool_size else 0,
        item_cap=12,
        require_inspected_ids=False,
    )
    if pool_size == 0:
        slate = []
        theme = "No new items this morning."
        gist = "Every saved source was checked. There are no unseen items to put on the slate."
    else:
        picked = pick_reader_slate(candidates, config)
        slate = []
        for item in picked:
            row = dict(item)
            row["why"] = row.get("title") or ""
            row["state"] = store.state_of(row["id"])
            slate.append(row)
        theme = "Morning edition"
        gist = f"Today's slate has {len(slate)} items from your saved sources."
    slate_ids = {item["id"] for item in slate}
    catch_up = catch_up_lines(store, slate_ids)
    gaps = recorded_gaps(store, edition_date, catch_up)

    # Coming Up scans stored items from the user's sources, not only the slate,
    # so a date named in an item still appears if that item was catch-up.
    dated_items = [
        dict(item, id=item_id)
        for item_id, item in store.data["items"].items()
        if store.state_of(item_id) != "skipped"
    ]
    coming = coming_up_from_items(dated_items, today=parse_today(edition_date))
    events = calendar_events if calendar_events is not None else list(store.data.get("calendar_events") or [])
    coming = attach_calendar(coming, events)

    layout = group_items(
        slate,
        store=store,
        edition_date=edition_date,
        namer=namer,
        note_writer=note_writer,
        categorizer=categorizer,
    )
    edition = {
        "edition_date": edition_date,
        "status": "ready",
        "theme": theme,
        "gist": gist,
        "layout": layout,
        "groups": layout.get("groups") or [],
        "editor_note": layout.get("editor_note") or "",
        "items": slate,
        "citations": cite_items(slate),
        "catch_up": catch_up,
        "gaps": gaps,
        "coming_up": coming,
        "opened": False,
    }
    store.data["editions"][edition_date] = edition
    store.save()
    return edition


def attach_calendar(coming: list[dict[str, Any]], events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_date: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        day = str(event.get("date") or event.get("start") or "")[:10]
        if day:
            by_date[day].append(event)
    attached = []
    for row in coming:
        matches = by_date.get(row["date"], [])
        attached.append(
            {
                **row,
                "on_calendar": bool(matches),
                "calendar_matches": [
                    {"id": ev.get("id"), "title": ev.get("title") or ev.get("summary") or ""}
                    for ev in matches
                ],
            }
        )
    return attached
