"""Read the completed ranking, including a publication with no recommendation rows."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from pmvl_api.main import app
from pmvl_markets.db_models import JobRun, Market, Recommendation
from pmvl_shared.timeutil import iso, utcnow


def _row(db, batch, at, *, provenance="live", state="still_actionable", horizon="24h"):
    market = Market(
        platform="kalshi", platform_market_id=f"{batch}-{state}-{horizon}", provenance=provenance,
        title=batch, status="open", created_at=at, expected_resolution_time=at + timedelta(hours=12),
    )
    db.add(market)
    db.flush()
    db.add(Recommendation(
        market_id=market.id, batch_id=batch, rank=1, horizon=horizon, side="yes",
        state=state, provenance=provenance, created_at=at, entry_price=Decimal(".3"),
        total_cost_per_contract=Decimal(".4"), fair_probability=Decimal(".7"),
        fair_probability_low=Decimal(".6"), fair_probability_high=Decimal(".8"),
        net_ev_per_contract=Decimal(".3"), conservative_net_ev=Decimal(".2"),
    ))


def _run(db, at, batch, count, *, status="success", finished=True):
    db.add(JobRun(
        job_name="rank", status=status, started_at=at - timedelta(seconds=1),
        finished_at=at if finished else None, records_written=count,
        details={"batch_id": batch, "recommendations_written": count},
    ))


def _responses(mode="live", **params):
    client = TestClient(app)
    out = []
    for route in ("/opportunities", "/opportunities/summary", "/opportunities/funnel"):
        response = client.get(route, params={"mode": mode, **params})
        assert response.status_code == 200, response.text
        out.append(response.json())
    return out


def test_successful_empty_rank_replaces_actionable_rows_across_the_briefing(clean_db):
    db, now = clean_db, utcnow()
    _row(db, "previous", now - timedelta(hours=2))
    _run(db, now - timedelta(hours=2), "previous", 1)
    _row(db, "synthetic", now - timedelta(minutes=2), provenance="demo")
    _run(db, now, "empty", 0)
    db.commit()

    for mode in ("live", "all"):
        listing, summary, funnel = _responses(mode)
        assert all(r["batch_id"] == "empty" for r in (listing, summary, funnel))
        assert all(r["generated_at"] == iso(now) for r in (listing, summary, funnel))
        assert listing["data"] == [] and "published no recommendations" in listing["empty_reason"]
        assert summary["data"] == {"24h": 0, "7d": 0, "30d": 0}
        assert funnel["recommended"] == funnel["data"][-1]["count"] == 0
    demo_list, demo_summary, demo_funnel = _responses("demo")
    assert [r["batch_id"] for r in demo_list["data"]] == ["synthetic"]
    assert demo_summary["data"]["24h"] == demo_funnel["recommended"] == 1


def test_unfinished_and_failed_attempts_cannot_supersede_the_last_completed_batch(clean_db):
    db, now = clean_db, utcnow()
    before = now - timedelta(hours=2)
    for state in ("still_actionable", "edge_reduced", "settled"):
        _row(db, "published", before, state=state)
    _run(db, before, "published", 3)
    for i, status in enumerate(("partial_success", "failed", "interrupted", "running", "success")):
        at = now - timedelta(minutes=5 - i)
        _run(db, at, f"attempt-{i}", 1, status=status, finished=status not in ("running", "success"))
        _row(db, f"attempt-{i}", at)
    db.commit()
    listing, summary, funnel = _responses()
    assert [r["state"] for r in listing["data"]] == ["still_actionable", "edge_reduced"]
    assert summary["data"]["24h"] == funnel["recommended"] == 2
    historical, totals, _ = _responses(include_inactive="true")
    assert len(historical["data"]) == totals["data"]["24h"] == 3
    assert listing["generated_at"] == iso(before)


def test_legacy_rows_are_readable_but_first_running_batch_is_not_published(clean_db):
    db, now = clean_db, utcnow()
    _run(db, now, "running", 1, status="running", finished=False)
    _row(db, "running", now)
    db.commit()
    assert all(r["batch_id"] is None for r in _responses())
    _row(db, "legacy", now - timedelta(hours=1))
    db.commit()
    assert all(r["batch_id"] == "legacy" for r in _responses())
