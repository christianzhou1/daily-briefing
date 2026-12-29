from __future__ import annotations

from pathlib import Path

from briefing.edition import build_edition, group_items, pick_reader_slate
from briefing.edition_groups import (
    cluster_slate,
    fallback_label,
    naming_payload,
    same_story,
    validate_named_groups,
)
from briefing.config import CuratorConfig
from briefing.repo.state import StateStore
from briefing.skip_memory import save_item, skip_item


def _store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path / "mvp-state.json")


def _item(
    item_id: str,
    *,
    title: str,
    source: str,
    source_title: str,
    excerpt: str = "",
    kind: str = "article",
    published_at: str = "2026-12-29T12:00:00+00:00",
    headline_only: bool = False,
    url: str | None = None,
) -> dict:
    return {
        "id": item_id,
        "kind": kind,
        "title": title,
        "source": source,
        "source_title": source_title,
        "section": "other",
        "excerpt": excerpt or title,
        "body": title if headline_only else (excerpt or title),
        "url": url or f"https://example.local/{item_id}",
        "cluster": title.lower().replace(" ", "-"),
        "published_at": published_at,
        "headline_only": headline_only,
        "show": "",
    }


def _remember(store: StateStore, item: dict) -> None:
    store.remember_item(item)


LIBRARY_HOURS = _item(
    "lib-hours",
    title="Library extends evening hours",
    source="articles",
    source_title="Demo Articles",
    excerpt="Evening hours now run later on weeknights.",
    published_at="2026-12-25T12:00:00+00:00",
)
WEEKLY_NOTE = _item(
    "week-note",
    title="Weekly note: library hours and a March 3, 2027 reading",
    source="news",
    source_title="Demo Newsletter",
    excerpt="The library listed a public reading on March 3, 2027, and posted holiday hours.",
    kind="newsletter",
    published_at="2026-12-28T08:00:00+00:00",
)
CUBA_GUARDIAN = _item(
    "cuba-g",
    title="Cuba restores power after nationwide blackout",
    source="guardian",
    source_title="The Guardian",
    excerpt="Officials said Cuba restored nationwide power after the blackout.",
)
CUBA_BLOOMBERG = _item(
    "cuba-b",
    title="Nationwide blackout ends as Cuba restores power",
    source="bloomberg",
    source_title="Bloomberg Markets",
    excerpt="Cuba restored power nationwide after the blackout.",
    headline_only=True,
)
SINGLETON = _item(
    "harbor",
    title="Harbor repairs start after the holiday",
    source="articles",
    source_title="Demo Articles",
    excerpt="Crews will inspect the harbor wall this week.",
    published_at="2026-12-27T12:00:00+00:00",
)
PAYWALLED = _item(
    "paywall",
    title="Markets wait on a closed briefing",
    source="ft",
    source_title="Financial Times",
    excerpt="Markets wait on a closed briefing",
    headline_only=True,
)
YOUTUBE = _item(
    "yt-studio",
    title="Studio session: writing a winter arrangement",
    source="yt",
    source_title="fantano",
    excerpt="A short studio video about arranging a winter piece.",
    kind="video",
    url="https://www.youtube.com/watch?v=dQw4w9wgGcQ",
)


def test_false_library_pair_stays_apart():
    assert same_story(LIBRARY_HOURS, WEEKLY_NOTE) is False
    groups = cluster_slate([LIBRARY_HOURS, WEEKLY_NOTE])
    assert len(groups) == 2
    assert {item["id"] for group in groups for item in group} == {"lib-hours", "week-note"}


def test_true_shared_story_from_two_sources_is_one_group():
    assert same_story(CUBA_GUARDIAN, CUBA_BLOOMBERG) is True
    groups = group_items([CUBA_GUARDIAN, CUBA_BLOOMBERG], namer=False)
    assert len(groups) == 1
    group = groups[0]
    assert set(group["item_ids"]) == {"cuba-g", "cuba-b"}
    sources = {cite["source"] for cite in group["citations"]}
    assert sources == {"The Guardian", "Bloomberg Markets"}
    assert group["label"]
    assert group["naming"] == "fallback"


def test_singleton_paywalled_and_youtube_stay_visible():
    items = [SINGLETON, PAYWALLED, YOUTUBE]
    groups = group_items(items, namer=False)
    assert len(groups) == 3
    by_id = {group["item_ids"][0]: group for group in groups}
    assert by_id["harbor"]["label"] == SINGLETON["title"]
    assert by_id["paywall"]["items"][0]["headline_only"] is True
    assert by_id["paywall"]["label"] == PAYWALLED["title"]
    assert by_id["yt-studio"]["kinds"] == ["video"]
    assert by_id["yt-studio"]["label"] == YOUTUBE["title"]


def test_every_slate_item_appears_in_exactly_one_group():
    items = [CUBA_GUARDIAN, LIBRARY_HOURS, CUBA_BLOOMBERG, WEEKLY_NOTE, SINGLETON, PAYWALLED, YOUTUBE]
    groups = group_items(items, namer=False)
    seen = [item_id for group in groups for item_id in group["item_ids"]]
    assert sorted(seen) == sorted(item["id"] for item in items)
    assert len(seen) == len(set(seen))


def test_fallback_label_uses_shared_words_or_shortest_title():
    shared = fallback_label([CUBA_GUARDIAN, CUBA_BLOOMBERG])
    assert "Cuba" in shared or "cuba" in shared.lower()
    assert fallback_label([SINGLETON]) == SINGLETON["title"]


def test_matching_does_not_fetch_paywalled_pages(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("grouping must not fetch a page")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    groups = group_items([PAYWALLED, CUBA_BLOOMBERG, LIBRARY_HOURS], namer=False)
    assert any(group["item_ids"] == ["paywall"] for group in groups)


def _seed_grouping_store(store: StateStore) -> None:
    store.add_subscription({"id": "guardian", "title": "The Guardian", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "bloomberg", "title": "Bloomberg Markets", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "articles", "title": "Demo Articles", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "news", "title": "Demo Newsletter", "kind": "newsletter", "type": "rss"})
    store.add_subscription({"id": "ft", "title": "Financial Times", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "yt", "title": "fantano", "kind": "video", "type": "youtube"})
    for item in (
        CUBA_GUARDIAN,
        CUBA_BLOOMBERG,
        LIBRARY_HOURS,
        WEEKLY_NOTE,
        SINGLETON,
        PAYWALLED,
        YOUTUBE,
    ):
        _remember(store, item)
    store.save()


def test_edition_persists_story_groups_and_reload_keeps_names(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29", namer=False)
    labels = [group["label"] for group in edition["groups"]]
    ids = [[item["id"] for item in group["items"]] for group in edition["groups"]]
    # Source titles are no longer the group headings.
    source_titles = {item["source_title"] for item in edition["items"]}
    assert not set(labels) <= source_titles or any(len(group["items"]) > 1 for group in edition["groups"])
    cuba = next(group for group in edition["groups"] if set(group["item_ids"]) >= {"cuba-g", "cuba-b"})
    assert {cite["source"] for cite in cuba["citations"]} >= {"The Guardian", "Bloomberg Markets"}
    library_groups = [
        group
        for group in edition["groups"]
        if "lib-hours" in group["item_ids"] or "week-note" in group["item_ids"]
    ]
    assert len(library_groups) == 2
    reloaded = StateStore(store.path)
    again = build_edition(reloaded, edition_date="2026-12-29", namer=False)
    assert [group["label"] for group in again["groups"]] == labels
    assert [[item["id"] for item in group["items"]] for group in again["groups"]] == ids
    assert again is reloaded.data["editions"]["2026-12-29"] or again["groups"] == edition["groups"]


def test_no_key_builds_grouped_edition(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29")
    assert edition["groups"]
    assert all(group["label"] for group in edition["groups"])
    assert all(group.get("naming") == "fallback" for group in edition["groups"])
    slate_ids = [item["id"] for item in edition["items"]]
    grouped = [item_id for group in edition["groups"] for item_id in group["item_ids"]]
    assert grouped == slate_ids or set(grouped) == set(slate_ids)
    assert len(grouped) == len(set(grouped))


def _grounded_namer(payload: dict) -> dict:
    groups = []
    for cluster in payload["clusters"]:
        first = cluster["items"][0]
        groups.append(
            {
                "id": cluster["id"],
                "label": first["title"][:80],
                "cited_ids": [first["id"]],
                "cited_line": f"{first['title']} ({first['id']})",
            }
        )
    return {"groups": groups}


def test_injected_namer_can_set_label_and_cited_line(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29", namer=_grounded_namer)
    assert all(group["naming"] == "model" for group in edition["groups"])
    assert all(group["cited_line"] for group in edition["groups"])
    named_labels = [group["label"] for group in edition["groups"]]
    again = build_edition(store, edition_date="2026-12-29", namer=_grounded_namer)
    assert [group["label"] for group in again["groups"]] == named_labels


def test_namer_payload_only_sends_allowed_fields():
    groups = group_items([CUBA_GUARDIAN, SINGLETON], namer=False)
    payload = naming_payload(groups)
    allowed = {"id", "title", "excerpt", "source", "kind", "url"}
    for cluster in payload["clusters"]:
        assert set(cluster) == {"id", "items"}
        for item in cluster["items"]:
            assert set(item) <= allowed
            assert "body" not in item
            assert "state" not in item


def test_validator_rejects_bad_naming_and_keeps_fallback(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    baseline = group_items(
        [CUBA_GUARDIAN, CUBA_BLOOMBERG, LIBRARY_HOURS, WEEKLY_NOTE],
        namer=False,
    )
    slate_ids = ["cuba-g", "cuba-b", "lib-hours", "week-note"]

    def empty_label(payload):
        named = _grounded_namer(payload)
        named["groups"][0]["label"] = "  "
        return named

    def outside_cite(payload):
        named = _grounded_namer(payload)
        named["groups"][0]["cited_ids"] = ["not-in-cluster"]
        named["groups"][0]["cited_line"] = "Cuba restored power (not-in-cluster)"
        return named

    def unsupported(payload):
        named = _grounded_namer(payload)
        named["groups"][0]["label"] = "Aliens landed in Havana"
        named["groups"][0]["cited_line"] = "Aliens landed in Havana (cuba-g)"
        return named

    def regroup(payload):
        named = _grounded_namer(payload)
        named["groups"][0]["item_ids"] = ["cuba-g"]
        return named

    for bad in (empty_label, outside_cite, unsupported, regroup):
        groups = group_items(
            [CUBA_GUARDIAN, CUBA_BLOOMBERG, LIBRARY_HOURS, WEEKLY_NOTE],
            namer=bad,
        )
        assert [group["item_ids"] for group in groups] == [group["item_ids"] for group in baseline]
        assert all(group["naming"] == "fallback" for group in groups)
        assert all(group["cited_line"] == "" for group in groups)

    missing = {"groups": _grounded_namer(naming_payload(baseline))["groups"][:-1]}
    errors = validate_named_groups(slate_ids, baseline, missing)
    assert errors

    edition = build_edition(store, edition_date="2026-12-29", namer=unsupported)
    assert all(group["naming"] == "fallback" for group in edition["groups"])


def test_pick_reader_slate_selection_is_unchanged():
    items = [
        CUBA_GUARDIAN,
        CUBA_BLOOMBERG,
        LIBRARY_HOURS,
        WEEKLY_NOTE,
        SINGLETON,
        PAYWALLED,
        YOUTUBE,
    ]
    config = CuratorConfig(item_cap=12, source_cap=3, min_items=0, require_inspected_ids=False)
    picked = pick_reader_slate(items, config)
    # Clustering happens after pick. A shared Cuba story still occupies two slots.
    assert {item["id"] for item in picked} >= {"cuba-g", "cuba-b"}
    assert len(picked) == len(items)


def test_skip_save_and_catch_up_still_work(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    # Extra unseen item so catch-up has a quiet leftover on one source.
    extra = _item(
        "harbor-2",
        title="Harbor lights replaced on the east pier",
        source="articles",
        source_title="Demo Articles",
        excerpt="Crews replaced harbor lights.",
        published_at="2026-12-20T12:00:00+00:00",
    )
    extra_two = _item(
        "harbor-3",
        title="Ferry timetable posted for the winter dock",
        source="articles",
        source_title="Demo Articles",
        excerpt="The winter ferry timetable is posted.",
        published_at="2026-12-19T12:00:00+00:00",
    )
    _remember(store, extra)
    _remember(store, extra_two)
    store.save()
    edition = build_edition(store, edition_date="2026-12-29", namer=False)
    slate_ids = [item["id"] for item in edition["items"]]
    skip_item(store, slate_ids[0])
    save_item(store, slate_ids[1])
    assert store.state_of(slate_ids[0]) == "skipped"
    assert store.state_of(slate_ids[1]) == "saved"
    assert edition["catch_up"]
    assert all("source_title" in row and "unseen" in row["line"] for row in edition["catch_up"])
    # Catch-up stays per source, not per story group.
    assert all(row["source_id"] for row in edition["catch_up"])
