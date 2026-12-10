from __future__ import annotations

from pathlib import Path


def load_env(*, override: bool = False) -> Path | None:
    """Load `.env` into os.environ if present.

    Search order (first file wins):
    1. `server/.env` (next to pyproject.toml)
    2. `daily-briefing/.env` (project root)
    3. `./.env` from the process cwd

    Existing process env wins unless override=True.
    """
    try:
        from dotenv import load_dotenv
    except ImportError as exc:
        raise RuntimeError(
            'Install local deps: pip install -e ".[local]"'
        ) from exc

    here = Path(__file__).resolve()
    server_root = here.parents[1]  # .../server/briefing/env.py -> server/
    project_root = server_root.parent
    candidates = [
        server_root / ".env",
        project_root / ".env",
        Path.cwd() / ".env",
    ]
    env_path = next((p for p in candidates if p.is_file()), None)
    if env_path is None:
        return None
    load_dotenv(env_path, override=override)
    return env_path
