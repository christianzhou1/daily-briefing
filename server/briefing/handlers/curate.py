from __future__ import annotations

from typing import Any

from briefing.config import CuratorConfig
from briefing.curator.morning import morning_job, run_more
from briefing.repo.memory import MemoryRepo


def handler(
    event: dict[str, Any],
    *,
    repo: MemoryRepo,
    model_fn,
    config: CuratorConfig | None = None,
) -> dict[str, Any]:
    """Lambda-style entry. model_fn is injected (fake locally, OpenAI adapter later)."""
    config = config or CuratorConfig()
    mode = event.get("mode", "morning")

    if mode == "morning":
        result = morning_job(repo, model_fn=model_fn, config=config)
        return {
            "edition_date": result.edition_date,
            "skipped": result.skipped,
            "curation_mode": result.curation_mode,
            "ok": result.curation_mode in {"agent", "fallback"} or result.skipped,
            "item_count": len((result.plan or {}).get("items") or []),
        }

    if mode == "more":
        edition_date = event["edition_date"]
        outcome = run_more(
            repo,
            edition_date,
            model_fn=model_fn,
            exclude_ids=list(event.get("exclude_ids") or []),
            cap=int(event.get("cap") or 5),
            config=config,
        )
        return {
            "edition_date": edition_date,
            "ok": outcome.ok,
            "reason": getattr(outcome, "reason", None),
            "plan": getattr(outcome, "plan", None),
            "errors": getattr(outcome, "errors", None),
        }

    raise ValueError(f"unknown mode: {mode}")
