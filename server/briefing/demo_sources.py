"""Demo subscriptions: the agreed RSS catalog plus a short YouTube slice.

The YouTube channels are from Christian's relevancy-sorted subscription list,
picked from the top of that list for pop culture, commentary, and music.
Three official news channels were added at his request and have no rank.
Channel ids come from each channel's public canonical URL so demo ingest can
use the public upload feed without an API key.
"""

from __future__ import annotations

# Relevancy rank is from the 29 Dec 2026 subscriptions page.
DEMO_YOUTUBE: list[dict[str, str]] = [
    {"title": "Frankie Fey", "handle": "FrankieFey", "channel_id": "UCSWdtggn4s1uG92diBbtZng", "rank": "1"},
    {"title": "underscores", "handle": "underscores", "channel_id": "UC7Dr19bFdqkkfREMITgY9Vg", "rank": "2"},
    {"title": "Swiftologist", "handle": "theswiftologist", "channel_id": "UCyXqzTEk29jozsuIqVSzSWA", "rank": "3"},
    {"title": "D'Angelo", "handle": "d-angelo.", "channel_id": "UCyV8SuQd21sFoPCiB0RgcrA", "rank": "5"},
    {"title": "Mic The Snare", "handle": "MicTheSnare", "channel_id": "UC3qbvcgOHXRIFIofXyd1vBw", "rank": "6"},
    {"title": "fantano", "handle": "fantano", "channel_id": "UCnxQ8o9RpqxGF2oLHcCn9VQ", "rank": "21"},
    {
        "title": "Schaffrillas Productions",
        "handle": "SchaffrillasProductions",
        "channel_id": "UC5UYMeKfZbFYnLHzoTJB1xA",
        "rank": "22",
    },
    {"title": "CTV News", "handle": "CTVNews", "channel_id": "UCi7Zk9baY1tvdlgxIML8MXg"},
    {"title": "CNN", "handle": "CNN", "channel_id": "UCupvZG-5ko_eiXAupbDfxWw"},
    {"title": "Fox News", "handle": "FoxNews", "channel_id": "UCXIJgqnII2ZOINSWNOGFThA"},
]
