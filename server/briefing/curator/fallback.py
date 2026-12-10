from __future__ import annotations

from collections import Counter
from typing import Any

from briefing.config import CuratorConfig
from briefing.repo.memory import MemoryRepo


def code_fallback(
    repo: MemoryRepo,
    edition_date: str,
    errors: list[dict[str, Any]] | None,
    config: CuratorConfig,
) -> dict[str, Any]:
    """Deterministic slate under the same caps; no model."""
    cards = repo.get_snapshot_cards(edition_date)
    recent = set(repo.recent_urls)

    def sort_key(card: dict[str, Any]) -> tuple:
        kw_score = 0.0
        for word, meta in repo.profile.keywords.items():
            blob = f"{card.get('title', '')} {card.get('excerpt', '')}".lower()
            if word.lower() in blob:
                kw_score += float(meta.get("weight", 1.0))
        return (-kw_score, card.get("published_at") or "", card["id"])

    cards_sorted = sorted(cards, key=sort_key)
    picked: list[dict[str, Any]] = []
    source_counts: Counter[str] = Counter()
    show_counts: Counter[str] = Counter()
    cluster_counts: Counter[str] = Counter()
    section_counts: Counter[str] = Counter()

    # Prefer filling required groups first
    group_weight: Counter[str] = Counter()
    for meta in repo.profile.keywords.values():
        g = meta.get("group")
        if g:
            group_weight[g] += float(meta.get("weight", 1.0))
    required = {g for g, w in group_weight.items() if w >= 1.0}

    def try_add(card: dict[str, Any]) -> bool:
        item = repo.get_item(card["id"]) or {}
        source = item.get("source") or card.get("source") or "unknown"
        if source_counts[source] >= config.source_cap:
            return False
        if item.get("kind") == "episode" and item.get("show"):
            if show_counts[str(item["show"])] >= config.show_cap:
                return False
        cluster = str(item.get("cluster") or card["id"])
        if cluster_counts[cluster] >= config.cluster_cap:
            return False
        url = item.get("url") or card.get("url")
        if url and url in recent and len(cards_sorted) > config.min_items:
            # soft skip if alternatives exist
            pass
        section = card.get("section") or "other"
        picked.append(
            {
                "id": card["id"],
                "section": section,
                "why": "Matched keyword weight in the snapshot.",
            }
        )
        source_counts[source] += 1
        if item.get("kind") == "episode" and item.get("show"):
            show_counts[str(item["show"])] += 1
        cluster_counts[cluster] += 1
        section_counts[section] += 1
        return True

    # Pass 1: one per required section if available
    for section in required:
        if section_counts[section] > 0:
            continue
        for card in cards_sorted:
            if card.get("section") == section and try_add(card):
                break

    # Pass 2: fill to cap
    for card in cards_sorted:
        if len(picked) >= config.item_cap:
            break
        if any(p["id"] == card["id"] for p in picked):
            continue
        try_add(card)

    # If still short of min_items, take anything legal left
    if len(picked) < config.min_items:
        for card in cards_sorted:
            if len(picked) >= config.min_items:
                break
            if any(p["id"] == card["id"] for p in picked):
                continue
            try_add(card)

    coverage = {s: section_counts.get(s, 0) for s in ("tech", "economy", "politics", "other")}
    gaps = ["curator_plan_failed"]
    if errors:
        gaps.extend(sorted({e.get("code", "error") for e in errors if e.get("code")}))
    for section in required:
        if coverage.get(section, 0) == 0:
            gaps.append(f"{section}: empty after fallback")

    ids = [p["id"] for p in picked]
    plan = {
        "theme": "Morning briefing (automatic curation).",
        "gist": f"Automatic curation selected {len(picked)} items after the curator plan failed.",
        "must_read_ids": ids[: min(3, len(ids))],
        "items": picked,
        "coverage": coverage,
        "gaps": gaps,
    }
    return plan


def persist_fallback(
    repo: MemoryRepo,
    edition_date: str,
    plan: dict[str, Any],
) -> None:
    repo.persist_edition(
        edition_date,
        plan,
        status="fallback",
        curation_mode="fallback",
        report=plan.get("gist"),
    )
