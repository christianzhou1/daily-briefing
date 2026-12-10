from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
from typing import Any

from briefing.agent.types import CuratorFail, CuratorOk, ModelResponse
from briefing.config import CuratorConfig
from briefing.curator.fallback import code_fallback, persist_fallback
from briefing.curator.loop import run_curator
from briefing.repo.memory import MemoryRepo

ModelFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], ModelResponse]


@dataclass
class MorningResult:
    edition_date: str
    skipped: bool = False
    curation_mode: str | None = None
    plan: dict[str, Any] | None = None
    curator: CuratorOk | CuratorFail | None = None


def _tzinfo(name: str):
    if name.upper() == "UTC":
        return dt_timezone.utc
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:
        # Windows often needs the tzdata package for IANA names.
        return dt_timezone.utc


def local_edition_date(timezone: str, now: datetime | None = None) -> str:
    tz = _tzinfo(timezone)
    current = now.astimezone(tz) if now else datetime.now(tz)
    return current.date().isoformat()


def prepare_pool(repo: MemoryRepo, edition_date: str) -> None:
    """Freeze today's candidates.

    Full ingest/gate comes later. For now: if a snapshot is already set (tests
    or a prior ingest), leave it. Otherwise snapshot every known item id.
    """
    if repo.get_snapshot_ids(edition_date):
        return
    repo.set_snapshot(edition_date, list(repo.items.keys()))


def write_report(plan: dict[str, Any]) -> str:
    """One-shot report placeholder grounded on curated ids only."""
    ids = ", ".join(row["id"] for row in plan.get("items") or [])
    theme = plan.get("theme") or ""
    gist = plan.get("gist") or ""
    return f"{theme}\n\n{gist}\n\nSources: {ids}"


def morning_job(
    repo: MemoryRepo,
    *,
    model_fn: ModelFn,
    config: CuratorConfig | None = None,
    now: datetime | None = None,
    edition_date: str | None = None,
    prepare: bool = True,
) -> MorningResult:
    config = config or CuratorConfig()
    edition_date = edition_date or local_edition_date(config.timezone, now)

    if repo.edition_exists(edition_date, {"ready", "fallback"}):
        return MorningResult(edition_date=edition_date, skipped=True)

    if prepare:
        prepare_pool(repo, edition_date)

    result = run_curator(
        edition_date,
        exclude_ids=[],
        repo=repo,
        model_fn=model_fn,
        config=config,
    )

    if isinstance(result, CuratorOk):
        report = write_report(result.plan)
        repo.persist_edition(
            edition_date,
            result.plan,
            status="ready",
            curation_mode="agent",
            report=report,
        )
        return MorningResult(
            edition_date=edition_date,
            curation_mode="agent",
            plan=result.plan,
            curator=result,
        )

    plan = code_fallback(repo, edition_date, result.errors, config)
    persist_fallback(repo, edition_date, plan)
    return MorningResult(
        edition_date=edition_date,
        curation_mode="fallback",
        plan=plan,
        curator=result,
    )


def run_more(
    repo: MemoryRepo,
    edition_date: str,
    *,
    model_fn: ModelFn,
    exclude_ids: list[str],
    cap: int = 5,
    config: CuratorConfig | None = None,
) -> CuratorOk | CuratorFail:
    """Append-only more-items path (skips prepare_pool)."""
    config = config or CuratorConfig()
    more_config = CuratorConfig(
        timezone=config.timezone,
        max_steps=config.max_steps,
        max_submit_fails=config.max_submit_fails,
        read_budget=config.read_budget,
        read_char_cap=config.read_char_cap,
        item_cap=cap,
        min_items=min(config.min_items, cap),
        source_cap=config.source_cap,
        show_cap=config.show_cap,
        cluster_cap=config.cluster_cap,
        require_inspected_ids=config.require_inspected_ids,
    )
    return run_curator(
        edition_date,
        exclude_ids=exclude_ids,
        repo=repo,
        model_fn=model_fn,
        config=more_config,
    )
