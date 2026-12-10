from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from briefing.config import Profile
from briefing.repo.memory import MemoryRepo

CSV_FIELDS = [
    "id",
    "kind",
    "title",
    "source",
    "section",
    "excerpt",
    "body",
    "url",
    "cluster",
    "show",
    "published_at",
]


def write_candidates_csv(path: Path | str, rows: list[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})


def load_repo_from_csv(
    path: Path | str,
    *,
    edition_date: str,
    profile: Profile | None = None,
) -> MemoryRepo:
    path = Path(path)
    repo = MemoryRepo(profile=profile or default_profile())
    ids: list[str] = []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for i, row in enumerate(reader):
            item_id = (row.get("id") or "").strip() or f"c_row_{i}"
            item = {
                "kind": (row.get("kind") or "document").strip() or "document",
                "title": (row.get("title") or "").strip(),
                "source": (row.get("source") or "unknown").strip() or "unknown",
                "section": (row.get("section") or "other").strip() or "other",
                "excerpt": (row.get("excerpt") or "").strip(),
                "body": (row.get("body") or "").strip(),
                "url": (row.get("url") or "").strip() or None,
                "cluster": (row.get("cluster") or item_id).strip() or item_id,
                "show": (row.get("show") or "").strip() or None,
                "published_at": (row.get("published_at") or "").strip() or None,
            }
            if not item["excerpt"] and item["body"]:
                item["excerpt"] = item["body"][:240]
            if not item["body"] and item["excerpt"]:
                item["body"] = item["excerpt"]
            repo.items[item_id] = item
            ids.append(item_id)
    repo.set_snapshot(edition_date, ids)
    return repo


def default_profile() -> Profile:
    return Profile(
        keywords={
            "android": {"weight": 1.5, "group": "tech"},
            "openai": {"weight": 1.4, "group": "tech"},
            "ai": {"weight": 1.2, "group": "tech"},
            "fed": {"weight": 1.3, "group": "economy"},
            "rates": {"weight": 1.1, "group": "economy"},
            "election": {"weight": 1.0, "group": "politics"},
            "congress": {"weight": 1.0, "group": "politics"},
        },
        mutes=["horoscope", "celebrity gossip"],
        sources={},
    )


def starter_candidates() -> list[dict[str, Any]]:
    """Diverse offline pool so curate works without network."""
    return [
        {
            "id": "c_tech_android",
            "kind": "document",
            "title": "Android 16 beta expands on-device AI features",
            "source": "android-blog",
            "section": "tech",
            "excerpt": "Google expands on-device Android AI in the latest beta for Pixel devices.",
            "body": (
                "Google expands on-device Android AI features in the latest beta. "
                "Pixel devices gain better offline summarization and notification ranking. "
                "The company says private compute stays on device where possible."
            ),
            "url": "https://example.com/android-16-ai",
            "cluster": "android-ai",
        },
        {
            "id": "c_tech_openai",
            "kind": "document",
            "title": "OpenAI ships new API tooling for agents",
            "source": "openai",
            "section": "tech",
            "excerpt": "OpenAI announced API updates aimed at multi-step agent workflows.",
            "body": (
                "OpenAI announced API updates aimed at multi-step agent workflows, "
                "including better tool-calling examples and latency guidance. "
                "The post focuses on developers building orchestration loops."
            ),
            "url": "https://example.com/openai-agents-api",
            "cluster": "openai-api",
        },
        {
            "id": "c_tech_chips",
            "kind": "document",
            "title": "Chipmakers post uneven quarterly guidance",
            "source": "reuters-tech",
            "section": "tech",
            "excerpt": "Semiconductor firms gave mixed guidance amid inventory digestion.",
            "body": (
                "Semiconductor firms gave mixed quarterly guidance amid inventory digestion. "
                "Some suppliers cited recovering handset demand while datacenter AI parts stayed strong."
            ),
            "url": "https://example.com/chip-guidance",
            "cluster": "chips",
        },
        {
            "id": "c_econ_fed",
            "kind": "document",
            "title": "Fed holds rates steady and signals patience",
            "source": "reuters",
            "section": "economy",
            "excerpt": "The Federal Reserve held rates and emphasized data dependence.",
            "body": (
                "The Federal Reserve held rates steady and signaled patience on cuts. "
                "Officials pointed to sticky services inflation and a still-resilient labor market."
            ),
            "url": "https://example.com/fed-hold",
            "cluster": "fed",
        },
        {
            "id": "c_econ_housing",
            "kind": "document",
            "title": "Mortgage rates ease but housing supply stays tight",
            "source": "wsj",
            "section": "economy",
            "excerpt": "Mortgage rates eased slightly while listings remained limited in many metros.",
            "body": (
                "Mortgage rates eased slightly this week while housing supply stayed tight in many metros. "
                "Economists said affordability remains the binding constraint for first-time buyers."
            ),
            "url": "https://example.com/housing",
            "cluster": "housing",
        },
        {
            "id": "c_pol_election",
            "kind": "document",
            "title": "Election officials certify remaining statewide tallies",
            "source": "ap",
            "section": "politics",
            "excerpt": "Officials certified remaining election tallies overnight.",
            "body": (
                "Officials certified remaining election tallies overnight across several states. "
                "The certifications close routine post-election canvassing steps."
            ),
            "url": "https://example.com/election-certify",
            "cluster": "election",
        },
        {
            "id": "c_pol_congress",
            "kind": "document",
            "title": "Congress advances narrow funding measure",
            "source": "politico",
            "section": "politics",
            "excerpt": "Lawmakers advanced a narrow funding measure to avoid a lapse.",
            "body": (
                "Lawmakers advanced a narrow funding measure intended to avoid a government funding lapse. "
                "Leaders framed the vote as a bridge while broader talks continue."
            ),
            "url": "https://example.com/funding-measure",
            "cluster": "congress-funding",
        },
        {
            "id": "c_other_science",
            "kind": "document",
            "title": "Researchers publish open dataset for climate sensors",
            "source": "nature-news",
            "section": "other",
            "excerpt": "A consortium released an open dataset from distributed climate sensors.",
            "body": (
                "A research consortium released an open dataset from distributed climate sensors. "
                "The release includes documentation for city-scale heat and air-quality readings."
            ),
            "url": "https://example.com/climate-dataset",
            "cluster": "climate-data",
        },
        {
            "id": "e_daily_1",
            "kind": "episode",
            "title": "The Daily: What the rate hold means for borrowers",
            "source": "nyt-daily",
            "section": "economy",
            "excerpt": "Show notes summarize the Fed decision and borrower impact.",
            "body": (
                "Transcript excerpt: Hosts walk through the Federal Reserve decision to hold rates "
                "and what it means for mortgage and credit-card borrowers in the near term."
            ),
            "url": "https://example.com/daily-fed",
            "cluster": "fed",
            "show": "The Daily",
        },
        {
            "id": "c_tech_yc",
            "kind": "document",
            "title": "Y Combinator blog: patterns in agentic startups",
            "source": "yc",
            "section": "tech",
            "excerpt": "YC partners note common patterns among agent-focused founders.",
            "body": (
                "Y Combinator partners describe common patterns among agent-focused startups: "
                "narrow workflows, evaluation harnesses, and human escalation paths."
            ),
            "url": "https://example.com/yc-agents",
            "cluster": "yc-agents",
        },
    ]
