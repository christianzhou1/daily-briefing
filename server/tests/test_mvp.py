from __future__ import annotations

from pathlib import Path

from briefing.calendar_sync import add_local_event, write_confirmed_event
from briefing.coming_up import extract_dates, parse_today
from briefing.edition import build_edition
from briefing.ingest.feeds import parse_feed, parse_opml
from briefing.ingest.pipeline import ingest_subscriptions
from briefing.demo_sources import DEMO_YOUTUBE
from briefing.ingest.youtube import (
    channel_id_from_input,
    channel_id_from_public_page,
    fetch_uploads,
    parse_channel_videos_page,
    rows_from_playlist_items,
)
from briefing.web.server import seed_demo
from briefing.morning_mvp import run_morning
from briefing.push import due_reminders, request_reminder
from briefing.repo.state import StateStore
from briefing.skip_memory import mark_shown, save_item, skip_item
from briefing.subscriptions import add_catalog_source, add_rss_feed, add_youtube_channel, import_opml

FIXTURES = Path(__file__).resolve().parents[1] / "briefing" / "web" / "fixtures"


def _store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path / "mvp-state.json")


def _fetch_map() -> dict[str, str]:
    return {
        "article": (FIXTURES / "article.xml").read_text(encoding="utf-8"),
        "podcast": (FIXTURES / "podcast.xml").read_text(encoding="utf-8"),
        "newsletter": (FIXTURES / "newsletter.xml").read_text(encoding="utf-8"),
        "youtube": (FIXTURES / "youtube.xml").read_text(encoding="utf-8"),
    }


def test_add_rss_and_youtube_and_save(tmp_path: Path):
    store = _store(tmp_path)
    rss = add_rss_feed(store, "https://example.local/feed.xml", title="Example", kind="article")
    yt = add_youtube_channel(store, "https://www.youtube.com/channel/UC1234567890123456789012")
    reloaded = StateStore(store.path)
    ids = {row["id"] for row in reloaded.subscriptions()}
    assert rss["id"] in ids
    assert yt["id"] in ids
    assert yt["youtube_subscribe"] is False


def test_catalog_blocks_cbc_and_keeps_headline_only(tmp_path: Path):
    store = _store(tmp_path)
    ontario = add_catalog_source(store, "ontario")
    assert ontario["headline_only"] is True
    try:
        add_catalog_source(store, "cbc-toronto")
        raise AssertionError("CBC Toronto should be refused")
    except ValueError as exc:
        assert "CBC" in str(exc)


def test_opml_import(tmp_path: Path):
    store = _store(tmp_path)
    xml = (FIXTURES / "opml.xml").read_text(encoding="utf-8")
    added = import_opml(store, xml)
    assert added[0]["kind"] == "podcast"
    assert parse_opml(xml)[0]["title"] == "Demo Podcast"


def test_ingest_four_public_kinds(tmp_path: Path):
    store = _store(tmp_path)
    feeds = _fetch_map()
    add_rss_feed(store, "https://example.local/article.xml", title="Demo Articles", kind="article")
    add_rss_feed(store, "https://example.local/podcast.xml", title="Demo Podcast", kind="podcast")
    add_rss_feed(store, "https://example.local/newsletter.xml", title="Demo Newsletter", kind="newsletter")
    store.add_subscription(
        {
            "id": "yt-demo",
            "type": "youtube",
            "kind": "video",
            "title": "Demo Channel",
            "url": "https://example.local/youtube.xml",
            "channel_id": "UCdemo000000000000000001",
            "section": "other",
        }
    )
    mapping = {
        "https://example.local/article.xml": feeds["article"],
        "https://example.local/podcast.xml": feeds["podcast"],
        "https://example.local/newsletter.xml": feeds["newsletter"],
        "https://example.local/youtube.xml": feeds["youtube"],
    }
    result = ingest_subscriptions(store, fetch=lambda url: mapping[url], edition_date="2026-12-29")
    kinds = {item["kind"] for item in store.data["items"].values()}
    assert result["added"] >= 4
    assert kinds == {"article", "podcast", "newsletter", "video"}
    # Re-ingest does not duplicate or delete.
    again = ingest_subscriptions(store, fetch=lambda url: mapping[url], edition_date="2026-12-29")
    assert again["added"] == 0
    assert len(store.data["items"]) == result["item_count"]


def test_headline_only_keeps_short_items():
    xml = """<?xml version="1.0"?><rss version="2.0"><channel>
      <item><title>Short official note</title><link>https://example.local/short</link>
      <description>Hi</description></item></channel></rss>"""
    rows = parse_feed(xml, {"id": "ontario", "title": "Ontario", "kind": "article", "headline_only": True, "section": "other"})
    assert len(rows) == 1
    assert rows[0]["body"] == "Short official note"


def test_youtube_channel_id_and_atom():
    assert channel_id_from_input("https://www.youtube.com/channel/UC1234567890123456789012") == "UC1234567890123456789012"
    xml = (FIXTURES / "youtube.xml").read_text(encoding="utf-8")
    rows = fetch_uploads("UCdemo000000000000000001", {"id": "yt-demo", "title": "Demo Channel", "section": "other"}, xml_text=xml)
    assert rows[0]["kind"] == "video"
    assert "youtube.com/watch" in rows[0]["url"]
    html = '''
      <link rel="canonical" href="https://www.youtube.com/channel/UCnxQ8o9RpqxGF2oLHcCn9VQ">
      <link rel="alternate" href="https://www.youtube.com/feeds/videos.xml?channel_id=UCnxQ8o9RpqxGF2oLHcCn9VQ">
      "channelId":"UCt7fwAhXDy3oNFTAzF2o8Pw"
    '''
    assert channel_id_from_public_page(html) == "UCnxQ8o9RpqxGF2oLHcCn9VQ"
    page = '''<script>var ytInitialData = {"contents":[{"lockupViewModel":{"contentId":"dQw4w9wgGcQ","metadata":{"lockupMetadataViewModel":{"title":{"content":"Studio session"},"metadata":{"contentMetadataViewModel":{"metadataRows":[{"metadataParts":[{"text":{"content":"1d ago"}}]}]}}}}}}]};</script>'''
    page_rows = parse_channel_videos_page(page, {"id": "yt-demo", "title": "Demo Channel", "section": "other"})
    assert page_rows[0]["kind"] == "video"
    assert page_rows[0]["title"] == "Studio session"
    assert page_rows[0]["published_at"].startswith("20")
    api_rows = rows_from_playlist_items(
        {
            "items": [
                {
                    "snippet": {
                        "title": "Charli XCX vs. Sky Ferreira",
                        "description": "A review.",
                        "publishedAt": "2026-12-28T12:00:00Z",
                        "resourceId": {"videoId": "abc123xyz01"},
                    },
                    "contentDetails": {"videoId": "abc123xyz01", "videoPublishedAt": "2026-12-28T12:00:00Z"},
                    "status": {"privacyStatus": "public"},
                },
                {
                    "snippet": {"title": "Private video", "resourceId": {"videoId": "private0001"}},
                    "contentDetails": {"videoId": "private0001"},
                    "status": {"privacyStatus": "private"},
                },
            ]
        },
        {"id": "yt-demo", "title": "fantano", "section": "other"},
    )
    assert len(api_rows) == 1
    assert api_rows[0]["kind"] == "video"
    assert api_rows[0]["url"] == "https://www.youtube.com/watch?v=abc123xyz01"
    assert api_rows[0]["published_at"] == "2026-12-28T12:00:00Z"


def test_fetch_uploads_uses_data_api_when_feed_fails(monkeypatch):
    def boom(url, timeout=20.0, retries=3):
        if "feeds/videos.xml" in url:
            raise RuntimeError("feed 503")
        raise AssertionError(f"unexpected fetch {url}")

    def fake_api(channel_id, source, api_key, limit=8):
        assert api_key == "test-key"
        source["uploads_playlist_id"] = "UUdemo"
        return [
            {
                "id": "c_api",
                "kind": "video",
                "title": "API upload",
                "url": "https://www.youtube.com/watch?v=apiupload1",
                "source": source["id"],
            }
        ]

    monkeypatch.setattr("briefing.ingest.youtube.fetch_text", boom)
    monkeypatch.setattr("briefing.ingest.youtube.fetch_uploads_via_api", fake_api)
    source = {"id": "yt-demo", "title": "fantano", "section": "other"}
    rows = fetch_uploads("UCnxQ8o9RpqxGF2oLHcCn9VQ", source, api_key="test-key")
    assert rows[0]["title"] == "API upload"
    assert source["uploads_playlist_id"] == "UUdemo"


def test_demo_seed_uses_catalog_and_top_youtube(tmp_path: Path):
    store = _store(tmp_path)
    seed_demo(store, "http://127.0.0.1:8765")
    titles = {row["title"] for row in store.subscriptions()}
    assert "The Verge" in titles
    assert "Pitchfork" in titles
    assert "Ontario Newsroom" in titles
    assert "City of Toronto" in titles
    assert {"CTV News", "CNN", "Fox News"} <= titles
    assert "CBC Toronto" not in titles
    assert "Demo Articles" not in titles
    for channel in DEMO_YOUTUBE:
        assert channel["title"] in titles
    assert all(row.get("type") in {"rss", "youtube"} for row in store.subscriptions())
    assert store.data.get("demo") is True
    assert store.data.get("demo_history_applied") is False


def _seed_four(store: StateStore) -> None:
    feeds = _fetch_map()
    add_rss_feed(store, "https://example.local/article.xml", title="Demo Articles", kind="article")
    add_rss_feed(store, "https://example.local/podcast.xml", title="Demo Podcast", kind="podcast")
    add_rss_feed(store, "https://example.local/newsletter.xml", title="Demo Newsletter", kind="newsletter")
    store.add_subscription(
        {
            "id": "yt-demo",
            "type": "youtube",
            "kind": "video",
            "title": "Demo Channel",
            "url": "https://example.local/youtube.xml",
            "channel_id": "UCdemo000000000000000001",
            "section": "other",
        }
    )
    mapping = {
        "https://example.local/article.xml": feeds["article"],
        "https://example.local/podcast.xml": feeds["podcast"],
        "https://example.local/newsletter.xml": feeds["newsletter"],
        "https://example.local/youtube.xml": feeds["youtube"],
    }
    ingest_subscriptions(store, fetch=lambda url: mapping[url], edition_date="2026-12-29")


def test_edition_groups_cites_and_treats_kinds_alike(tmp_path: Path):
    store = _store(tmp_path)
    _seed_four(store)
    edition = build_edition(store, edition_date="2026-12-29")
    kinds = {item["kind"] for item in edition["items"]}
    assert {"article", "podcast", "newsletter", "video"} <= kinds
    assert edition["groups"]
    assert edition["citations"]
    assert all(cite["url"] and cite["title"] for cite in edition["citations"])
    # source_cap leaves extra articles unseen, so catch-up is a one-liner.
    assert any(row["source_title"] == "Demo Articles" for row in edition["catch_up"])
    dates = {row["date"] for row in edition["coming_up"]}
    assert "2027-01-15" in dates
    assert "2027-03-03" in dates


def test_skip_memory_no_growing_list_and_no_delete(tmp_path: Path):
    store = _store(tmp_path)
    _seed_four(store)
    edition = build_edition(store, edition_date="2026-12-29")
    slate_ids = [item["id"] for item in edition["items"]]
    mark_shown(store, slate_ids)
    skip_item(store, slate_ids[0])
    save_item(store, slate_ids[1])
    # Shown unread items leave the next candidate pool. Skipped items do not return.
    store.data["editions"].pop("2026-12-30", None)
    next_edition = build_edition(store, edition_date="2026-12-30")
    next_ids = {item["id"] for item in next_edition["items"]}
    assert slate_ids[0] not in next_ids
    assert slate_ids[1] not in next_ids
    assert store.state_of(slate_ids[0]) == "skipped"
    assert store.state_of(slate_ids[1]) == "saved"
    # Unread shown items remain in history.
    assert slate_ids[2] in store.data["items"]
    assert store.state_of(slate_ids[2]) == "shown"
    assert len(store.data["items"]) >= 4


def test_calendar_check_and_confirmed_write(tmp_path: Path):
    store = _store(tmp_path)
    _seed_four(store)
    add_local_event(store, "Budget vote", "2027-01-15")
    edition = build_edition(store, edition_date="2026-12-29")
    budget = next(row for row in edition["coming_up"] if row["date"] == "2027-01-15")
    assert budget["on_calendar"] is True
    reading = next(row for row in edition["coming_up"] if row["date"] == "2027-03-03")
    assert reading["on_calendar"] is False
    try:
        write_confirmed_event(store, "Reading", "2027-03-03", confirmed=False)
        raise AssertionError("write without confirm should fail")
    except ValueError:
        pass
    write_confirmed_event(store, "Reading", "2027-03-03", confirmed=True)
    assert any(ev["date"] == "2027-03-03" for ev in store.data["calendar_events"])


def test_push_edition_ready_and_requested_reminder(tmp_path: Path):
    store = _store(tmp_path)
    _seed_four(store)
    result = run_morning(
        store,
        edition_date="2026-12-29",
        fetch=lambda url: _fetch_map()[
            {
                "https://example.local/article.xml": "article",
                "https://example.local/podcast.xml": "podcast",
                "https://example.local/newsletter.xml": "newsletter",
                "https://example.local/youtube.xml": "youtube",
            }[url]
        ],
    )
    assert result["notice"]["type"] == "edition_ready"
    coming = result["edition"]["coming_up"][0]
    # A reminder is not sent until the user asks.
    assert due_reminders(store, today="2027-01-15") == []
    request_reminder(store, coming["id"], day=coming["date"], title=coming["title"])
    sent = due_reminders(store, today=coming["date"])
    assert sent and sent[0]["type"] == "coming_up"


def test_extract_future_dates():
    dates = extract_dates("Vote on January 15, 2027 and 2027-03-03.", today=parse_today("2026-12-29"))
    assert [d.isoformat() for d in dates] == ["2027-01-15", "2027-03-03"]
