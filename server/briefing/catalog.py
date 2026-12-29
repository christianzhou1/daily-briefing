"""Editable RSS catalog for onboarding. Data, not code paths.

Ontario Newsroom and City of Toronto stay headline and link. CBC Toronto
is listed so the reader can explain the refusal, and automated ingest
rejects it until those terms are cleared.
"""

from __future__ import annotations

# headline_only: keep title and link, do not fetch or rewrite the page.
# blocked: listed for transparency, refused by automated ingest.
CATALOG: list[dict] = [
    {"id": "verge", "title": "The Verge", "category": "Technology", "kind": "article", "url": "https://www.theverge.com/rss/index.xml"},
    {"id": "ars", "title": "Ars Technica", "category": "Technology", "kind": "article", "url": "https://feeds.arstechnica.com/arstechnica/index"},
    {"id": "hn", "title": "Hacker News", "category": "Technology", "kind": "article", "url": "https://news.ycombinator.com/rss"},
    {"id": "bloomberg", "title": "Bloomberg Markets", "category": "Business and markets", "kind": "article", "url": "https://www.bloomberg.com/feeds/markets/news.rss", "headline_only": True},
    {"id": "ft", "title": "Financial Times", "category": "Business and markets", "kind": "article", "url": "https://www.ft.com/markets?format=rss", "headline_only": True},
    {"id": "bbc-business", "title": "BBC Business", "category": "Business and markets", "kind": "article", "url": "https://feeds.bbci.co.uk/news/business/rss.xml"},
    {"id": "bbc-world", "title": "BBC World", "category": "World and politics", "kind": "article", "url": "https://feeds.bbci.co.uk/news/world/rss.xml"},
    {"id": "guardian", "title": "The Guardian", "category": "World and politics", "kind": "article", "url": "https://www.theguardian.com/world/rss"},
    {"id": "npr-world", "title": "NPR World", "category": "World and politics", "kind": "article", "url": "https://feeds.npr.org/1004/rss.xml"},
    {"id": "quanta", "title": "Quanta Magazine", "category": "Science", "kind": "article", "url": "https://www.quantamagazine.org/feed/"},
    {"id": "nasa", "title": "NASA", "category": "Science", "kind": "article", "url": "https://www.nasa.gov/news-release/feed/"},
    {"id": "bbc-science", "title": "BBC Science and Environment", "category": "Science", "kind": "article", "url": "https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"},
    {"id": "stat", "title": "STAT", "category": "Health", "kind": "article", "url": "https://www.statnews.com/feed/", "headline_only": True},
    {"id": "npr-health", "title": "NPR Health", "category": "Health", "kind": "article", "url": "https://feeds.npr.org/1128/rss.xml"},
    {"id": "bbc-health", "title": "BBC Health", "category": "Health", "kind": "article", "url": "https://feeds.bbci.co.uk/news/health/rss.xml"},
    {"id": "atlantic", "title": "The Atlantic", "category": "Culture", "kind": "article", "url": "https://www.theatlantic.com/feed/channel/culture/", "headline_only": True},
    {"id": "pitchfork", "title": "Pitchfork", "category": "Culture", "kind": "article", "url": "https://pitchfork.com/feed/rss"},
    {"id": "lithub", "title": "Literary Hub", "category": "Culture", "kind": "article", "url": "https://lithub.com/feed/"},
    {"id": "espn", "title": "ESPN", "category": "Sports", "kind": "article", "url": "https://www.espn.com/espn/rss/news"},
    {"id": "bbc-sport", "title": "BBC Sport", "category": "Sports", "kind": "article", "url": "https://feeds.bbci.co.uk/sport/rss.xml"},
    {"id": "athletic", "title": "The Athletic", "category": "Sports", "kind": "article", "url": "https://www.nytimes.com/athletic/rss/news/", "headline_only": True},
    {"id": "ontario", "title": "Ontario Newsroom", "category": "Local", "kind": "article", "url": "https://news.ontario.ca/newsroom/en/rss/allnews.rss", "headline_only": True},
    {"id": "toronto", "title": "City of Toronto", "category": "Local", "kind": "article", "url": "https://www.toronto.ca/news/feed/", "headline_only": True},
    {
        "id": "cbc-toronto",
        "title": "CBC Toronto",
        "category": "Local",
        "kind": "article",
        "url": "https://www.cbc.ca/webfeed/rss/rss-canada-toronto",
        "blocked": True,
        "blocked_reason": "CBC terms restrict non-private RSS use and AI use of CBC content.",
    },
]


def catalog_by_id(catalog_id: str) -> dict | None:
    for row in CATALOG:
        if row["id"] == catalog_id:
            return dict(row)
    return None
