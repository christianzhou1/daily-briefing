"""One morning run: ingest saved sources, build the edition, queue notices."""

from __future__ import annotations

from typing import Any

from briefing.calendar_sync import calendar_events_for
from briefing.demo_history import apply_demo_history
from briefing.edition import build_edition, edition_date_now
from briefing.ingest.pipeline import FetchFn, ingest_subscriptions
from briefing.push import due_reminders, notify_edition_ready
from briefing.repo.state import StateStore


def run_morning(
    store: StateStore,
    *,
    edition_date: str | None = None,
    fetch: FetchFn | None = None,
    rebuild: bool = False,
    namer: Any = None,
) -> dict[str, Any]:
    edition_date = edition_date or edition_date_now()
    ingest_kwargs = {"edition_date": edition_date}
    if fetch is not None:
        ingest_kwargs["fetch"] = fetch
    ingest = ingest_subscriptions(store, **ingest_kwargs)
    apply_demo_history(store)
    existing = store.data["editions"].get(edition_date)
    if rebuild or (existing and not existing.get("items") and store.data["items"]):
        store.data["editions"].pop(edition_date, None)
    events = calendar_events_for(store, today=edition_date)
    edition = build_edition(
        store,
        edition_date=edition_date,
        calendar_events=events,
        namer=namer,
    )
    notice = notify_edition_ready(store, edition_date)
    reminders = due_reminders(store, today=edition_date)
    return {"ingest": ingest, "edition": edition, "notice": notice, "reminders": reminders}
