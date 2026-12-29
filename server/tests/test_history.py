from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from briefing.history import history_views, item_topics
from briefing.repo.state import StateStore
from briefing.skip_memory import history_items, skip_item

TORONTO = ZoneInfo("America/Toronto")
NOW = datetime(2026, 12, 29, 9, 0, tzinfo=TORONTO)


def _store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path / "mvp-state.json")


def _item(
    item_id: str,
    *,
    title: str,
    source: str,
    source_title: str,
    published_at: str,
    kind: str = "article",
    excerpt: str = "",
) -> dict:
    return {
        "id": item_id,
        "kind": kind,
        "title": title,
        "source": source,
        "source_title": source_title,
        "section": "other",
        "excerpt": excerpt or title,
        "body": excerpt or title,
        "url": f"https://example.local/{item_id}",
        "cluster": title.lower().replace(" ", "-"),
        "published_at": published_at,
        "headline_only": False,
        "show": "",
    }


def _remember(store: StateStore, item: dict) -> None:
    store.remember_item(item)


def _seed_span(store: StateStore) -> None:
    store.add_subscription({"id": "verge", "title": "The Verge", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "bbc", "title": "BBC", "kind": "article", "type": "rss"})
    store.add_subscription({"id": "yt", "title": "fantano", "kind": "video", "type": "youtube"})
    rows = [
        _item(
            "a1",
            title="Council sets a budget vote for January",
            source="verge",
            source_title="The Verge",
            published_at="2026-12-21T12:00:00+00:00",
            excerpt="The city council named a budget vote.",
        ),
        _item(
            "a2",
            title="Harbor repairs start after the holiday",
            source="verge",
            source_title="The Verge",
            published_at="2026-12-21T15:00:00+00:00",
        ),
        _item(
            "a3",
            title="Budget talks resume at city council",
            source="verge",
            source_title="The Verge",
            published_at="2026-12-22T15:00:00+00:00",
            excerpt="Council returned to the budget.",
        ),
        _item(
            "b1",
            title="Budget vote set by city council",
            source="bbc",
            source_title="BBC",
            published_at="2026-12-21T18:00:00+00:00",
            excerpt="BBC reported the council budget vote.",
        ),
        _item(
            "b2",
            title="Library extends evening hours",
            source="bbc",
            source_title="BBC",
            published_at="2026-12-24T15:00:00+00:00",
        ),
        _item(
            "b3",
            title="Streetcar detour posted for King Street",
            source="bbc",
            source_title="BBC",
            published_at="2026-12-26T15:00:00+00:00",
        ),
        _item(
            "y1",
            title="Studio session writing a winter arrangement",
            source="yt",
            source_title="fantano",
            published_at="2026-12-22T20:00:00+00:00",
            kind="video",
        ),
        _item(
            "y2",
            title="Winter arrangement notes from the studio",
            source="yt",
            source_title="fantano",
            published_at="2026-12-27T20:00:00+00:00",
            kind="video",
        ),
        _item(
            "fresh",
            title="Night market opens on Queen Street",
            source="bbc",
            source_title="BBC",
            published_at="2026-12-28T16:00:00+00:00",
        ),
    ]
    for row in rows:
        _remember(store, row)
    store.save()


def test_topic_counts_and_daily_volume(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    views = history_views(store, now=NOW)
    topics = {row["topic"]: row for row in views["topic_volume"]["topics"]}
    assert "budget" in topics
    budget = topics["budget"]
    assert budget["item_count"] >= 3
    by_day = {row["day"]: row["count"] for row in budget["daily"]}
    assert by_day["2026-12-21"] == 2
    assert by_day["2026-12-22"] == 1
    assert by_day["2026-12-23"] == 0
    # cluster is a title slug and must not be treated as the topic key.
    assert "council-sets-a-budget-vote-for-january" not in topics
    assert views["topic_volume"]["enough_history"] is True
    winter = topics.get("winter") or topics.get("studio")
    assert winter is not None
    assert winter["item_count"] >= 2


def test_per_source_volume_and_consistency(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    views = history_views(store, now=NOW)
    by_id = {row["source_id"]: row for row in views["sources"]["sources"]}
    verge = by_id["verge"]
    bbc = by_id["bbc"]
    assert verge["item_count"] == 3
    assert verge["days_with_items"] == 2
    assert verge["consistency"] == 1.0
    assert bbc["item_count"] == 4
    assert bbc["days_with_items"] == 4
    assert "budget" in verge["top_topics"]
    assert views["sources"]["enough_history"] is True
    assert verge["trend"] in {"up", "flat", "down"}
    yt = by_id["yt"]
    assert yt["item_count"] == 2
    assert "studio" in yt["top_topics"] or "winter" in yt["top_topics"]


def test_shared_story_across_two_sources(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    views = history_views(store, now=NOW)
    stories = [story for week in views["shared"]["weeks"] for story in week["stories"]]
    assert stories
    shared = next(story for story in stories if story["source_count"] >= 2)
    titles = {item["title"] for item in shared["items"]}
    assert "Council sets a budget vote for January" in titles
    assert "Budget vote set by city council" in titles
    sources = {item["source"] for item in shared["items"]}
    assert sources >= {"verge", "bbc"}
    # Exact titles differ; clustering used overlapping tokens.
    assert len({item["title"] for item in shared["items"]}) >= 2


def test_exclusive_story_held_then_listed(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    during_wait = history_views(store, now=NOW)
    held_titles = {story["label"] for story in during_wait["exclusive"]["held"]}
    listed_titles = {
        story["label"]
        for week in during_wait["exclusive"]["weeks"]
        for story in week["stories"]
    }
    assert "Night market opens on Queen Street" in held_titles
    assert "Night market opens on Queen Street" not in listed_titles
    assert "Harbor repairs start after the holiday" in listed_titles
    later = history_views(store, now=datetime(2026, 12, 31, 9, 0, tzinfo=TORONTO))
    later_listed = {
        story["label"]
        for week in later["exclusive"]["weeks"]
        for story in week["stories"]
    }
    later_held = {story["label"] for story in later["exclusive"]["held"]}
    assert "Night market opens on Queen Street" in later_listed
    assert "Night market opens on Queen Street" not in later_held


def test_skipped_items_still_appear_in_history_views(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    skip_item(store, "a1")
    views = history_views(store, now=NOW)
    topics = {row["topic"]: row for row in views["topic_volume"]["topics"]}
    assert topics["budget"]["item_count"] >= 3
    history_ids = {row["id"] for row in history_items(store)}
    assert "a1" in history_ids
    skipped = next(row for row in history_items(store) if row["id"] == "a1")
    assert skipped["state"] == "skipped"
    shared_ids = {
        item["id"]
        for week in views["shared"]["weeks"]
        for story in week["stories"]
        for item in story["items"]
    }
    exclusive_ids = {
        item["id"]
        for week in views["exclusive"]["weeks"]
        for story in week["stories"]
        for item in story["items"]
    }
    held_ids = {item["id"] for story in views["exclusive"]["held"] for item in story["items"]}
    assert "a1" in shared_ids or "a1" in exclusive_ids or "a1" in held_ids
    verge = next(row for row in views["sources"]["sources"] if row["source_id"] == "verge")
    assert verge["item_count"] == 3
    # Skip memory is about the slate. The skipped item still counts in topic volume.
    assert topics["budget"]["item_count"] >= 3


def test_empty_history_does_not_crash(tmp_path: Path):
    store = _store(tmp_path)
    views = history_views(store, now=NOW)
    assert views["item_count"] == 0
    assert views["enough_history"] is False
    assert views["empty_reason"]
    assert views["topic_volume"]["topics"] == []
    assert views["sources"]["sources"] == []
    assert views["shared"]["weeks"] == []
    assert views["exclusive"]["weeks"] == []
    assert views["exclusive"]["held"] == []


def test_sparse_history_says_so(tmp_path: Path):
    store = _store(tmp_path)
    store.add_subscription({"id": "bbc", "title": "BBC", "kind": "article", "type": "rss"})
    _remember(
        store,
        _item(
            "only",
            title="Library extends evening hours",
            source="bbc",
            source_title="BBC",
            published_at="2026-12-28T15:00:00+00:00",
        ),
    )
    views = history_views(store, now=NOW)
    assert views["enough_history"] is False
    assert views["empty_reason"]
    assert views["topic_volume"]["enough_history"] is False
    bbc = views["sources"]["sources"][0]
    assert bbc["trend"] is None
    assert bbc["trend_reason"]


def test_topics_ignore_stopwords_and_use_excerpt():
    topics = item_topics(
        {
            "title": "The council and the vote",
            "excerpt": "Harbor repairs started after the holiday.",
        }
    )
    assert "the" not in topics
    assert "and" not in topics
    assert "council" in topics
    assert "vote" in topics
    assert "harbor" in topics
    assert "repairs" in topics


def test_youtube_relative_age_is_not_a_topic():
    topics = item_topics(
        {
            "title": "Studio session writing a winter arrangement",
            "excerpt": "Studio session writing a winter arrangement. 1d ago",
            "source_title": "fantano",
        }
    )
    assert "ago" not in topics
    assert "1d" not in topics
    assert "studio" in topics
    assert "winter" in topics
    weeks = item_topics(
        {
            "title": "Album notes from the week",
            "excerpt": "Album notes from the week. 2w ago",
        }
    )
    assert "ago" not in weeks
    assert "2w" not in weeks
    months = item_topics(
        {
            "title": "The Lost Nintendo Sex Ed Tape That Didn't Exist",
            "excerpt": "The Lost Nintendo Sex Ed Tape That Didn't Exist. 1mo ago",
        }
    )
    assert "ago" not in months
    assert "1mo" not in months
    assert "nintendo" in months
