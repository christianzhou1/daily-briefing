"""Build a local candidate pool CSV (starter fixtures or RSS ingest)."""

from __future__ import annotations

import argparse
from pathlib import Path

from briefing.repo.csv_pool import starter_candidates, write_candidates_csv


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("data/candidate_pool.csv"),
        help="CSV path (default: data/candidate_pool.csv)",
    )
    parser.add_argument(
        "--starter",
        action="store_true",
        help="Write offline starter fixtures instead of fetching RSS",
    )
    parser.add_argument(
        "--max-total",
        type=int,
        default=40,
        help="Max candidates when using RSS (default 40)",
    )
    args = parser.parse_args()

    if args.starter:
        rows = starter_candidates()
        write_candidates_csv(args.output, rows)
        print(f"Wrote {len(rows)} starter candidates → {args.output.resolve()}")
        return

    from briefing.ingest.rss import build_rows_from_feeds

    rows, errors = build_rows_from_feeds(max_total=args.max_total)
    if not rows:
        print("No RSS candidates extracted. Falling back to starter fixtures.")
        for err in errors:
            print(f"  ! {err}")
        rows = starter_candidates()
    else:
        for err in errors:
            print(f"  ! {err}")

    write_candidates_csv(args.output, rows)
    by_section: dict[str, int] = {}
    for row in rows:
        by_section[row["section"]] = by_section.get(row["section"], 0) + 1
    print(f"Wrote {len(rows)} candidates → {args.output.resolve()}")
    print("sections:", by_section)


if __name__ == "__main__":
    main()
