"""Calendar is the only private source in the MVP.

Google Calendar is the first provider because YouTube already uses a Google
client. When OAuth is not configured, a local calendar stored with the
edition is enough to check Coming Up dates. Writes happen only after the
user confirms.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from briefing.ingest.feeds import USER_AGENT
from briefing.repo.state import StateStore

CALENDAR_LIST = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def list_local_events(store: StateStore) -> list[dict[str, Any]]:
    return list(store.data.get("calendar_events") or [])


def add_local_event(store: StateStore, title: str, day: str, *, event_id: str | None = None) -> dict[str, Any]:
    event = {
        "id": event_id or f"local-{day}-{len(store.data['calendar_events']) + 1}",
        "title": title,
        "date": day,
        "provider": "local",
    }
    store.data["calendar_events"].append(event)
    store.save()
    return event


def _google_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT}


def list_google_events(token: str, *, time_min: str, time_max: str) -> list[dict[str, Any]]:
    query = urlencode(
        {
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeMin": time_min,
            "timeMax": time_max,
        }
    )
    req = Request(f"{CALENDAR_LIST}?{query}", headers=_google_headers(token))
    with urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    events = []
    for item in payload.get("items") or []:
        start = (item.get("start") or {}).get("date") or (item.get("start") or {}).get("dateTime") or ""
        events.append(
            {
                "id": item.get("id"),
                "title": item.get("summary") or "",
                "date": start[:10],
                "provider": "google",
            }
        )
    return events


def insert_google_event(token: str, title: str, day: str) -> dict[str, Any]:
    # All-day insert uses exclusive end date, per Calendar events.insert.
    end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    body = json.dumps(
        {
            "summary": title,
            "start": {"date": day},
            "end": {"date": end},
        }
    ).encode("utf-8")
    req = Request(
        CALENDAR_LIST,
        data=body,
        headers={**_google_headers(token), "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(req, timeout=20) as resp:
        item = json.loads(resp.read().decode("utf-8"))
    return {"id": item.get("id"), "title": item.get("summary") or title, "date": day, "provider": "google"}


def calendar_events_for(store: StateStore, *, today: str, horizon_days: int = 90) -> list[dict[str, Any]]:
    token = (store.data.get("calendar_token") or {}).get("access_token")
    if token:
        start = date.fromisoformat(today)
        end = start + timedelta(days=horizon_days)
        try:
            return list_google_events(
                token,
                time_min=f"{start.isoformat()}T00:00:00Z",
                time_max=f"{end.isoformat()}T00:00:00Z",
            )
        except Exception:
            # Fall back to the local calendar so Coming Up still has a check.
            return list_local_events(store)
    return list_local_events(store)


def write_confirmed_event(store: StateStore, title: str, day: str, *, confirmed: bool) -> dict[str, Any]:
    if not confirmed:
        raise ValueError("Calendar writes need an explicit confirmation.")
    token = (store.data.get("calendar_token") or {}).get("access_token")
    if token:
        event = insert_google_event(token, title, day)
        store.data["calendar_events"].append(event)
        store.save()
        return event
    return add_local_event(store, title, day)
