from __future__ import annotations

from pathlib import Path

from briefing.edition import build_edition, group_items, pick_reader_slate
from briefing.edition_groups import (
    naming_payload,
    same_story,
    validate_named_groups,
)
from briefing.edition_topic_groups import (
    OTHER_LABEL,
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


def test_repeated_recent_topic_on_slate_becomes_group():
    slate = [CUBA_GUARDIAN, CUBA_BLOOMBERG, SINGLETON]
    groups = group_items(slate, recent_items=HISTORY_PACK, namer=False)
    shared = next(g for g in groups if set(g["item_ids"]) >= {"cuba-g", "cuba-b"})
    assert len(shared["items"]) >= 2
    assert shared["naming"] == "topic"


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


def test_unmatched_slate_item_stays_visible_in_other():
    slate = [SINGLETON, PAYWALLED, YOUTUBE]
    groups = group_items(slate, recent_items=[SINGLETON], namer=False)
    other = next(g for g in groups if g["label"] == OTHER_LABEL)
    ids = {item_id for item_id in other["item_ids"]}
    assert ids >= {"paywall", "yt-studio"}


def test_every_slate_item_appears_in_exactly_one_group():
    items = [CUBA_GUARDIAN, LIBRARY_HOURS, CUBA_BLOOMBERG, WEEKLY_NOTE, SINGLETON, PAYWALLED, YOUTUBE]
    groups = group_items(items, recent_items=HISTORY_PACK, namer=False)
    seen = [item_id for group in groups for item_id in group["item_ids"]]
    assert sorted(seen) == sorted(item["id"] for item in items)
    assert len(seen) == len(set(seen))


def test_story_matcher_still_false_for_library_pair():
    assert same_story(LIBRARY_HOURS, WEEKLY_NOTE) is False


def test_paywalled_and_youtube_visible_without_fetch(monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("grouping must not fetch a page")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    slate = [PAYWALLED, YOUTUBE]
    groups = group_items(slate, recent_items=[], namer=False)
    assert len(groups) == 1 and groups[0]["label"] == OTHER_LABEL
    assert {item["id"] for group in groups for item in group["items"]} == {"paywall", "yt-studio"}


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


def test_edition_persists_topic_groups_and_reload_keeps_labels(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29", namer=False)
    labels = [group["label"] for group in edition["groups"]]
    ids = [[item["id"] for item in group["items"]] for group in edition["groups"]]
    shared = next(group for group in edition["groups"] if set(group["item_ids"]) >= {"cuba-g", "cuba-b"})
    assert {cite["source"] for cite in shared["citations"]} >= {"The Guardian", "Bloomberg Markets"}
    reloaded = StateStore(store.path)
    again = build_edition(reloaded, edition_date="2026-12-29", namer=False)
    assert [group["label"] for group in again["groups"]] == labels
    assert [[item["id"] for item in group["items"]] for group in again["groups"]] == ids


def test_no_key_builds_grouped_edition(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    store = _store(tmp_path)
    _seed_grouping_store(store)
    edition = build_edition(store, edition_date="2026-12-29")
    assert edition["groups"]
    assert all(group["label"] for group in edition["groups"])
    assert all(group.get("naming") == "topic" for group in edition["groups"])
    slate_ids = [item["id"] for item in edition["items"]]
    grouped = [item_id for group in edition["groups"] for item_id in group["item_ids"]]
    assert set(grouped) == set(slate_ids)
    assert len(grouped) == len(set(grouped))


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


def test_group_slate_by_topic_volume_uses_store_window(tmp_path: Path):
    store = _store(tmp_path)
    _seed_grouping_store(store)
    slate = [CUBA_GUARDIAN, CUBA_BLOOMBERG]
    groups = group_slate_by_topic_volume(slate, store=store, edition_date="2026-12-29")
    merged = next(g for g in groups if set(g["item_ids"]) >= {"cuba-g", "cuba-b"})
    assert set(merged["item_ids"]) == {"cuba-g", "cuba-b"}