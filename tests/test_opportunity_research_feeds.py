"""Scope, freshness and probability class on the research briefing's feeds."""

from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from pmvl_api.main import app
from pmvl_markets.db_models import Market, ModelPrediction
from pmvl_shared.timeutil import utcnow


def _market(db, ticker, *, hours=6, status="open", provenance="live", **attrs):
    market = Market(
        platform="kalshi", platform_market_id=ticker, title=ticker, status=status,
        created_at=utcnow(), expected_resolution_time=utcnow() + timedelta(hours=hours),
        provenance=provenance, best_yes_bid=Decimal("0.49"), best_yes_ask=Decimal("0.51"),
        **attrs,
    )
    db.add(market)
    db.flush()
    return market


def _predict(db, market, independent, *, at=None, has_prior=None, provenance=None):
    prediction = ModelPrediction(
        market_id=market.id, created_at=at or utcnow(), provenance=provenance or market.provenance,
        fair_probability_mean=Decimal("0.51"), fair_probability_low=Decimal("0.42"),
        fair_probability_high=Decimal("0.59"), market_implied_probability=Decimal("0.50"),
        has_independent_prior=(independent is not None) if has_prior is None else has_prior,
        independent_probability=Decimal(independent) if independent is not None else None,
    )
    db.add(prediction)
    db.flush()
    return prediction


def _tickers(client, path):
    response = client.get(path)
    assert response.status_code == 200, response.text
    return [r["platform_market_id"] for r in response.json()["data"]]


def test_watchlist_applies_open_market_bucket_before_latest_row_limit(clean_db):
    db = clean_db
    _predict(db, _market(db, "short"), None)
    _predict(db, _market(db, "week", hours=28), None)
    _predict(db, _market(db, "month", hours=200), None)
    _predict(db, _market(db, "settled", status="settled"), None)
    _predict(db, _market(db, "expired", hours=-1), None)
    _predict(db, _market(db, "already-happened", event_occurrence_time=utcnow()), None)
    # One repeatedly scored market used to exhaust the pre-deduplication limit.
    noisy = _market(db, "noisy")
    for _ in range(9):
        _predict(db, noisy, None)
    db.commit()
    client = TestClient(app)
    assert _tickers(client, "/opportunities/watchlist?horizon=24h&limit=2") == ["noisy", "short"]
    assert _tickers(client, "/opportunities/watchlist?horizon=7d") == ["week"]
    assert _tickers(client, "/opportunities/watchlist?horizon=30d") == ["month"]


def test_current_prediction_is_selected_within_mode_before_independence_filter(clean_db):
    db, now = clean_db, utcnow()
    added = _market(db, "added")
    _predict(db, added, None, at=now)
    _predict(db, added, "0.8", at=now)
    _predict(db, added, None, at=now + timedelta(seconds=1), provenance="demo")
    withdrawn = _market(db, "withdrawn")
    _predict(db, withdrawn, "0.8", at=now)
    _predict(db, withdrawn, None, at=now)
    # A child row's provenance alone cannot expose the parent in live mode.
    synthetic = _market(db, "synthetic", provenance="demo")
    _predict(db, synthetic, None, at=now, provenance="live")
    _predict(db, synthetic, "0.8", at=now + timedelta(seconds=1), provenance="demo")
    db.commit()
    client = TestClient(app)
    assert _tickers(client, "/opportunities/watchlist") == ["withdrawn"]
    assert _tickers(client, "/opportunities/disagreements") == ["added"]
    assert _tickers(client, "/opportunities/watchlist?mode=demo") == []
    assert _tickers(client, "/opportunities/disagreements?mode=demo") == ["synthetic"]
    assert _tickers(client, "/opportunities/watchlist?mode=all") == ["added", "withdrawn"]


def test_disagreement_uses_independent_point_and_interval_and_skips_legacy_rows(clean_db):
    db = clean_db
    top = _predict(db, _market(db, "top"), "0.20")
    top.independent_probability_low = Decimal("0.10")
    top.independent_probability_high = Decimal("0.30")
    _predict(db, _market(db, "no-interval"), "0.72")
    _predict(db, _market(db, "historic"), None, has_prior=True)
    _predict(db, _market(db, "outside", hours=40), "0.95")
    crossed = _market(db, "crossed")
    crossed.best_yes_bid = Decimal("0.52")
    _predict(db, crossed, "0.95")
    db.commit()
    response = TestClient(app).get("/opportunities/disagreements?min_divergence=0.20")
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert [r["platform_market_id"] for r in rows] == ["top", "no-interval"]
    first, second = rows
    assert Decimal(first["model_probability"]) == Decimal("0.20")
    assert Decimal(first["model_low"]) == Decimal("0.10")
    assert Decimal(first["model_high"]) == Decimal("0.30")
    assert Decimal(first["divergence"]) == Decimal("-0.30")
    assert first["direction"] == "model_lower"
    assert Decimal(first["spread"]) == Decimal("0.02")
    assert second["model_low"] is None and second["model_high"] is None


def test_frozen_horizons_use_the_displayed_snapshot_time(clean_db, monkeypatch):
    from datetime import datetime, timezone

    anchor = datetime(2026, 8, 26, 2, 12, tzinfo=timezone.utc)
    short = _market(clean_db, "archived-short", quote_observed_at=anchor)
    short.expected_resolution_time = anchor + timedelta(hours=24)
    week = _market(clean_db, "archived-week", quote_observed_at=anchor - timedelta(hours=2))
    week.expected_resolution_time = anchor + timedelta(hours=25)
    short.event_occurrence_time = anchor + timedelta(hours=12)
    _predict(clean_db, short, None, at=anchor)
    _predict(clean_db, week, "0.85", at=anchor)
    clean_db.commit()
    client = TestClient(app)
    monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "1")

    result = client.get("/markets?horizon=24h").json()
    assert result["total"] == 1
    assert [(r["platform_market_id"], r["horizon"]) for r in result["data"]] == [("archived-short", "24h")]
    assert client.get(f"/markets/{week.id}").json()["data"]["market"]["horizon"] == "7d"
    assert client.get(f"/cost/{short.id}").json()["data"]["market"]["horizon"] == "24h"
    assert client.get("/opportunities/funnel?horizon=24h").json()["data"][1]["count"] == 1
    assert _tickers(client, "/opportunities/watchlist?horizon=24h") == ["archived-short"]
    assert _tickers(client, "/opportunities/disagreements?horizon=7d") == ["archived-week"]

    monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "0")
    monkeypatch.setattr("pmvl_api.snapshot_timing.utcnow", lambda: anchor + timedelta(days=90))
    assert client.get("/markets?horizon=24h").json()["total"] == 0
    assert _tickers(client, "/opportunities/watchlist?horizon=24h") == []


def test_snapshot_without_an_observation_has_no_resolvable_horizon(clean_db, monkeypatch):
    market = _market(clean_db, "undated")
    _predict(clean_db, market, "0.85")
    clean_db.commit()
    monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "1")
    client = TestClient(app)
    assert client.get("/markets").json()["data"][0]["horizon"] is None
    assert client.get("/markets?horizon=24h").json()["total"] == 0
    assert _tickers(client, "/opportunities/disagreements?horizon=24h") == []


def test_live_horizon_and_displayed_quote_time_cannot_be_advanced_by_replayed_or_demo_rows(
    clean_db, monkeypatch
):
    from pmvl_shared.timeutil import iso

    anchor = utcnow() - timedelta(days=200)
    live = _market(clean_db, "captured", quote_observed_at=anchor)
    live.expected_resolution_time = anchor + timedelta(hours=12)
    demo_date = anchor + timedelta(days=20)
    demo = _market(clean_db, "simulated", provenance="demo", quote_observed_at=demo_date)
    demo.expected_resolution_time = demo_date + timedelta(hours=12)
    fixture = _market(clean_db, "replayed", provenance="fixture",
                      quote_observed_at=anchor + timedelta(days=10))
    _predict(clean_db, live, None, at=anchor)
    _predict(clean_db, demo, None, at=demo_date)
    clean_db.commit()
    client = TestClient(app)
    monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "1")
    for mode, date, ticker in (("live", anchor, "captured"), ("demo", demo_date, "simulated")):
        system = client.get(f"/system?mode={mode}").json()["data"]
        assert system["freshest_quote_observed_at"] == iso(date)
        timing = system["snapshot_timing"]
        assert timing["oldest_quote_observed_at"] == timing["median_quote_observed_at"] == iso(date)
        assert _tickers(client, f"/opportunities/watchlist?mode={mode}") == [ticker]
        assert _tickers(client, f"/markets?horizon=24h&mode={mode}") == [ticker]
    assert client.get("/system?mode=all").json()["data"]["freshest_quote_observed_at"] == iso(demo_date)
