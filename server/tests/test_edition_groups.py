from __future__ import annotations

from pathlib import Path

from briefing.edition import build_edition, group_items, pick_reader_slate
from briefing.edition_editor_notes import validate_editor_note
from briefing.edition_groups import (
    naming_payload,
    same_story,
    validate_named_groups,
)
from briefing.edition_layout import build_edition_layout, layout_slate_item_ids
from briefing.edition_topic_groups import (
    collect_topic_stats,
    group_slate_by_topic_volume,
    is_topic_heading,
    ranked_topics_for_slate,
    source_name_tokens,
    topic_label,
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

HISTORY_PACK = [
    CUBA_GUARDIAN,
    CUBA_BLOOMBERG,
    LIBRARY_HOURS,
    WEEKLY_NOTE,
    SINGLETON,
    PAYWALLED,
    YOUTUBE,
]


def test_repeated_topic_without_shared_story_becomes_topic_group():
    harbor_a = _item(
        "h1",
        title="Harbor wall inspection scheduled",
        source="articles",
        source_title="Demo Articles",
        excerpt="Crews scheduled a harbor wall inspection.",
    )
    harbor_b = _item(
        "h2",
        title="Ferry timetable posted for harbor dock",
        source="news",
        source_title="Demo Newsletter",
        excerpt="The harbor ferry timetable is posted for winter.",
        kind="newsletter",
    )
    assert same_story(harbor_a, harbor_b) is False
    history = [harbor_a, harbor_b, harbor_a, harbor_b]
    layout = group_items([harbor_a, harbor_b], recent_items=history, namer=False)
    topic_group = next(
        section
        for section in layout["sections"]
        if section.get("kind") == "group" and section.get("grouping") == "topic"
    )
    assert set(topic_group["item_ids"]) == {"h1", "h2"}


def test_shared_story_pair_becomes_one_group():
    slate = [CUBA_GUARDIAN, CUBA_BLOOMBERG, SINGLETON]
    layout = group_items(slate, recent_items=HISTORY_PACK, namer=False)
    shared = next(
        section
        for section in layout["sections"]
        if section.get("kind") == "group" and set(section["item_ids"]) >= {"cuba-g", "cuba-b"}
    )
    assert len(shared["items"]) >= 2
    assert shared["grouping"] == "story"


def test_generic_leftover_word_does_not_become_heading():
    store = _store(Path("/tmp/unused-generic"))
    assert is_topic_heading("reports", store) is False
    stats = collect_topic_stats(
        [
            _item("a", title="Officials face reports on harbor", source="s1", source_title="One"),
            _item("b", title="Reports continue on harbor work", source="s2", source_title="Two"),
        ],
        banned=set(),
    )
    assert "reports" not in stats or len(stats["reports"].item_ids) >= 2
    ranked = ranked_topics_for_slate(
        [
            _item("a", title="Officials face reports on harbor", source="s1", source_title="One"),
            _item("b", title="Reports continue on harbor work", source="s2", source_title="Two"),
        ],
        [_item("c", title="Harbor work continues", source="s1", source_title="One")],
        set(),
    )
    topics = [key for key, _, _ in ranked]
    assert "reports" not in topics


def test_source_name_does_not_become_heading(tmp_path: Path):
    store = _store(tmp_path)
    store.add_subscription({"id": "guardian", "title": "The Guardian", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "bloomberg", "title": "Bloomberg Markets", "kind": "article", "type": "rss"})
    banned = source_name_tokens(store)
    assert "guardian" in banned or "the" in banned
    rows = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    stats = collect_topic_stats(rows, banned)
    assert "guardian" not in stats
    assert "bloomberg" not in stats


def test_leftover_items_stay_visible_without_other_heading():
    slate = [SINGLETON, PAYWALLED, YOUTUBE]
    layout = group_items(slate, recent_items=[SINGLETON], namer=False)
    labels = [section.get("label") for section in layout["sections"] if section.get("kind") == "group"]
    assert "Other" not in labels
    plain_ids = {
        item["id"]
        for section in layout["sections"]
        if section.get("kind") == "plain"
        for item in section.get("items") or []
    }
    assert plain_ids >= {"paywall", "yt-studio", "harbor"}


def test_every_slate_item_appears_exactly_once_in_layout():
    items = [CUBA_GUARDIAN, LIBRARY_HOURS, CUBA_BLOOMBERG, WEEKLY_NOTE, SINGLETON, PAYWALLED, YOUTUBE]
    layout = group_items(items, recent_items=HISTORY_PACK, namer=False)
    seen = layout_slate_item_ids(layout)
    assert sorted(seen) == sorted(item["id"] for item in items)
    assert len(seen) == len(set(seen))


def test_story_matcher_still_false_for_library_pair():
    assert same_story(LIBRARY_HOURS, WEEKLY_NOTE) is False


def test_paywalled_and_youtube_visible_without_fetch(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("grouping must not fetch a page")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    slate = [PAYWALLED, YOUTUBE]
    layout = group_items(slate, recent_items=[], namer=False)
    assert len(layout["sections"]) == 1 and layout["sections"][0]["kind"] == "plain"
    assert {item["id"] for item in layout["sections"][0]["items"]} == {"paywall", "yt-studio"}


def _seed_grouping_store(store: StateStore) -> None:
    store.add_subscription({"id": "guardian", "title": "The Guardian", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "bloomberg", "title": "Bloomberg Markets", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "articles", "title": "Demo Articles", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "news", "title": "Demo Newsletter", "kind": "newsletter", "type": "rss"})
    store.add_subscription({"id": "ft", "title": "Financial Times", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "yt", "title": "fantano", "kind": "video", "type": "youtube"})
    for item in HISTORY_PACK:
        _remember(store, item)
    store.save()


def test_edition_persists_layout_and_reload_keeps_sections(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29", namer=False)
    layout = edition["layout"]
    sections = layout["sections"]
    shared = next(
        section
        for section in sections
        if section.get("kind") == "group" and set(section["item_ids"]) >= {"cuba-g", "cuba-b"}
    )
    assert {cite["source"] for cite in shared["citations"]} >= {"The Guardian", "Bloomberg Markets"}
    reloaded = StateStore(store.path)
    again = build_edition(reloaded, edition_date="2026-12-29", namer=False)
    assert again["layout"]["sections"] == sections
    assert again["layout"].get("editor_note") == layout.get("editor_note")


def test_no_key_builds_edition_without_notes(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29")
    assert edition["layout"]["sections"]
    assert not edition.get("editor_note")
    assert all(not section.get("editor_note") for section in edition["layout"]["sections"])
    assert set(layout_slate_item_ids(edition["layout"])) == {item["id"] for item in edition["items"]}


def test_topic_labels_are_readable():
    assert topic_label("cuba") == "Cuba"
    assert topic_label("nationwide blackout") == "Nationwide Blackout"


def test_namer_payload_still_valid_for_story_module():
    from briefing.edition_groups import build_story_groups

    groups = build_story_groups([CUBA_GUARDIAN, SINGLETON])
    payload = naming_payload(groups)
    allowed = {"id", "title", "excerpt", "source", "kind", "url"}
    for cluster in payload["clusters"]:
        assert set(cluster) == {"id", "items"}
        for item in cluster["items"]:
            assert set(item) <= allowed


def test_validator_rejects_bad_naming():
    from briefing.edition_groups import build_story_groups, group_slate_items

    baseline = group_slate_items(
        [CUBA_GUARDIAN, CUBA_BLOOMBERG, LIBRARY_HOURS, WEEKLY_NOTE],
        namer=False,
    )
    slate_ids = ["cuba-g", "cuba-b", "lib-hours", "week-note"]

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

    def unsupported(payload):
        named = _grounded_namer(payload)
        named["groups"][0]["label"] = "Aliens landed in Havana"
        named["groups"][0]["cited_line"] = "Aliens landed in Havana (cuba-g)"
        return named

    missing = {"groups": _grounded_namer(naming_payload(baseline))["groups"][:-1]}
    errors = validate_named_groups(slate_ids, baseline, missing)
    assert errors
    assert validate_named_groups(slate_ids, baseline, unsupported(naming_payload(baseline)))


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
    assert {item["id"] for item in picked} >= {"cuba-g", "cuba-b"}
    assert len(picked) == len(items)


def test_skip_save_and_catch_up_still_work(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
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
    assert all(row["source_id"] for row in edition["catch_up"])


def test_layout_uses_store_window_for_topics(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    slate = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    layout = build_edition_layout(slate, store=store, edition_date="2026-12-29", note_writer=False)
    merged = next(
        section
        for section in layout["sections"]
        if section.get("kind") == "group" and set(section["item_ids"]) >= {"cuba-g", "cuba-b"}
    )
    assert set(merged["item_ids"]) == {"cuba-g", "cuba-b"}


def test_small_pool_all_singletons_renders_plain_list():
    slate = [SINGLETON, PAYWALLED, YOUTUBE]
    layout = group_items(slate, recent_items=[], namer=False)
    assert len(layout["sections"]) == 1
    assert layout["sections"][0]["kind"] == "plain"
    assert len(layout["sections"][0]["items"]) == len(slate)


def test_injected_note_writer_adds_cited_edition_note():
    slate = [SINGLETON, PAYWALLED, YOUTUBE]

    def writer(_payload):
        return {
            "editor_note": (
                "Harbor repairs start after the holiday while markets wait "
                "on a closed briefing."
            ),
            "cited_ids": [SINGLETON["id"], PAYWALLED["id"]],
        }

    layout = group_items(slate, recent_items=[], note_writer=writer)
    assert layout["editor_note"]
    assert "harbor" in layout["editor_note"].lower()


def test_bad_note_falls_back_to_empty():
    slate = [SINGLETON]

    def writer(_payload):
        return {
            "editor_note": "Aliens landed in the harbor overnight.",
            "cited_ids": ["harbor"],
        }

    layout = group_items(slate, recent_items=[], note_writer=writer)
    assert not layout["editor_note"]


def test_readable_editor_note_without_ids_in_prose():
    items = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    note = (
        "This morning officials said Cuba restored nationwide power after the blackout."
    )
    assert not validate_editor_note(note, ["cuba-g", "cuba-b"], items)


def test_editor_note_rejects_invented_fact():
    items = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    assert validate_editor_note(
        "Aliens landed in Havana overnight.",
        ["cuba-g"],
        items,
    )


def test_editor_note_accepts_readable_live_style_prose():
    song_items = [
        _item(
            "song-a",
            title="she says charli xcx stole her songs. it's not quite adding up.",
            source="dangelo",
            source_title="D'Angelo",
            excerpt="sky ferreira, wuthering heights, chains of love, etc.",
            kind="video",
        ),
        _item(
            "song-b",
            title="My Writers' Top Albums of 2026",
            source="fantano",
            source_title="fantano",
            excerpt=(
                "The full list: https://theneedledrop.com/the-tnd-writers-top-30-albums-of-2026/ "
                "Their songs list: https://theneedledrop.com/the-tnd-writers-top-20-songs-of-2026 "
                "Their honorable mentions list: https://theneedledrop.com/tnd-writers-honorable-mentions-of-2026/"
            ),
            kind="video",
        ),
    ]
    song_note = (
        "D\u2019Angelo asks whether Charli XCX stole songs. "
        "Fantano shares his writers\u2019 top albums of 2026, plus their top songs "
        "and honorable mentions."
    )
    assert not validate_editor_note(song_note, ["song-a", "song-b"], song_items)
    assert not validate_editor_note(
        "D\u2019Angelo looks at why Charli XCX stole songs; it isn't quite adding up.",
        ["song-a"],
        song_items,
    )

    cuba_items = [
        _item(
            "cuba-live-b",
            title="China\u2019s Economic Support to Cuba Faces Test After US Strikes",
            source="bloomberg",
            source_title="Bloomberg Markets",
            excerpt=(
                "Cuba\u2019s economy has been crippled by decades of US sanctions and a "
                "recent oil embargo, but one country has helped cushion the blow: China."
            ),
        ),
        _item(
            "cuba-live-g",
            title="UK \u2018can\u2019t support\u2019 US strikes against Cuba, Ed Miliband says",
            source="guardian",
            source_title="The Guardian",
            excerpt=(
                "Foreign secretary says he has not seen evidence to \u2018justify this "
                "military action in international law\u2019"
            ),
        ),
    ]
    cuba_note = (
        "US strikes put China\u2019s economic support to Cuba to the test. "
        "The UK says it can\u2019t support the strikes and has seen no evidence "
        "to justify them under international law."
    )
    assert not validate_editor_note(
        cuba_note, ["cuba-live-b", "cuba-live-g"], cuba_items
    )
    assert validate_editor_note(
        "Aliens landed on the island overnight.",
        ["cuba-live-g"],
        cuba_items,
    )


def test_stored_edition_keeps_slate_and_gains_layout_once(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    first = build_edition(store, edition_date="2026-12-29", namer=False, note_writer=False)
    slate_ids = [item["id"] for item in first["items"]]
    assert not first["layout"].get("editor_note")

    def writer(payload):
        if payload.get("scope") != "group":
            return {"editor_note": "", "cited_ids": []}
        return {
            "editor_note": (
                "Officials said Cuba restored nationwide power after the blackout."
            ),
            "cited_ids": [item["id"] for item in payload.get("items") or []],
        }

    again = build_edition(
        store,
        edition_date="2026-12-29",
        note_writer=writer,
    )
    assert [item["id"] for item in again["items"]] == slate_ids
    assert again["layout"].get("sections")
    cuba_group = next(
        section
        for section in again["layout"]["sections"]
        if section.get("kind") == "group" and set(section["item_ids"]) >= {"cuba-g", "cuba-b"}
    )
    assert cuba_group.get("editor_note")

    third = build_edition(
        store,
        edition_date="2026-12-29",
        note_writer=lambda _p: {"editor_note": "Different note.", "cited_ids": ["cuba-g"]},
    )
    third_cuba = next(
        section
        for section in third["layout"]["sections"]
        if section.get("kind") == "group" and set(section["item_ids"]) >= {"cuba-g", "cuba-b"}
    )
    assert third_cuba.get("editor_note") == cuba_group.get("editor_note")
    assert [item["id"] for item in third["items"]] == slate_ids


def test_stored_edition_fills_missing_group_notes(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    first = build_edition(store, edition_date="2026-12-29", namer=False, note_writer=False)
    layout = dict(first["layout"])
    sections = []
    kept = ""
    for section in layout.get("sections") or []:
        row = dict(section)
        if row.get("kind") == "group" and not kept:
            kept = "Officials said Cuba restored nationwide power after the blackout."
            row["editor_note"] = kept
        elif row.get("kind") == "group":
            row["editor_note"] = ""
        sections.append(row)
    layout["sections"] = sections
    first = dict(first)
    first["layout"] = layout
    store.data["editions"]["2026-12-29"] = first
    store.save()

    def writer(payload):
        ids = [item["id"] for item in payload.get("items") or []]
        if "cuba-g" in ids or "cuba-b" in ids:
            return {
                "editor_note": "Different Cuba note about harbor repairs.",
                "cited_ids": ids,
            }
        return {
            "editor_note": "Harbor repairs start after the holiday.",
            "cited_ids": ids,
        }

    again = build_edition(store, edition_date="2026-12-29", note_writer=writer)
    groups = [
        section
        for section in again["layout"]["sections"]
        if section.get("kind") == "group"
    ]
    notes = [section.get("editor_note") for section in groups]
    assert kept in notes
    assert all(notes)
    assert "Different Cuba note" not in " ".join(notes)


def test_stored_edition_without_layout_keeps_items(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29", namer=False, note_writer=False)
    slate_ids = [item["id"] for item in edition["items"]]
    bare = {key: edition[key] for key in ("edition_date", "status", "theme", "gist", "items", "citations", "catch_up", "gaps", "coming_up", "opened")}
    store.data["editions"]["2026-12-29"] = bare
    store.save()

    reloaded = StateStore(store.path)

    def writer(payload):
        items = payload.get("items") or []
        if len(items) == 1 and items[0]["id"] == "harbor":
            return {
                "editor_note": (
                    "Harbor repairs start after the holiday while crews inspect the wall."
                ),
                "cited_ids": ["harbor"],
            }
        return {"editor_note": "", "cited_ids": []}

    again = build_edition(
        reloaded,
        edition_date="2026-12-29",
        note_writer=writer,
    )
    assert [item["id"] for item in again["items"]] == slate_ids
    assert again["layout"].get("sections")
    assert sorted(layout_slate_item_ids(again["layout"])) == sorted(slate_ids)


def test_group_note_writer_validates_citations():
    items = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    note = "Cuba restored power after the nationwide blackout."
    errors = validate_editor_note(note, ["cuba-g", "cuba-b"], items)
    assert not errors
    assert validate_editor_note("Aliens in Havana overnight.", ["cuba-g"], items)


def test_topic_volume_legacy_helper_still_clusters_pair():
    store = _store(Path("/tmp/unused-topic-legacy"))
    slate = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    groups = group_slate_by_topic_volume(slate, store=store, edition_date="2026-12-29")
    merged = next(g for g in groups if set(g["item_ids"]) >= {"cuba-g", "cuba-b"})
    assert set(merged["item_ids"]) == {"cuba-g", "cuba-b"}