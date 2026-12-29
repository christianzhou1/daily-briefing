from __future__ import annotations

from pathlib import Path

import pytest

from briefing.config import CuratorConfig
from briefing.edition import build_edition, group_items, pick_reader_slate
from briefing.edition_categories import validate_categories
from briefing.edition_editor_notes import try_cited_note
from briefing.edition_layout import layout_slate_item_ids
from briefing.repo.state import StateStore
from briefing.skip_memory import candidate_items
from tests.test_edition_groups import (
    CUBA_BLOOMBERG,
    CUBA_GUARDIAN,
    HISTORY_PACK,
    PAYWALLED,
    SINGLETON,
    _seed_grouping_store,
    _store,
)

SLATE = [SINGLETON, CUBA_GUARDIAN, PAYWALLED, CUBA_BLOOMBERG]
GOOD = {
    "categories": [{"label": "World", "item_ids": ["cuba-b", "cuba-g"]}],
    "uncategorized_ids": ["paywall", "harbor"],
}
LEFTOVER_NOTE = "Harbor repairs start after the holiday. Markets wait on a closed briefing."


def _writer(payload):
    ids = [item["id"] for item in payload["items"]]
    if payload["scope"] == "uncategorized":
        return {"editor_note": LEFTOVER_NOTE, "cited_ids": ids}
    return {"editor_note": "Cuba restored power after the blackout.", "cited_ids": ids}


def test_categories_lead_and_leftovers_get_a_cited_note():
    layout = group_items(SLATE, categorizer=lambda _p: GOOD, note_writer=_writer)
    assert layout["grouping"] == "category"
    group, plain = layout["sections"]
    assert group["label"] == "World"
    assert group["item_ids"] == ["cuba-g", "cuba-b"]
    assert group["editor_note"]
    assert plain["kind"] == "plain" and "label" not in plain
    assert [item["id"] for item in plain["items"]] == ["harbor", "paywall"]
    assert plain["editor_note"] == LEFTOVER_NOTE
    assert sorted(plain["cited_ids"]) == ["harbor", "paywall"]
    assert sorted(layout_slate_item_ids(layout)) == sorted(i["id"] for i in SLATE)


def test_leftover_note_cites_only_the_items_it_uses():
    def partial(payload):
        if payload["scope"] == "uncategorized":
            return {"editor_note": "Harbor repairs start.", "cited_ids": ["harbor"]}
        return _writer(payload)

    layout = group_items(SLATE, categorizer=lambda _p: GOOD, note_writer=partial)
    plain = layout["sections"][-1]
    assert plain["editor_note"] == "Harbor repairs start."
    assert plain["cited_ids"] == ["harbor"]
    assert len(plain["items"]) == 2


def test_focused_story_leads_general_categories():
    raw = {
        "categories": [
            {"label": "Pop Culture", "kind": "category", "item_ids": ["harbor", "paywall"]},
            {"label": "Cuba's 2026 Blackout: Power Returns", "kind": "story", "item_ids": ["cuba-g", "cuba-b"]},
        ],
        "uncategorized_ids": [],
    }
    seen = {}

    def writer(payload):
        seen[payload["heading"]] = payload["group_kind"]
        return {"editor_note": "", "cited_ids": []}

    layout = group_items(SLATE, categorizer=lambda _p: raw, note_writer=writer)
    assert [g["grouping"] for g in layout["groups"]] == ["focused", "category"]
    assert seen == {"Cuba's 2026 Blackout: Power Returns": "story", "Pop Culture": "category"}


class _CheckedWriter:
    def __init__(self, *notes, verdict=""):
        self.notes = list(notes)
        self.verdict = verdict
        self.requests = []

    def __call__(self, payload):
        self.requests.append(payload)
        note = self.notes.pop(0) if len(self.notes) > 1 else self.notes[0]
        return {"editor_note": note, "cited_ids": ["cuba-g"]}

    def check(self, note, items):
        assert [item["id"] for item in items] == ["cuba-g"]
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


LIVELY = "The lights are finally back on in Cuba, and the relief is palpable."


def _checked(writer):
    return try_cited_note({"scope": "group"}, [CUBA_GUARDIAN, CUBA_BLOOMBERG], note_writer=writer)


def test_checked_lively_note_is_kept():
    assert _checked(_CheckedWriter(LIVELY)) == (LIVELY, ["cuba-g"])


@pytest.mark.parametrize(
    "note",
    [
        "Cuba sat in the dark for 72 hours.",
        'Officials called the Cuba blackout "a total disaster".',
        "Nothing here relates whatsoever.",
    ],
)
def test_ungrounded_details_are_rejected_before_the_check(note):
    writer = _CheckedWriter(note, LIVELY)
    assert _checked(writer)[0] == LIVELY
    assert writer.requests[1]["rejected_note"] == note


def test_note_rejected_by_checker_is_dropped_after_retries():
    writer = _CheckedWriter(LIVELY, verdict="invented event")
    assert _checked(writer) == ("", [])
    assert len(writer.requests) == 3


def test_failed_checker_falls_back_to_strict_wording():
    assert _checked(_CheckedWriter(LIVELY, verdict=RuntimeError("down"))) == ("", [])
    plain = "Cuba restored power after the blackout."
    assert _checked(_CheckedWriter(plain, verdict=RuntimeError("down")))[0] == plain


def test_single_item_category_joins_leftovers():
    raw = {
        "categories": GOOD["categories"] + [{"label": "Business", "item_ids": ["paywall"]}],
        "uncategorized_ids": ["harbor"],
    }
    layout = group_items(SLATE, categorizer=lambda _p: raw, note_writer=False)
    assert [g["label"] for g in layout["groups"]] == ["World"]
    assert len(layout["sections"][-1]["items"]) == 2


def test_no_categories_keeps_one_plain_note():
    raw = {"categories": [], "uncategorized_ids": ["harbor", "paywall"]}
    layout = group_items([SINGLETON, PAYWALLED], categorizer=lambda _p: raw, note_writer=_writer)
    assert layout["editor_note"] == ""
    assert layout["sections"][0]["editor_note"] == LEFTOVER_NOTE


@pytest.mark.parametrize(
    "raw",
    [
        {**GOOD, "uncategorized_ids": ["harbor"]},
        {**GOOD, "uncategorized_ids": ["harbor", "paywall", "cuba-g"]},
        {**GOOD, "uncategorized_ids": ["harbor", "paywall", "invented"]},
        {**GOOD, "categories": [{"label": "Other", "item_ids": ["cuba-g", "cuba-b"]}]},
        {**GOOD, "categories": [{"label": "", "item_ids": ["cuba-g", "cuba-b"]}]},
        {
            "categories": [
                {"label": "World", "item_ids": ["cuba-g", "cuba-b"]},
                {"label": "world", "item_ids": ["harbor", "paywall"]},
            ],
            "uncategorized_ids": [],
        },
        {**GOOD, "categories": [{**GOOD["categories"][0], "kind": "weird"}]},
        {"categories": "World"},
        ["not", "an", "object"],
    ],
)
def test_invalid_categories_fall_back(raw):
    assert validate_categories(raw, SLATE)
    fallback = group_items(SLATE, recent_items=HISTORY_PACK, namer=False)
    layout = group_items(SLATE, recent_items=HISTORY_PACK, categorizer=lambda _p: raw)
    assert layout == fallback


def test_failed_call_and_missing_key_fall_back():
    def boom(_payload):
        raise RuntimeError("model down")

    fallback = group_items(SLATE, recent_items=HISTORY_PACK, namer=False)
    assert group_items(SLATE, recent_items=HISTORY_PACK, categorizer=boom) == fallback
    assert group_items(SLATE, recent_items=HISTORY_PACK) == fallback


def _split(payload):
    ids = [item["id"] for item in payload["items"]]
    return {
        "categories": [{"label": "World", "item_ids": ids[:2]}],
        "uncategorized_ids": ids[2:],
    }


def test_categories_are_cached_and_slate_is_unchanged(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    config = CuratorConfig(item_cap=12, min_items=5, require_inspected_ids=False)
    expected = [i["id"] for i in pick_reader_slate(candidate_items(store), config)]

    edition = build_edition(store, edition_date="2026-12-29", categorizer=_split)
    assert [i["id"] for i in edition["items"]] == expected

    calls = []
    again = build_edition(
        StateStore(store.path),
        edition_date="2026-12-29",
        categorizer=lambda p: calls.append(p) or _split(p),
    )
    assert not calls
    assert again["layout"]["sections"] == edition["layout"]["sections"]


def test_stored_fallback_layout_is_upgraded_in_place(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    first = build_edition(store, edition_date="2026-12-29", namer=False)
    again = build_edition(store, edition_date="2026-12-29", categorizer=_split)
    assert again["layout"]["grouping"] == "category"
    assert again["groups"][0]["label"] == "World"
    assert [i["id"] for i in again["items"]] == [i["id"] for i in first["items"]]


def test_outdated_categories_are_regrouped_on_the_same_slate(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    first = build_edition(store, edition_date="2026-12-29", categorizer=_split)
    del store.data["editions"]["2026-12-29"]["layout"]["version"]
    store.save()

    kept = build_edition(store, edition_date="2026-12-29", categorizer=lambda _p: {})
    assert kept["groups"][0]["label"] == "World"

    def focused(payload):
        raw = _split(payload)
        raw["categories"][0].update(label="The Big Story", kind="story")
        return raw

    again = build_edition(store, edition_date="2026-12-29", categorizer=focused)
    assert again["groups"][0]["label"] == "The Big Story"
    assert [i["id"] for i in again["items"]] == [i["id"] for i in first["items"]]
