from __future__ import annotations

from collections import Counter
from typing import Any

from briefing.config import SECTIONS, CuratorConfig
from briefing.curator.tools import tokenize
from briefing.repo.memory import MemoryRepo

WHY_MAX_LEN = 200


def validate_and_maybe_persist(
    plan: dict[str, Any],
    inspected_ids: set[str],
    exclude_ids: set[str] | list[str],
    *,
    repo: MemoryRepo,
    edition_date: str,
    config: CuratorConfig,
    persist: bool = True,
) -> dict[str, Any]:
    exclude = set(exclude_ids)
    errors: list[dict[str, Any]] = []
    errors.extend(check_schema(plan, config))
    if any(e.get("code") == "schema" for e in errors):
        return {"ok": False, "errors": errors}

    errors.extend(check_ids_in_snapshot(plan, repo, edition_date))
    errors.extend(check_not_in_exclude(plan, exclude))
    errors.extend(check_duplicates_mutes_caps_clusters(plan, repo, config))
    errors.extend(check_coverage_floors_and_counts(plan, repo, edition_date, config))
    errors.extend(check_must_reads(plan))
    errors.extend(check_why_grounding(plan, repo))
    if config.require_inspected_ids:
        errors.extend(check_inspected(plan, inspected_ids))

    if errors:
        return {"ok": False, "errors": errors}

    if persist:
        repo.persist_edition(
            edition_date,
            plan,
            status="ready",
            curation_mode="agent",
        )
    return {"ok": True, "plan": plan}


def check_schema(plan: Any, config: CuratorConfig) -> list[dict[str, Any]]:
    if not isinstance(plan, dict):
        return [{"code": "schema", "detail": "plan must be an object"}]
    errors: list[dict[str, Any]] = []
    theme = plan.get("theme")
    gist = plan.get("gist")
    if not isinstance(theme, str) or not theme.strip():
        errors.append({"code": "schema", "field": "theme"})
    elif len(theme) > 140:
        errors.append({"code": "schema", "field": "theme", "detail": "too long"})
    if not isinstance(gist, str) or not gist.strip():
        errors.append({"code": "schema", "field": "gist"})

    items = plan.get("items")
    if not isinstance(items, list):
        errors.append({"code": "schema", "field": "items"})
        return errors

    n = len(items)
    if n < config.min_items or n > config.item_cap:
        errors.append(
            {
                "code": "length_bounds",
                "detail": f"len(items)={n} not in [{config.min_items}, {config.item_cap}]",
            }
        )

    for i, row in enumerate(items):
        if not isinstance(row, dict):
            errors.append({"code": "schema", "field": f"items[{i}]"})
            continue
        if not isinstance(row.get("id"), str) or not row["id"]:
            errors.append({"code": "schema", "field": f"items[{i}].id"})
        section = row.get("section")
        if section not in SECTIONS:
            errors.append({"code": "schema", "field": f"items[{i}].section"})
        why = row.get("why")
        if not isinstance(why, str) or not why.strip():
            errors.append(
                {
                    "code": "schema",
                    "field": f"items[{i}].why",
                    "detail": "required non-empty string",
                }
            )
        elif len(why) > WHY_MAX_LEN:
            # Models often write 1–2 sentences slightly over the cap.
            row["why"] = _truncate_why(why, WHY_MAX_LEN)

    must = plan.get("must_read_ids")
    if not isinstance(must, list):
        errors.append({"code": "schema", "field": "must_read_ids"})
    coverage = plan.get("coverage")
    if not isinstance(coverage, dict):
        errors.append({"code": "schema", "field": "coverage"})
    else:
        for section in SECTIONS:
            raw = coverage.get(section, 0)
            if raw is None:
                raw = 0
            if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
                errors.append(
                    {
                        "code": "schema",
                        "field": f"coverage.{section}",
                        "detail": f"expected int, got {type(raw).__name__}",
                    }
                )
            elif isinstance(raw, str) and not raw.strip().lstrip("-").isdigit():
                errors.append(
                    {
                        "code": "schema",
                        "field": f"coverage.{section}",
                        "detail": f"expected int, got {raw!r}",
                    }
                )
    gaps = plan.get("gaps")
    if gaps is None:
        plan["gaps"] = []
    elif not isinstance(gaps, list):
        errors.append({"code": "schema", "field": "gaps"})
    return errors


def check_ids_in_snapshot(
    plan: dict[str, Any], repo: MemoryRepo, edition_date: str
) -> list[dict[str, Any]]:
    snap = set(repo.get_snapshot_ids(edition_date))
    errors = []
    for row in plan.get("items") or []:
        item_id = row.get("id")
        if item_id not in snap:
            errors.append({"code": "unknown_id", "id": item_id})
    return errors


def check_not_in_exclude(
    plan: dict[str, Any], exclude_ids: set[str]
) -> list[dict[str, Any]]:
    errors = []
    for row in plan.get("items") or []:
        item_id = row.get("id")
        if item_id in exclude_ids:
            errors.append({"code": "excluded_id", "id": item_id})
    return errors


def check_duplicates_mutes_caps_clusters(
    plan: dict[str, Any], repo: MemoryRepo, config: CuratorConfig
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    ids = [row.get("id") for row in plan.get("items") or []]
    seen: set[str] = set()
    for item_id in ids:
        if item_id in seen:
            errors.append({"code": "duplicate_id", "id": item_id})
        seen.add(item_id)

    mutes = [m.lower() for m in repo.profile.mutes]
    source_counts: Counter[str] = Counter()
    show_counts: Counter[str] = Counter()
    cluster_counts: Counter[str] = Counter()

    for item_id in ids:
        item = repo.get_item(item_id) or {}
        blob = " ".join(
            [
                str(item.get("title") or ""),
                str(item.get("excerpt") or ""),
                str(item.get("body") or ""),
            ]
        ).lower()
        for mute in mutes:
            if mute and mute in blob:
                errors.append({"code": "mute_hit", "id": item_id, "mute": mute})
                break
        source = item.get("source") or "unknown"
        source_counts[source] += 1
        if item.get("kind") == "episode" and item.get("show"):
            show_counts[str(item["show"])] += 1
        cluster = item.get("cluster") or item_id
        cluster_counts[str(cluster)] += 1

    for source, count in source_counts.items():
        if count > config.source_cap:
            errors.append(
                {"code": "source_cap", "source": source, "count": count}
            )
    for show, count in show_counts.items():
        if count > config.show_cap:
            errors.append({"code": "show_cap", "show": show, "count": count})
    for cluster, count in cluster_counts.items():
        if count > config.cluster_cap:
            errors.append(
                {"code": "cluster_cap", "cluster": cluster, "count": count}
            )
    return errors


def _coerce_coverage_count(raw: Any) -> tuple[int, str | None]:
    if raw is None or raw == "":
        return 0, None
    if isinstance(raw, bool):
        return 0, f"expected int, got bool"
    if isinstance(raw, (list, dict, tuple)):
        return 0, f"expected int, got {type(raw).__name__}"
    try:
        return int(raw), None
    except (TypeError, ValueError):
        return 0, f"expected int, got {raw!r}"


def check_coverage_floors_and_counts(
    plan: dict[str, Any],
    repo: MemoryRepo,
    edition_date: str,
    config: CuratorConfig,
) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    items = plan.get("items") or []
    tallies = Counter(row.get("section") for row in items)
    coverage = plan.get("coverage") or {}
    if not isinstance(coverage, dict):
        return errors  # schema check already reported

    for section in SECTIONS:
        declared, bad = _coerce_coverage_count(coverage.get(section, 0))
        if bad:
            errors.append(
                {
                    "code": "schema",
                    "field": f"coverage.{section}",
                    "detail": bad,
                }
            )
            continue
        actual = tallies.get(section, 0)
        if declared != actual:
            errors.append(
                {
                    "code": "coverage_mismatch",
                    "section": section,
                    "declared": declared,
                    "actual": actual,
                }
            )

    # Required groups: keyword groups with total weight >= 1.0
    group_weight: Counter[str] = Counter()
    for meta in repo.profile.keywords.values():
        group = meta.get("group")
        if group:
            group_weight[group] += float(meta.get("weight", 1.0))

    snap_sections = {
        c.get("section") for c in repo.get_snapshot_cards(edition_date)
    }
    for group, weight in group_weight.items():
        if weight < 1.0:
            continue
        if tallies.get(group, 0) == 0 and group in snap_sections:
            errors.append(
                {
                    "code": "coverage_floor",
                    "section": group,
                    "detail": "required group empty while snapshot had matches",
                }
            )
    _ = config
    return errors


def _truncate_why(why: str, limit: int) -> str:
    cut = why[:limit].rstrip()
    if " " in cut and len(why) > limit:
        cut = cut.rsplit(" ", 1)[0].rstrip(".,;: ")
    return cut if cut else why[:limit]


def check_must_reads(plan: dict[str, Any]) -> list[dict[str, Any]]:
    items = plan.get("items") or []
    ids = {row.get("id") for row in items}
    must = plan.get("must_read_ids") or []
    expected = min(3, len(items))
    errors: list[dict[str, Any]] = []

    if not isinstance(must, list):
        return [{"code": "must_read_invalid", "detail": "must_read_ids must be a list"}]

    # Models often return more than 3; keep priority order if every id is on the slate.
    if len(must) > expected and all(isinstance(m, str) and m in ids for m in must):
        plan["must_read_ids"] = list(must[:expected])
        must = plan["must_read_ids"]

    if len(must) != expected:
        errors.append(
            {
                "code": "must_read_invalid",
                "detail": (
                    f"must_read_ids must have exactly {expected} id(s) "
                    f"when there are {len(items)} items (got {len(must)})"
                ),
            }
        )
    for mid in must:
        if mid not in ids:
            errors.append({"code": "must_read_invalid", "id": mid})
    return errors


def check_why_grounding(
    plan: dict[str, Any], repo: MemoryRepo
) -> list[dict[str, Any]]:
    errors = []
    for row in plan.get("items") or []:
        item_id = row.get("id")
        item = repo.get_item(item_id) or {}
        why_tokens = tokenize(str(row.get("why") or ""))
        ground = tokenize(
            " ".join(
                [
                    str(item.get("title") or ""),
                    str(item.get("excerpt") or ""),
                    str(item.get("body") or "")[:2000],
                ]
            )
        )
        if not why_tokens or why_tokens.isdisjoint(ground):
            errors.append({"code": "why_ungrounded", "id": item_id})
    return errors


def check_inspected(
    plan: dict[str, Any], inspected_ids: set[str]
) -> list[dict[str, Any]]:
    errors = []
    for row in plan.get("items") or []:
        item_id = row.get("id")
        if item_id not in inspected_ids:
            errors.append({"code": "unread_id", "id": item_id})
    return errors
