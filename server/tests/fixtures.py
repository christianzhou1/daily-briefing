from __future__ import annotations

from briefing.config import Profile
from briefing.repo.memory import MemoryRepo


def seed_repo() -> MemoryRepo:
    repo = MemoryRepo(
        profile=Profile(
            keywords={
                "android": {"weight": 1.5, "group": "tech"},
                "fed": {"weight": 1.2, "group": "economy"},
                "election": {"weight": 1.0, "group": "politics"},
            },
            mutes=["horoscope"],
            sources={"wire": {"tier": 1}, "blog": {"tier": 3}},
        )
    )
    repo.items = {
        "c_tech1": {
            "kind": "document",
            "title": "Android 16 beta expands device AI",
            "source": "wire",
            "section": "tech",
            "excerpt": "Google expands on-device Android AI features in the beta.",
            "body": "Google expands on-device Android AI features in the beta for Pixel phones.",
            "url": "https://example.com/android",
            "cluster": "android-ai",
        },
        "c_tech2": {
            "kind": "document",
            "title": "Chipmakers post uneven guidance",
            "source": "blog",
            "section": "tech",
            "excerpt": "Semiconductor firms gave mixed quarterly guidance.",
            "body": "Semiconductor firms gave mixed quarterly guidance amid inventory digestion.",
            "url": "https://example.com/chips",
            "cluster": "chips",
        },
        "c_econ1": {
            "kind": "document",
            "title": "Fed holds rates steady",
            "source": "reuters",
            "section": "economy",
            "excerpt": "The Federal Reserve held rates and signaled patience.",
            "body": "The Federal Reserve held rates steady and signaled patience on cuts.",
            "url": "https://example.com/fed",
            "cluster": "fed",
        },
        "c_pol1": {
            "kind": "document",
            "title": "Election officials certify remaining tallies",
            "source": "ap",
            "section": "politics",
            "excerpt": "Officials certified remaining election tallies overnight.",
            "body": "Officials certified remaining election tallies overnight across several states.",
            "url": "https://example.com/election",
            "cluster": "election",
        },
        "c_other1": {
            "kind": "document",
            "title": "City opens new riverside park",
            "source": "blog",
            "section": "other",
            "excerpt": "A riverside park opened with weekend programming.",
            "body": "A riverside park opened with weekend programming for families.",
            "url": "https://example.com/park",
            "cluster": "park",
        },
    }
    return repo


def valid_plan(ids: list[str], sections: list[str]) -> dict:
    items = []
    coverage = {"tech": 0, "economy": 0, "politics": 0, "other": 0}
    for item_id, section in zip(ids, sections, strict=True):
        title_word = {
            "c_tech1": "Android",
            "c_tech2": "guidance",
            "c_econ1": "Fed",
            "c_pol1": "election",
            "c_other1": "park",
        }[item_id]
        items.append(
            {
                "id": item_id,
                "section": section,
                "why": f"{title_word} coverage for today's briefing.",
            }
        )
        coverage[section] += 1
    return {
        "theme": "Rates hold while Android AI and chips set the tech tone.",
        "gist": "The Fed held rates. Android AI expanded. Chip guidance was uneven. Election tallies continued.",
        "must_read_ids": ids[:3],
        "items": items,
        "coverage": coverage,
        "gaps": [],
    }
