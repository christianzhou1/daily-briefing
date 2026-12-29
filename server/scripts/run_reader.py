"""Start the minimal morning reader.

From server/:
    python scripts/run_reader.py
    python scripts/run_reader.py --demo
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from briefing.web.server import serve  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily briefing morning reader")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--demo", action="store_true", help="Seed the RSS catalog and demo YouTube channels")
    parser.add_argument(
        "--state",
        default=str(ROOT / "data" / "mvp-state.json"),
        help="JSON store path",
    )
    args = parser.parse_args()
    try:
        from briefing.env import load_env

        load_env()
    except RuntimeError:
        pass
    os.environ.setdefault("READER_PUBLIC_URL", f"http://{args.host}:{args.port}")
    serve(host=args.host, port=args.port, state_path=args.state, demo=args.demo)


if __name__ == "__main__":
    main()
