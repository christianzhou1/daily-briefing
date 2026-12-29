"""Edition-ready notices and Coming Up reminders the user asked for.

The reader shows an inbox and can use the browser Notification API.
A reminder is sent only when the user requested that reminder.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from briefing.repo.state import StateStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def notify_edition_ready(store: StateStore, edition_date: str) -> dict[str, Any]:
    for note in store.data["notifications"]:
        if note.get("type") == "edition_ready" and note.get("edition_date") == edition_date:
            return note
    note = {
        "id": f"n-{uuid4().hex[:10]}",
        "type": "edition_ready",
        "edition_date": edition_date,
        "title": "Morning edition is ready",
        "body": f"Your edition for {edition_date} is ready to open.",
        "created_at": _now(),
        "delivered": False,
    }
    store.add_notification(note)
    store.save()
    return note


def request_reminder(store: StateStore, coming_up_id: str, *, day: str, title: str) -> dict[str, Any]:
    for row in store.data["reminders"]:
        if row.get("coming_up_id") == coming_up_id:
            return row
    reminder = {
        "id": f"r-{uuid4().hex[:10]}",
        "coming_up_id": coming_up_id,
        "date": day,
        "title": title,
        "requested": True,
        "sent": False,
    }
    store.data["reminders"].append(reminder)
    store.save()
    return reminder


def due_reminders(store: StateStore, *, today: str) -> list[dict[str, Any]]:
    sent = []
    for reminder in store.data["reminders"]:
        if not reminder.get("requested") or reminder.get("sent"):
            continue
        if reminder.get("date") > today:
            continue
        note = {
            "id": f"n-{uuid4().hex[:10]}",
            "type": "coming_up",
            "coming_up_id": reminder["coming_up_id"],
            "title": "Coming Up reminder",
            "body": f"{reminder.get('title')} is on {reminder.get('date')}.",
            "created_at": _now(),
            "delivered": False,
        }
        store.add_notification(note)
        reminder["sent"] = True
        sent.append(note)
    if sent:
        store.save()
    return sent


def mark_delivered(store: StateStore, note_id: str) -> None:
    for note in store.data["notifications"]:
        if note.get("id") == note_id:
            note["delivered"] = True
    store.save()
