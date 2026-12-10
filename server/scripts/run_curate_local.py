"""Load a candidate CSV and run the curator loop with the OpenAI client."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from briefing.agent.openai_model import make_openai_model_fn
from briefing.config import CuratorConfig
from briefing.curator.morning import morning_job
from briefing.env import load_env
from briefing.repo.csv_pool import load_repo_from_csv


def main() -> None:
    env_path = load_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pool",
        type=Path,
        default=Path("data/candidate_pool.csv"),
        help="Candidate pool CSV",
    )
    parser.add_argument(
        "--edition-date",
        default=date.today().isoformat(),
        help="Edition date YYYY-MM-DD (default: today)",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="OpenAI model id (default: CURATOR_MODEL from .env or gpt-4.1-mini)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Write edition JSON here (default: data/editions/<date>.json)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Delete an existing ready/fallback edition for this date first",
    )
    parser.add_argument(
        "--min-items",
        type=int,
        default=5,
    )
    parser.add_argument(
        "--cap",
        type=int,
        default=8,
        help="Item cap for this local run (default 8, smaller than prod 12)",
    )
    args = parser.parse_args()

    if not os.environ.get("OPENAI_API_KEY"):
        print(
            "OPENAI_API_KEY missing. Put it in server/.env (see .env.example) "
            "or export it in the shell. Do not commit .env.",
            file=sys.stderr,
        )
        if env_path is None:
            print("No .env file found under server/.", file=sys.stderr)
        sys.exit(1)
    model = args.model or os.environ.get("CURATOR_MODEL", "gpt-4.1-mini")
    if not args.pool.exists():
        print(
            f"Missing pool CSV: {args.pool}\n"
            "Run: python -m scripts.build_pool_csv",
            file=sys.stderr,
        )
        sys.exit(1)

    repo = load_repo_from_csv(args.pool, edition_date=args.edition_date)
    print(f"Loaded {len(repo.items)} candidates for {args.edition_date}")

    if args.force and args.edition_date in repo.editions:
        del repo.editions[args.edition_date]

    config = CuratorConfig(
        min_items=args.min_items,
        item_cap=args.cap,
        temperature=0.3,
    )
    model_fn = make_openai_model_fn(model=model, temperature=config.temperature)

    result = morning_job(
        repo,
        model_fn=model_fn,
        config=config,
        edition_date=args.edition_date,
        prepare=False,  # CSV load already froze the snapshot
    )

    out = args.out or Path("data/editions") / f"{args.edition_date}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    edition = repo.editions.get(args.edition_date, {})
    errors = getattr(result.curator, "errors", None)
    payload = {
        "morning": {
            "skipped": result.skipped,
            "curation_mode": result.curation_mode,
            "edition_date": result.edition_date,
        },
        "edition": edition,
        "plan": result.plan,
        "curator_reason": getattr(result.curator, "reason", None),
        "curator_errors": errors,
    }
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    trace = repo.traces.get(args.edition_date)
    if trace:
        trace_path = out.with_suffix(".trace.json")
        trace_path.write_text(json.dumps(trace, indent=2), encoding="utf-8")
        print(f"Wrote trace {trace_path.resolve()}")

    print(f"curation_mode={result.curation_mode} skipped={result.skipped}")
    if result.plan:
        print(f"theme: {result.plan.get('theme')}")
        print(f"items ({len(result.plan.get('items') or [])}):")
        for row in result.plan.get("items") or []:
            print(f"  - {row.get('id')}: [{row.get('section')}] {row.get('why')}")
    if getattr(result.curator, "reason", None):
        print(f"curator_reason={result.curator.reason}")
    if errors:
        print("curator_errors:")
        for err in errors:
            print(f"  - {err}")
    print(f"Wrote {out.resolve()}")


if __name__ == "__main__":
    main()
