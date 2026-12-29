"""Google OAuth for YouTube subscriptions and Calendar.

Without GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, the reader still accepts
a YouTube channel id or /channel/UC… URL and uses the local calendar.
"""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube.readonly"
CALENDAR_SCOPES = (
    "https://www.googleapis.com/auth/calendar.readonly "
    "https://www.googleapis.com/auth/calendar.events"
)


def google_configured() -> bool:
    return bool(os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"))


def authorization_url(*, redirect_uri: str, scopes: str, state: str) -> str:
    query = urlencode(
        {
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": scopes,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return f"{AUTH_URL}?{query}"


def exchange_code(*, code: str, redirect_uri: str) -> dict[str, Any]:
    body = urlencode(
        {
            "code": code,
            "client_id": os.environ["GOOGLE_CLIENT_ID"],
            "client_secret": os.environ["GOOGLE_CLIENT_SECRET"],
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    req = Request(TOKEN_URL, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def list_youtube_subscriptions(access_token: str) -> list[dict[str, str]]:
    channels: list[dict[str, str]] = []
    page = ""
    for _ in range(4):
        query = urlencode(
            {
                "part": "snippet",
                "mine": "true",
                "maxResults": "50",
                **({"pageToken": page} if page else {}),
            }
        )
        req = Request(
            f"https://www.googleapis.com/youtube/v3/subscriptions?{query}",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        with urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        for item in payload.get("items") or []:
            snippet = item.get("snippet") or {}
            resource = snippet.get("resourceId") or {}
            channel_id = resource.get("channelId")
            if channel_id:
                channels.append({"channel_id": channel_id, "title": snippet.get("title") or channel_id})
        page = payload.get("nextPageToken") or ""
        if not page:
            break
    return channels
