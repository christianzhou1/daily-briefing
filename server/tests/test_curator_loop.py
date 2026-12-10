from __future__ import annotations

from briefing.agent.fake_model import FakeModel, tc
from briefing.agent.types import ModelResponse
from briefing.config import CuratorConfig
from briefing.curator.loop import run_curator
from briefing.curator.morning import morning_job
from briefing.curator.validate import validate_and_maybe_persist
from tests.fixtures import seed_repo, valid_plan


def test_validate_truncates_extra_must_reads():
    repo = seed_repo()
    edition_date = "2026-03-10"
    repo.set_snapshot(edition_date, list(repo.items.keys()))
    ids = ["c_tech1", "c_econ1", "c_pol1", "c_tech2", "c_other1"]
    plan = valid_plan(ids, ["tech", "economy", "politics", "tech", "other"])
    plan["must_read_ids"] = ids  # 5 ids; should truncate to 3
    result = validate_and_maybe_persist(
        plan,
        inspected_ids=set(ids),
        exclude_ids=[],
        repo=repo,
        edition_date=edition_date,
        config=CuratorConfig(min_items=5, item_cap=12),
    )
    assert result["ok"] is True
    assert result["plan"]["must_read_ids"] == ids[:3]


def test_validate_truncates_long_why():
    repo = seed_repo()
    edition_date = "2026-03-10"
    repo.set_snapshot(edition_date, list(repo.items.keys()))
    ids = ["c_tech1", "c_econ1", "c_pol1", "c_tech2", "c_other1"]
    plan = valid_plan(ids, ["tech", "economy", "politics", "tech", "other"])
    long_why = (
        "The Fed unanimously raised rates by a quarter point despite White House "
        "pressure to cut. The reporting explains why policymakers expect more "
        "tightening in 2027 without treating those projections as commitments."
    )
    assert len(long_why) > 200
    # Keep token overlap with seeded title/body for grounding after truncate.
    plan["items"][0]["why"] = "Android " + long_why
    result = validate_and_maybe_persist(
        plan,
        inspected_ids=set(ids),
        exclude_ids=[],
        repo=repo,
        edition_date=edition_date,
        config=CuratorConfig(min_items=5, item_cap=12),
    )
    assert result["ok"] is True, result.get("errors")
    assert len(result["plan"]["items"][0]["why"]) <= 200


def test_validate_rejects_list_coverage_without_crash():
    repo = seed_repo()
    edition_date = "2026-03-10"
    repo.set_snapshot(edition_date, list(repo.items.keys()))
    plan = valid_plan(
        ["c_tech1", "c_econ1", "c_pol1", "c_tech2", "c_other1"],
        ["tech", "economy", "politics", "tech", "other"],
    )
    plan["coverage"] = {
        "tech": ["c_tech1", "c_tech2"],
        "economy": 1,
        "politics": 1,
        "other": 1,
    }
    result = validate_and_maybe_persist(
        plan,
        inspected_ids=set(repo.items),
        exclude_ids=[],
        repo=repo,
        edition_date=edition_date,
        config=CuratorConfig(min_items=5, item_cap=12),
    )
    assert result["ok"] is False
    assert any(
        e.get("code") == "schema" and "coverage.tech" in str(e.get("field"))
        for e in result["errors"]
    )


def test_validate_rejects_unknown_id_without_persist():
    repo = seed_repo()
    edition_date = "2026-03-10"
    repo.set_snapshot(edition_date, list(repo.items.keys()))
    plan = valid_plan(
        ["c_tech1", "c_econ1", "c_pol1", "c_tech2", "c_other1"],
        ["tech", "economy", "politics", "tech", "other"],
    )
    plan["items"][0]["id"] = "c_missing"
    result = validate_and_maybe_persist(
        plan,
        inspected_ids={"c_missing", "c_econ1", "c_pol1", "c_tech2", "c_other1"},
        exclude_ids=[],
        repo=repo,
        edition_date=edition_date,
        config=CuratorConfig(min_items=5, item_cap=12),
    )
    assert result["ok"] is False
    assert any(e["code"] == "unknown_id" for e in result["errors"])
    assert edition_date not in repo.editions


def test_run_curator_bad_submit_then_fixed():
    repo = seed_repo()
    edition_date = "2026-03-10"
    repo.set_snapshot(edition_date, list(repo.items.keys()))
    config = CuratorConfig(min_items=5, item_cap=12, require_inspected_ids=True)

    ids = ["c_tech1", "c_tech2", "c_econ1", "c_pol1", "c_other1"]
    sections = ["tech", "tech", "economy", "politics", "other"]
    good = valid_plan(ids, sections)
    bad = valid_plan(ids, sections)
    bad["items"][0]["id"] = "c_nope"

    script = [
        ModelResponse(tool_calls=[tc("get_profile", {})]),
        ModelResponse(
            tool_calls=[
                tc("search_candidates", {"group": "tech", "limit": 5}),
                tc("search_candidates", {"group": "economy", "limit": 5}),
                tc("search_candidates", {"group": "politics", "limit": 5}),
                tc("search_candidates", {"group": "other", "limit": 5}),
            ]
        ),
        ModelResponse(
            tool_calls=[tc("read_candidate", {"id": i}) for i in ids]
        ),
        ModelResponse(tool_calls=[tc("submit_edition", {"plan": bad})]),
        ModelResponse(tool_calls=[tc("submit_edition", {"plan": good})]),
    ]
    fake = FakeModel(script)

    result = run_curator(
        edition_date,
        exclude_ids=[],
        repo=repo,
        model_fn=fake,
        config=config,
    )
    assert result.ok is True
    assert repo.editions[edition_date]["status"] == "ready"
    assert [row["id"] for row in repo.editions[edition_date]["items"]] == ids


def test_morning_job_idempotent_skip():
    repo = seed_repo()
    edition_date = "2026-03-10"
    repo.set_snapshot(edition_date, list(repo.items.keys()))
    plan = valid_plan(
        ["c_tech1", "c_tech2", "c_econ1", "c_pol1", "c_other1"],
        ["tech", "tech", "economy", "politics", "other"],
    )
    repo.persist_edition(edition_date, plan, status="ready", curation_mode="agent")

    called = {"n": 0}

    def boom(messages, tools):
        called["n"] += 1
        raise AssertionError("model should not run when edition exists")

    result = morning_job(
        repo,
        model_fn=boom,
        config=CuratorConfig(timezone="UTC"),
        edition_date=edition_date,
    )
    assert result.skipped is True
    assert called["n"] == 0


def test_morning_fallback_when_submit_budget_exhausted():
    repo = seed_repo()
    config = CuratorConfig(
        timezone="UTC",
        min_items=5,
        item_cap=12,
        max_submit_fails=2,
        require_inspected_ids=False,
    )
    ids = ["c_tech1", "c_tech2", "c_econ1", "c_pol1", "c_other1"]
    sections = ["tech", "tech", "economy", "politics", "other"]
    bad = valid_plan(ids, sections)
    bad["items"][0]["id"] = "c_nope"

    script = [
        ModelResponse(tool_calls=[tc("search_candidates", {"limit": 10})]),
        ModelResponse(tool_calls=[tc("submit_edition", {"plan": bad})]),
        ModelResponse(tool_calls=[tc("submit_edition", {"plan": bad})]),
    ]
    fake = FakeModel(script)

    result = morning_job(
        repo,
        model_fn=fake,
        config=config,
        edition_date="2026-03-10",
    )
    assert result.skipped is False
    assert result.curation_mode == "fallback"
    assert repo.editions[result.edition_date]["status"] == "fallback"
    assert repo.editions[result.edition_date]["items"]
