from __future__ import annotations

from pathlib import Path

import pytest

from briefing.edition import build_edition, group_items
from briefing.edition_reports import item_material, parse_report, report_target_len, try_report
from briefing.repo.state import StateStore
from tests.test_edition_categories import GOOD, SLATE, _split, _writer
from tests.test_edition_groups import (
    CUBA_BLOOMBERG,
    CUBA_GUARDIAN,
    PAYWALLED,
    SINGLETON,
    _seed_grouping_store,
    _store,
)

ITEMS = [CUBA_GUARDIAN, CUBA_BLOOMBERG, SINGLETON]


def _report(text="Cuba has restored power nationwide.", cited=("cuba-g",)):
    return {"paragraphs": [[{"text": text, "cited_ids": list(cited)}]]}


class _Reporter:
    def __init__(self, *reports, verdict=""):
        self.reports = list(reports)
        self.verdict = verdict
        self.requests = []
        self.checked = []

    def __call__(self, payload):
        return _writer(payload)

    def write_report(self, _system, payload):
        self.requests.append(payload)
        if self.reports:
            return self.reports.pop(0) if len(self.reports) > 1 else self.reports[0]
        return {
            "paragraphs": [
                [{"text": item["title"] + ".", "cited_ids": [item["id"]]}]
                for item in payload["items"]
            ]
        }

    def check_report(self, _system, payload):
        self.checked.append(payload)
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


def test_every_section_gets_a_cited_report():
    layout = group_items(SLATE, categorizer=lambda _p: GOOD, note_writer=_Reporter())
    group, plain = layout["sections"]
    assert group["cited_ids"] == ["cuba-g", "cuba-b"]
    assert group["editor_note"].startswith(CUBA_GUARDIAN["title"])
    assert [row["paragraph"] for row in plain["report"]] == [0, 1]
    assert plain["cited_ids"] == ["harbor", "paywall"]


def test_check_sees_only_cited_sources():
    writer = _Reporter(_report(cited=("cuba-g", "cuba-g")))
    assert try_report({}, ITEMS, writer)[0]["cited_ids"] == ["cuba-g"]
    assert [s["id"] for s in writer.checked[0]["sources"]] == ["cuba-g"]


@pytest.mark.parametrize(
    "bad",
    [
        _report(cited=()),
        _report(cited=("paywall",)),
        _report(cited=("cuba-g", "cuba-b", "harbor")),
        _report(text="Cuba waited 72 hours."),
        _report(text='Cuba called it "a miracle".'),
        _report(text="Harbor repairs start after the holiday."),
        _report(text=""),
        {"paragraphs": []},
        {"paragraphs": "Cuba"},
        {"paragraphs": [[{"text": "Cuba. " * 400, "cited_ids": ["cuba-g"]}]]},
    ],
)
def test_invalid_report_is_rewritten_before_the_check(bad):
    writer = _Reporter(bad, _report())
    assert try_report({}, ITEMS, writer) == parse_report(_report())
    assert writer.requests[1]["rejected_report"] == bad
    assert len(writer.checked) == 1


def test_failed_fact_check_falls_back_to_short_note():
    writer = _Reporter(verdict="sentence 1 invents a detail")
    assert try_report({}, ITEMS, writer) == []
    assert len(writer.requests) == 3
    assert try_report({}, ITEMS, _Reporter(verdict=RuntimeError("down"))) == []
    layout = group_items(SLATE, categorizer=lambda _p: GOOD, note_writer=writer)
    assert "report" not in layout["groups"][0]
    assert layout["groups"][0]["editor_note"]


def test_length_scales_with_material():
    rich = {**CUBA_GUARDIAN, "body": "Officials described the repairs. " * 40}
    assert report_target_len([rich, CUBA_BLOOMBERG]) > report_target_len(ITEMS[:2])
    assert report_target_len([rich] * 12) == 1300


def test_material_drops_boilerplate_and_respects_headline_only():
    video = {**SINGLETON, "body": "Crews inspect the wall. Subscribe to us: https://x.test"}
    assert item_material(video) == "Crews inspect the wall."
    assert item_material({**PAYWALLED, "body": "Hidden text " * 20}) == ""


def test_stored_notes_become_reports_on_the_same_groups(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    first = build_edition(
        store, edition_date="2026-12-29", categorizer=_split, note_writer=_writer
    )
    del store.data["editions"]["2026-12-29"]["layout"]["report_version"]
    store.save()

    failed = build_edition(
        store, edition_date="2026-12-29", note_writer=_Reporter(verdict="no")
    )
    assert failed["layout"]["sections"] == first["layout"]["sections"]

    again = build_edition(store, edition_date="2026-12-29", note_writer=_Reporter())
    assert again["items"] == first["items"]
    assert [g["item_ids"] for g in again["groups"]] == [g["item_ids"] for g in first["groups"]]
    assert all(s["report"] for s in again["layout"]["sections"])

    writer = _Reporter()
    build_edition(StateStore(store.path), edition_date="2026-12-29", note_writer=writer)
    assert not writer.requests
