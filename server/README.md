# server

Python package for ingest, curator loop, chat tools, and Lambda handlers.

## Setup (imports)

From this directory (`server/`), create a venv and install the package editable so `import briefing...` works everywhere (pytest, REPL, Lambda packaging later):

```powershell
cd projects/daily-briefing/server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Then use absolute package imports:

```python
from briefing.curator.validate import validate_and_maybe_persist
from briefing.curator import tools
```

Do **not** use `from validate import ...` (that only works if you hack `sys.path`). Do **not** rely on `PYTHONPATH` once the editable install is in place.

`pyproject.toml` also sets `tool.pytest.ini_options.pythonpath = ["."]` as a backup for tests.

Add `.venv/` to gitignore at the project or repo level if it is not already ignored.

## Suggested modules (create as you go)

```text
server/
  pyproject.toml
  briefing/
    __init__.py
    agent/
      runner.py       # shared for-loop — start here
      fake_model.py
      model.py        # later: OpenAI client
    curator/
      tools.py
      validate.py
      fallback.py
      morning.py
    handlers/
      curate.py       # Lambda entry
    repo/             # Dynamo later; in-memory first
  tests/
    test_runner.py
```

## Assignment 1 (do this first)

Implement a **local** curator loop with a **fake model**. No Dynamo, no CDK, no OpenAI.

Target behavior (from the note’s pseudocode):

- `run_curator(messages tools…)` loops up to `MAX_STEPS`
- Fake model returns a scripted sequence of tool calls
- Handlers: at least `search_candidates` (fixture ids), `read_candidate`, `submit_edition`
- Bad id on submit → `{ok: false, errors: [...]}`; loop can continue
- Good submit → `{ok: true}`; function returns success
- Test: one bad submit then a fixed submit → edition persisted in an in-memory dict

Implemented locally (Assignment 1 core):

- `briefing/curator/loop.py` — `run_curator`
- `briefing/curator/validate.py` — `validate_and_maybe_persist`
- `briefing/curator/morning.py` — `morning_job` / `prepare_pool` stub / `run_more`
- `briefing/curator/tools.py` — search/read/profile/recent + schemas
- `briefing/curator/fallback.py` — code fallback
- `briefing/agent/fake_model.py` — scripted model
- `briefing/repo/memory.py` — in-memory repo
- `tests/test_curator_loop.py`

```powershell
.\.venv\Scripts\Activate.ps1
pytest -v
```

## Local OpenAI curate (minimum path)

```powershell
.\.venv\Scripts\Activate.ps1
pip install -e ".[local]"

# Secrets: copy .env.example → .env and fill in (gitignored)
# OPENAI_API_KEY=...
# CURATOR_MODEL=gpt-4.1-mini

python scripts/build_pool_csv.py          # RSS → CSV (default)
python scripts/build_pool_csv.py --starter  # offline fixtures
python scripts/run_curate_local.py --force
```

`briefing.env.load_env()` reads `OPENAI_API_KEY` / `CURATOR_MODEL` from `server/.env` or `daily-briefing/.env` (gitignored).

- Pool CSV: `data/candidate_pool.csv`
- Edition JSON: `data/editions/<date>.json`

Default feeds (tech / economy / politics): OpenAI blog, YC blog, BBC tech/business/politics, Fed press. Edit `briefing/ingest/rss.py` to change them. The morning reader no longer uses that hardcoded list as the product source list.

## Morning reader (MVP)

The reader saves the RSS feeds and YouTube channels you choose, fetches articles, podcast episodes, newsletter items, and videos, and serves one finite edition.

```powershell
.\.venv\Scripts\Activate.ps1
pip install -e ".[local]"
python scripts/run_reader.py --demo
```

Open `http://127.0.0.1:8765`. `--demo` seeds the agreed RSS catalog, including Ontario Newsroom and City of Toronto, plus a short YouTube slice from the top of the relevancy-sorted subscription list: Frankie Fey, underscores, Swiftologist, D'Angelo, Mic The Snare, fantano, and Schaffrillas Productions. It also adds the official CTV News, CNN, and Fox News YouTube channels. Without `--demo`, add a catalog source or paste a feed, then build today's edition.

The reader has five pages, each with its own URL: Today (`/`), Coming Up with the calendar check (`/coming-up`), Saved (`/saved`), History (`/history`), and Sources (`/sources`). Notices appear above every page. The edition counts as opened the first time Today is viewed.

After a demo ingest, a demo-only pass paints older published days with a mix of shown, read, skipped, and a small saved backlog. The newest day stays mostly unseen so today's slate and catch-up still work. The pass uses the real stored items and does not run on a non-demo store. Load demo sources marks the store as demo; the portrayal appears after the next morning ingest.

State is stored in `data/mvp-state.json` (gitignored). Items are never deleted. Shown and unread items leave the next slate and stay in history. Skip does not return. Only saved items form a backlog.

Slate selection is deterministic. After the finite slate is picked, and when `OPENAI_API_KEY` is set, one model call groups those items. Items covering the same story or event form a focused group with a specific name, and loosely related items share a general category such as Pop Culture. The answer is used only if every slate item appears exactly once and no heading is a catch-all such as Other. A group needs at least two items. Each group opens with a short report in a journalistic voice. Items that fit no group follow as plain cards with no heading, under a report of their own. Every sentence carries an inline citation that links to the one or two items in that section it draws on. Report length scales with the text the sources provide. Numbers and quotations must appear in the items a sentence cites, and a second model call rejects sentences that add unsupported facts or invented eyewitness detail. A rejected report is rewritten up to twice; after that the section gets a shorter checked note, or none. With no key, or when the category call fails or returns an invalid answer, a deterministic matcher groups items by shared story or recent topic and leaves the rest as plain cards. The layout and notes are stored on the dated edition, so a reload keeps them. A stored fallback or outdated layout is regrouped on the same slate at the next `POST /api/morning` without `rebuild`, and older notes are rewritten as reports on the same groups. Catch-up stays per source. Paywalled items stay headline and link.

The History page keeps derived views over the stored items, including skipped ones, and a compact item list. By default the reader shows counts by state and a short recent slice; expand or filter to see skipped, saved, and older items. Topic volume counts keywords from each item title and excerpt, by day in America/Toronto. Per-source history shows volume, days with items, a simple consistency measure, a short up/flat/down trend when enough days exist, and that source's top topics. Shared coverage lists stories that two or more of your sources covered in the same week, grouped by overlapping title words. Exclusive coverage lists stories only one of your sources covered, after a two-day wait so a later report is not missed. Long shared and exclusive lists stay capped until expanded, and the topic day table shows the last two weeks until expanded. These views and the compact item list are also on `/api/history`. A short demo history says so plainly instead of drawing a fake trend.

YouTube channel URLs with `/channel/UC…` work without an API key, using the public upload feed. That feed can return 503. When `YOUTUBE_API_KEY` is set, a failed feed falls through to the Data API uploads playlist. Without a key, ingest uses the channel videos page. An `@handle` can be resolved from that channel's public page when `YOUTUBE_API_KEY` is unset. Listing your existing YouTube subscriptions needs `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`. Adding a channel in this app does not subscribe you on YouTube.

Calendar checks use Google Calendar when authorized, otherwise a local calendar. Writes happen only after you confirm. Outlook is not in this MVP.

Coming Up lists future dates a source actually stated. Push is an in-reader inbox, plus the browser Notification API when you allow it. A Coming Up reminder is sent only after you ask for it.

Next: CDK + CURATE Lambda.
