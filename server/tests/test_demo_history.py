from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from briefing.demo_history import apply_demo_history
from briefing.history import history_item_list
from briefing.morning_mvp import run_morning
from briefing.repo.state import StateStore
from briefing.web.server import ReaderApp, seed_demo

TORONTO = ZoneInfo("America/Toronto")
NOW = datetime(2026, 12, 29, 9, 0, tzinfo=TORONTO)


def _store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path / "mvp-state.json")


def _item(item_id: str, *, day: str, source: str = "bbc") -> dict:
    return {
        "id": item_id,
        "kind": "article",
        "title": f"Story {item_id} on {day}",
        "source": source,
        "source_title": "BBC",
        "section": "other",
        "excerpt": f"Story {item_id}",
        "body": f"Story {item_id}",
        "url": f"https://example.local/{item_id}",
        "cluster": item_id,
        "published_at": f"{day}T15:00:00+00:00",
        "headline_only": False,
        "show": "",
    }


def _seed_span(store: StateStore) -> None:
    store.add_subscription({"id": "bbc", "title": "BBC", "kind": "article", "type": "rss"})
    days = [
        "2026-12-22",
        "2026-12-23",
        "2026-12-24",
        "2026-12-25",
        "2026-12-26",
        "2026-12-27",
        "2026-12-28",
        "2026-12-29",
    ]
    n = 0
    for day in days:
        # Newest day needs enough unseen items for the slate.
        count = 10 if day == "2026-12-29" else 6
        for _ in range(count):
            n += 1
            store.remember_item(_item(f"i{n:03d}", day=day))
    store.save()


def test_demo_history_pass_marks_mixed_states_and_keeps_recent_unseen(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    store.data["demo"] = True
    before = len(store.data["items"])
    result = apply_demo_history(store, now=NOW)
    assert result["applied"] is True
    assert len(store.data["items"]) == before
    states = [store.state_of(item_id) for item_id in store.data["items"]]
    assert "shown" in states
    assert "read" in states
    assert "skipped" in states
    assert "saved" in states
    assert "unseen" in states
    assert states.count("read") < before / 2
    assert states.count("saved") <= 3
    newest = [
        item_id
        for item_id, item in store.data["items"].items()
        if str(item.get("published_at") or "").startswith("2026-12-29")
    ]
    assert newest
    assert all(store.state_of(item_id) == "unseen" for item_id in newest)
    unseen = [item_id for item_id in store.data["items"] if store.state_of(item_id) == "unseen"]
    assert len(unseen) >= 12
    # A second pass does not rewrite the painted history.
    apply_demo_history(store, now=NOW)
    assert [store.state_of(item_id) for item_id in store.data["items"]] == states


def test_non_demo_store_is_unchanged(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    before = {item_id: store.state_of(item_id) for item_id in store.data["items"]}
    result = apply_demo_history(store, now=NOW)
    assert result["applied"] is False
    assert {item_id: store.state_of(item_id) for item_id in store.data["items"]} == before
    run_morning(
        store,
        edition_date="2026-12-29",
        fetch=lambda url: (_ for _ in ()).throw(RuntimeError("no fetch")),
    )
    assert all(store.state_of(item_id) == "unseen" for item_id in store.data["items"])
    assert store.data.get("demo") is False


def test_demo_morning_applies_history_after_ingest(tmp_path: Path):
    store = _store(tmp_path)
    seed_demo(store, "http://127.0.0.1:8765")
    _seed_span(store)
    store.data["demo"] = True
    run_morning(
        store,
        edition_date="2026-12-29",
        fetch=lambda url: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    states = {store.state_of(item_id) for item_id in store.data["items"]}
    assert {"shown", "read", "skipped", "saved", "unseen"} <= states
    assert store.data["demo_history_applied"] is True
    edition = store.data["editions"]["2026-12-29"]
    assert edition["items"]
    assert edition["catch_up"]


def test_history_item_list_returns_compact_default(tmp_path: Path):
    store = _store(tmp_path)
    _seed_span(store)
    store.data["demo"] = True
    apply_demo_history(store, now=NOW)
    stored = len(store.data["items"])
    listing = history_item_list(store, now=NOW)
    assert listing["item_count"] == stored
    assert listing["returned_count"] == 8
    assert listing["compact"] is True
    assert len(listing["history"]) == 8
    assert listing["counts"]["saved"] >= 1
    assert listing["counts"]["skipped"] >= 1
    expanded = history_item_list(store, now=NOW, expand=True)
    assert expanded["returned_count"] == stored
    assert expanded["compact"] is False
    skipped = history_item_list(store, now=NOW, state="skipped", expand=True)
    assert skipped["matched_count"] == listing["counts"]["skipped"]
    assert all(row["state"] == "skipped" for row in skipped["history"])
    saved = history_item_list(store, now=NOW, state="saved", expand=True)
    assert saved["matched_count"] == listing["counts"]["saved"]
    assert len(store.data["items"]) == stored
    app = ReaderApp(store, public_url="http://127.0.0.1:8765")
    snap = app.snapshot()
    assert "history" not in snap
    assert snap["history_list"]["compact"] is True
    assert snap["history_list"]["item_count"] == stored
    assert snap["history_list"]["returned_count"] == 8
