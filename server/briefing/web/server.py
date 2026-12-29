"""Stdlib HTTP server for the morning reader.

No extra web framework: the MVP only needs to persist subscriptions, serve
today's edition, and accept skip, save, calendar, and reminder actions.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from briefing.calendar_sync import add_local_event, calendar_events_for, write_confirmed_event
from briefing.catalog import CATALOG
from briefing.demo_sources import DEMO_YOUTUBE
from briefing.edition import attach_calendar, edition_date_now
from briefing.google_oauth import (
    CALENDAR_SCOPES,
    YOUTUBE_SCOPE,
    authorization_url,
    exchange_code,
    google_configured,
    list_youtube_subscriptions,
)
from briefing.morning_mvp import run_morning
from briefing.push import mark_delivered, request_reminder
from briefing.history import history_item_list, history_views
from briefing.repo.state import StateStore
from briefing.skip_memory import mark_shown, read_item, save_item, saved_items, skip_item
from briefing.subscriptions import add_catalog_source, add_rss_feed, add_youtube_channel, import_opml

WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"
FIXTURE_DIR = WEB_DIR / "fixtures"
# Client-side pages in static/index.html. The server returns the same shell for
# each so a direct link or reload works. Keep in sync with PAGES in index.html.
READER_PAGES = {"/", "/index.html", "/coming-up", "/saved", "/history", "/sources"}


def seed_demo(store: StateStore, base_url: str) -> None:
    """Seed the agreed RSS catalog, a slice of the user's YouTube list, and news channels."""
    del base_url  # Demo now uses the live catalog and public YouTube upload feeds.
    for row in CATALOG:
        if row.get("blocked"):
            continue
        add_catalog_source(store, row["id"])
    for channel in DEMO_YOUTUBE:
        add_youtube_channel(
            store,
            channel["channel_id"],
            title=channel["title"],
            channel_id=channel["channel_id"],
        )
    store.data["demo"] = True
    store.save()


class ReaderApp:
    def __init__(self, store: StateStore, *, public_url: str):
        self.store = store
        self.public_url = public_url.rstrip("/")
        self.lock = threading.Lock()

    def snapshot(self) -> dict[str, Any]:
        today = edition_date_now()
        edition = self.store.data["editions"].get(today)
        if edition:
            events = calendar_events_for(self.store, today=today)
            edition = dict(edition)
            edition["coming_up"] = attach_calendar(edition.get("coming_up") or [], events)
            edition = _edition_with_live_states(self.store, edition)
        return {
            "today": today,
            "google_configured": google_configured(),
            "catalog": CATALOG,
            "subscriptions": self.store.subscriptions(),
            "edition": edition,
            "saved": saved_items(self.store),
            "history_list": history_item_list(self.store),
            "history_views": history_views(self.store),
            "coming_up": (edition or {}).get("coming_up") or [],
            "notifications": list(self.store.data.get("notifications") or []),
            "reminders": list(self.store.data.get("reminders") or []),
            "calendar_events": calendar_events_for(self.store, today=today),
        }


def _edition_with_live_states(store: StateStore, edition: dict[str, Any]) -> dict[str, Any]:
    """Show skip/save/read on the current slate without rebuilding the edition."""

    def live(item: dict[str, Any]) -> dict[str, Any]:
        row = dict(item)
        item_id = row.get("id")
        if item_id:
            row["state"] = store.state_of(item_id)
        return row

    edition["items"] = [live(item) for item in edition.get("items") or []]
    edition["groups"] = [
        {**group, "items": [live(item) for item in group.get("items") or []]}
        for group in edition.get("groups") or []
    ]
    layout = edition.get("layout")
    if isinstance(layout, dict):
        sections = []
        for section in layout.get("sections") or []:
            row = dict(section)
            if row.get("items"):
                row["items"] = [live(item) for item in row["items"]]
            sections.append(row)
        edition["layout"] = {**layout, "sections": sections}
    return edition


def make_handler(app: ReaderApp):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            sys_stderr = __import__("sys").stderr
            sys_stderr.write("%s - %s\n" % (self.address_string(), format % args))

        def _send(self, code: int, body: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code: int, payload: Any) -> None:
            self._send(code, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8"))

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/favicon.ico":
                self._send(204, b"", "image/x-icon")
                return
            if (path.rstrip("/") or "/") in READER_PAGES:
                html = (STATIC_DIR / "index.html").read_bytes()
                self._send(200, html, "text/html; charset=utf-8")
                return
            if path.startswith("/fixtures/"):
                name = path.rsplit("/", 1)[-1]
                target = FIXTURE_DIR / name
                if not target.is_file() or target.parent != FIXTURE_DIR:
                    self._json(404, {"error": "not found"})
                    return
                self._send(200, target.read_bytes(), "application/xml; charset=utf-8")
                return
            if path == "/api/state":
                with app.lock:
                    self._json(200, app.snapshot())
                return
            if path == "/api/history":
                query = parse_qs(parsed.query)
                expand = (query.get("expand") or ["0"])[0] in {"1", "true", "yes"}
                state = (query.get("state") or [""])[0].strip() or None
                limit_raw = (query.get("limit") or [""])[0].strip()
                limit = int(limit_raw) if limit_raw.isdigit() else None
                with app.lock:
                    listing = history_item_list(
                        app.store,
                        expand=expand,
                        state=state,
                        limit=limit,
                    )
                    self._json(
                        200,
                        {
                            **listing,
                            "history_views": history_views(app.store),
                        },
                    )
                return
            if path == "/oauth/google":
                if not google_configured():
                    self._json(400, {"error": "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET to authorize Google."})
                    return
                kind = (parse_qs(parsed.query).get("kind") or ["youtube"])[0]
                scopes = YOUTUBE_SCOPE if kind == "youtube" else CALENDAR_SCOPES
                url = authorization_url(
                    redirect_uri=f"{app.public_url}/oauth/callback",
                    scopes=scopes,
                    state=kind,
                )
                self.send_response(302)
                self.send_header("Location", url)
                self.end_headers()
                return
            if path == "/oauth/callback":
                query = parse_qs(parsed.query)
                code = (query.get("code") or [""])[0]
                kind = (query.get("state") or ["youtube"])[0]
                try:
                    token = exchange_code(code=code, redirect_uri=f"{app.public_url}/oauth/callback")
                except Exception as exc:
                    self._json(400, {"error": str(exc)})
                    return
                with app.lock:
                    if kind == "calendar":
                        app.store.data["calendar_token"] = token
                    else:
                        app.store.data["youtube_token"] = token
                    app.store.save()
                # Return to the page that holds the controls for this authorization.
                self.send_response(302)
                self.send_header("Location", "/coming-up" if kind == "calendar" else "/sources")
                self.end_headers()
                return
            self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                payload = self._read_json()
            except json.JSONDecodeError:
                self._json(400, {"error": "invalid json"})
                return
            try:
                with app.lock:
                    result = self._dispatch(path, payload)
            except (ValueError, KeyError) as exc:
                self._json(400, {"error": str(exc)})
                return
            except Exception as exc:
                self._json(500, {"error": str(exc)})
                return
            if result is None:
                self._json(404, {"error": "not found"})
                return
            self._json(200, result)

        def _dispatch(self, path: str, payload: dict[str, Any]) -> Any:
            store = app.store
            if path == "/api/subscriptions/catalog":
                return add_catalog_source(store, payload["catalog_id"])
            if path == "/api/subscriptions/rss":
                return add_rss_feed(
                    store,
                    payload["url"],
                    title=payload.get("title"),
                    kind=payload.get("kind") or "article",
                    headline_only=bool(payload.get("headline_only")),
                )
            if path == "/api/subscriptions/opml":
                return import_opml(store, payload["xml"], kind=payload.get("kind") or "podcast")
            if path == "/api/subscriptions/youtube":
                return add_youtube_channel(
                    store,
                    payload.get("channel") or "",
                    title=payload.get("title"),
                    api_key=os.environ.get("YOUTUBE_API_KEY"),
                    channel_id=payload.get("channel_id"),
                )
            if path == "/api/subscriptions/youtube/mine":
                token = (store.data.get("youtube_token") or {}).get("access_token")
                if not token:
                    raise ValueError("Authorize YouTube first.")
                added = []
                for channel in list_youtube_subscriptions(token):
                    added.append(
                        add_youtube_channel(
                            store,
                            channel["channel_id"],
                            title=channel["title"],
                            channel_id=channel["channel_id"],
                        )
                    )
                return {"added": added}
            if path == "/api/demo/seed":
                seed_demo(store, app.public_url)
                return {"ok": True, "subscriptions": store.subscriptions()}
            if path == "/api/morning":
                return run_morning(store, rebuild=bool(payload.get("rebuild")))
            if path == "/api/edition/open":
                today = edition_date_now()
                edition = store.data["editions"].get(today)
                if not edition:
                    raise ValueError("No edition for today yet.")
                ids = [item["id"] for item in edition.get("items") or []]
                mark_shown(store, ids)
                edition["opened"] = True
                store.save()
                return app.snapshot()
            if path == "/api/items/skip":
                skip_item(store, payload["id"])
                return {"ok": True}
            if path == "/api/items/save":
                save_item(store, payload["id"])
                return {"ok": True}
            if path == "/api/items/read":
                read_item(store, payload["id"])
                return {"ok": True}
            if path == "/api/calendar/local":
                return add_local_event(store, payload["title"], payload["date"])
            if path == "/api/calendar/confirm":
                return write_confirmed_event(
                    store,
                    payload["title"],
                    payload["date"],
                    confirmed=bool(payload.get("confirmed")),
                )
            if path == "/api/reminders":
                return request_reminder(
                    store,
                    payload["coming_up_id"],
                    day=payload["date"],
                    title=payload.get("title") or "",
                )
            if path == "/api/notifications/delivered":
                mark_delivered(store, payload["id"])
                return {"ok": True}
            return None

    return Handler


def serve(*, host: str, port: int, state_path: str, demo: bool = False) -> None:
    store = StateStore(state_path)
    public_url = os.environ.get("READER_PUBLIC_URL") or f"http://{host}:{port}"
    app = ReaderApp(store, public_url=public_url)
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    if demo:
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        seed_demo(store, public_url)
        run_morning(store, rebuild=True)
        print(f"Reader on {public_url}", flush=True)
        thread.join()
        return

    def tick() -> None:
        while True:
            threading.Event().wait(60)
            try:
                with app.lock:
                    today = edition_date_now()
                    if today not in store.data["editions"] and store.subscriptions():
                        run_morning(store, edition_date=today)
                    else:
                        from briefing.push import due_reminders

                        due_reminders(store, today=today)
            except Exception:
                continue

    thread = threading.Thread(target=tick, daemon=True)
    thread.start()
    print(f"Reader on {public_url}", flush=True)
    httpd.serve_forever()
