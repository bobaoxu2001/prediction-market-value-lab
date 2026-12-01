"""Performance endpoints must select and paginate within the requested dataset."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from fastapi.testclient import TestClient

from pmvl_api.main import app
from pmvl_markets.db_models import BacktestRun, RecommendationSnapshot


def test_latest_backtest_per_strategy_within_data_mode(clean_db):
    now = datetime(2026, 8, 1, tzinfo=timezone.utc)
    for run_id, strategy, provenance, age in [
        ("old-live", "top", "live", 2),
        ("first-tie", "top", "live", 1),
        ("second-tie", "top", "live", 1),
        ("latest-demo", "top", "demo", 0),
        ("other-run", "other", "live", 0),
    ]:
        clean_db.add(BacktestRun(
            run_id=run_id, strategy=strategy, provenance=provenance,
            created_at=now - timedelta(days=age),
        ))
    clean_db.commit()

    client = TestClient(app)
    for params, expected in [
        ({}, ["other-run", "second-tie"]),
        ({"mode": "demo"}, ["latest-demo"]),
        ({"strategy": "top"}, ["second-tie"]),
        ({"mode": "all"}, ["other-run", "latest-demo"]),
    ]:
        body = client.get("/backtest", params=params).json()
        assert [row["run_id"] for row in body["data"]] == expected


def test_track_record_total_counts_filtered_rows_before_pagination(clean_db):
    now = datetime(2026, 8, 1, tzinfo=timezone.utc)
    for market_id, (horizon, result, provenance) in enumerate([
        ("24h", "yes", "live"),
        ("24h", "no", "live"),
        ("24h", None, "live"),
        ("7d", "yes", "live"),
        ("24h", "yes", "demo"),
    ], start=1):
        clean_db.add(RecommendationSnapshot(
            batch_id="test", snapshot_date=now.date(), recommendation_created_at=now,
            market_id=market_id, platform="kalshi", platform_market_id=f"M-{market_id}",
            horizon=horizon, rank=1, side="yes",
            entry_price_at_recommendation=Decimal("0.4"),
            total_cost_at_recommendation=Decimal("0.42"),
            fair_probability=Decimal("0.6"), fair_probability_low=Decimal("0.5"),
            fair_probability_high=Decimal("0.7"), expected_value=Decimal("0.18"),
            conservative_net_ev=Decimal("0.08"), final_result=result, provenance=provenance,
        ))
    clean_db.commit()

    client = TestClient(app)
    params = {"horizon": "24h", "settled_only": True, "limit": 1}
    for offset, expected_ids in [(0, [1]), (1, [2]), (2, [])]:
        body = client.get("/track-record", params={**params, "offset": offset}).json()
        assert body["total"] == 2
        assert [row["market_id"] for row in body["data"]] == expected_ids
        assert body["count"] == len(expected_ids)
