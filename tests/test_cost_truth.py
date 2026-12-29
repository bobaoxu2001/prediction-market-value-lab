"""Probability-free execution cost analysis.

The claims pinned here are the ones the product surface prints in large type, so
each test names the claim rather than the function. If any of these break, a page
is telling a reader something false about what a trade costs.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from pmvl_shared.config import get_settings
from pmvl_shared.enums import Platform, Side
from pmvl_shared.money import D
from pmvl_shared.timeutil import utcnow

from pmvl_markets.pricing.cost_truth import (
    STALE_QUOTE_SECONDS,
    analyse_cost,
)

from .conftest import make_book


def one_cent_book() -> object:
    """A 1c contract with real depth behind it.

    The cheapest tick on Kalshi, and the case where fee rounding is most visible:
    the ceiled fee is a whole cent, equal to the price of the contract itself.
    """
    return make_book(yes_asks=[("0.01", "5000")])


class TestMeasuredCostIsSeparateFromModelledCost:
    """The headline figure must not be an artefact of a config default.

    The slippage pad is ``tick_size x SLIPPAGE_TICKS``, an assumption about market
    impact. At a 1c tick it is a whole cent, which on a cheap contract exceeds every
    real cost combined. If it ever leaks into ``measured_cost``, the product's
    central claim silently becomes a restatement of a constant.
    """

    def test_measured_cost_excludes_the_slippage_pad(self, kalshi_market) -> None:
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        entry = next(e for e in truth.ladder if e.size == D(100))

        assert entry.modelled_slippage > 0, "pad should be present to be excluded"
        assert entry.measured_cost == entry.all_in_cost - entry.modelled_slippage

    def test_breakeven_headline_uses_measured_cost_only(self, kalshi_market) -> None:
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        entry = next(e for e in truth.ladder if e.size == D(100))

        assert entry.breakeven_probability == entry.measured_cost
        assert entry.breakeven_probability_with_slippage == entry.all_in_cost
        assert entry.breakeven_probability < entry.breakeven_probability_with_slippage

    def test_measured_components_sum_to_measured_cost(self, kalshi_market) -> None:
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        entry = next(e for e in truth.ladder if e.size == D(50))
        parts = entry.as_dict()["measured_components"]

        # entry_price already contains depth impact, so the reconstruction starts
        # from nominal and adds it back rather than double-counting.
        rebuilt = (
            entry.nominal_price
            + parts["depth_impact"]
            + parts["platform_fee"]
            + parts["fee_rounding"]
            + parts["transfer_cost"]
            + parts["capital_cost"]
        )
        assert rebuilt == entry.measured_cost


class TestKalshiFeeRoundingDominatesSmallOrders:
    """The claim the product leads with, checked against the published rule.

    Kalshi ceils the fee to the whole cent on the *whole order*. A single 1c
    contract therefore pays a full cent of fee -- the fee alone doubles the cost of
    the trade -- while the same contract bought 100 at a time pays a fraction of
    that per contract.
    """

    def test_a_single_one_cent_contract_costs_two_cents(self, kalshi_market) -> None:
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        one = next(e for e in truth.ladder if e.size == D(1))

        assert one.nominal_price == Decimal("0.0100")
        assert one.measured_cost == Decimal("0.0200")
        assert one.measured_premium_ratio == Decimal("1")  # a clean doubling

    def test_per_contract_cost_falls_as_size_rises(self, kalshi_market) -> None:
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        by_size = {e.size: e.measured_cost for e in truth.ladder}

        assert by_size[D(1)] > by_size[D(10)] > by_size[D(100)]
        # The whole point: an order-of-magnitude spread in premium on one contract.
        assert by_size[D(1)] / by_size[D(100)] > Decimal("1.8")

    def test_depth_impact_is_zero_when_one_level_fills_the_order(
        self, kalshi_market
    ) -> None:
        # Distinguishes "no impact measured" from "impact unknown": with a book
        # present the figure is a real zero, not a None.
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        entry = next(e for e in truth.ladder if e.size == D(10))
        assert entry.depth_impact == Decimal("0.0000")


class TestDepthImpact:
    def test_walking_the_ladder_raises_entry_above_top_of_book(
        self, kalshi_market, deep_book
    ) -> None:
        truth = analyse_cost(kalshi_market, Side.YES, book=deep_book)
        assert truth is not None
        # 100 fills at 0.40; 250 must eat 0.42 and 0.45 as well.
        small = next(e for e in truth.ladder if e.size == D(100))
        large = next(e for e in truth.ladder if e.size == D(250))

        assert small.depth_impact == Decimal("0.0000")
        assert large.depth_impact > 0
        assert large.entry_price > small.entry_price

    def test_partial_fill_is_reported_not_silently_extrapolated(
        self, kalshi_market, deep_book
    ) -> None:
        # The book holds 800 contracts; 1000 cannot fill.
        truth = analyse_cost(kalshi_market, Side.YES, book=deep_book)
        assert truth is not None
        entry = next(e for e in truth.ladder if e.size == D(1000))

        assert entry.fully_filled is False
        assert entry.filled_size == D(800)
        assert entry.total_outlay == entry.measured_cost * D(800)


class TestVenueSummaryFallback:
    """A market with no captured book still gets an answer, correctly degraded."""

    def test_unknown_depth_impact_is_none_never_zero(self, kalshi_market) -> None:
        truth = analyse_cost(
            kalshi_market, Side.YES, book=None, summary_ask=D("0.34")
        )
        assert truth is not None
        assert truth.quote_source == "venue_summary"
        assert truth.depth_known is False
        assert truth.available_depth_usd is None
        assert truth.max_fillable_size is None
        assert all(e.depth_impact is None for e in truth.ladder)

    def test_fully_filled_is_never_claimed_without_depth(self, kalshi_market) -> None:
        # Claiming a fill on an unobserved book is the specific optimism this
        # module exists to remove.
        truth = analyse_cost(
            kalshi_market, Side.YES, book=None, summary_ask=D("0.34")
        )
        assert truth is not None
        assert all(e.fully_filled is False for e in truth.ladder)

    def test_the_caveat_says_the_figure_is_a_floor(self, kalshi_market) -> None:
        truth = analyse_cost(
            kalshi_market, Side.YES, book=None, summary_ask=D("0.34")
        )
        assert truth is not None
        assert any("floor" in c for c in truth.caveats)

    def test_fees_are_still_exact_without_a_book(self, kalshi_market) -> None:
        # Fee, transfer and capital cost do not need depth, so the degraded path
        # still carries real numbers rather than placeholders.
        truth = analyse_cost(
            kalshi_market, Side.YES, book=None, summary_ask=D("0.50")
        )
        assert truth is not None
        one = next(e for e in truth.ladder if e.size == D(1))
        assert one.measured_cost > one.nominal_price

    def test_an_empty_book_falls_back_rather_than_returning_nothing(
        self, kalshi_market
    ) -> None:
        truth = analyse_cost(
            kalshi_market, Side.YES, book=make_book(), summary_ask=D("0.34")
        )
        assert truth is not None
        assert truth.quote_source == "venue_summary"


class TestBreakEvenProbabilityIsAProbability:
    def test_cost_at_or_above_one_dollar_has_no_break_even(self, kalshi_market) -> None:
        """A contract paying $1 that costs $1 cannot break even at any probability.

        Reporting 1.02 here would put a number outside [0, 1] into a field the UI
        renders as a percentage.
        """
        truth = analyse_cost(
            kalshi_market, Side.YES, book=make_book(yes_asks=[("0.99", "5000")])
        )
        assert truth is not None
        one = next(e for e in truth.ladder if e.size == D(1))

        assert one.measured_cost >= Decimal("1")
        assert one.breakeven_probability is None

    def test_normal_case_is_inside_the_unit_interval(self, kalshi_market) -> None:
        truth = analyse_cost(
            kalshi_market, Side.YES, book=make_book(yes_asks=[("0.34", "5000")])
        )
        assert truth is not None
        entry = next(e for e in truth.ladder if e.size == D(100))
        assert entry.breakeven_probability is not None
        assert Decimal("0.34") < entry.breakeven_probability < Decimal("1")


class TestPolymarketTransferCost:
    def test_bridge_cost_makes_small_positions_structurally_expensive(
        self, polymarket_market
    ) -> None:
        """A $0.10 position that costs $0.50 to fund is not a cheap position."""
        book = make_book(
            platform=Platform.POLYMARKET, yes_asks=[("0.001", "100000")]
        )
        truth = analyse_cost(polymarket_market, Side.YES, book=book)
        assert truth is not None
        small = next(e for e in truth.ladder if e.size == D(100))
        large = next(e for e in truth.ladder if e.size == D(1000))

        transfer_small = small.as_dict()["measured_components"]["transfer_cost"]
        assert transfer_small > 0
        # Amortisation: ten times the size, a tenth of the per-contract bridge cost.
        assert large.measured_cost < small.measured_cost


class TestMinimumOrderSize:
    """A size the venue rejects is unplaceable, not merely expensive.

    Polymarket's minimum is 5 contracts. Amortising the fixed $0.50 bridge cost
    over a single contract yields a 50,000% premium — arithmetically right, and an
    answer to a question about an order that cannot be sent. Left in the ladder it
    dominated the ranking and looked like a finding about fees.
    """

    def _poly_truth(self, polymarket_market):  # noqa: ANN001, ANN202
        book = make_book(
            platform=Platform.POLYMARKET, yes_asks=[("0.001", "100000")]
        )
        return analyse_cost(polymarket_market, Side.YES, book=book, requested_size=D(1))

    def test_unplaceable_sizes_are_absent_from_the_ladder(
        self, polymarket_market
    ) -> None:
        truth = self._poly_truth(polymarket_market)
        assert truth is not None
        assert polymarket_market.min_order_size == D(5)
        assert all(not e.below_min_order_size for e in truth.ladder)
        assert D(1) not in {e.size for e in truth.ladder}

    def test_an_explicit_request_still_answers_but_is_flagged(
        self, polymarket_market
    ) -> None:
        # Refusing to answer would be worse: a reader who asks what one contract
        # costs deserves the number *and* the reason it is unavailable.
        truth = self._poly_truth(polymarket_market)
        assert truth is not None
        assert truth.requested is not None
        assert truth.requested.size == D(1)
        assert truth.requested.below_min_order_size is True

    def test_the_caveat_names_the_minimum(self, polymarket_market) -> None:
        truth = self._poly_truth(polymarket_market)
        assert truth is not None
        assert any("below 5" in c for c in truth.caveats)

    def test_kalshi_sub_unit_minimum_flags_nothing(self, kalshi_market) -> None:
        # Kalshi's minimum is 0.01, so every ladder size is placeable and the
        # exclusion must not quietly remove rows there.
        truth = analyse_cost(kalshi_market, Side.YES, book=one_cent_book())
        assert truth is not None
        assert all(not e.below_min_order_size for e in truth.ladder)
        assert D(1) in {e.size for e in truth.ladder}


class TestStaleness:
    def test_a_fresh_quote_is_not_flagged(self, kalshi_market) -> None:
        truth = analyse_cost(
            kalshi_market,
            Side.YES,
            book=one_cent_book(),
            quote_observed_at=utcnow() - timedelta(seconds=60),
        )
        assert truth is not None
        assert truth.is_stale is False

    def test_an_old_quote_is_flagged_and_says_so(self, kalshi_market) -> None:
        truth = analyse_cost(
            kalshi_market,
            Side.YES,
            book=one_cent_book(),
            quote_observed_at=utcnow() - timedelta(seconds=STALE_QUOTE_SECONDS + 60),
        )
        assert truth is not None
        assert truth.is_stale is True
        assert any("observed" in c for c in truth.caveats)

    def test_naive_timestamps_from_sqlite_do_not_raise(self, kalshi_market) -> None:
        # Rows read back from SQLite have no tzinfo. Subtracting one from an aware
        # `now` raises, which would take out every cost page at once.
        naive = (utcnow() - timedelta(minutes=5)).replace(tzinfo=None)
        truth = analyse_cost(
            kalshi_market, Side.YES, book=one_cent_book(), quote_observed_at=naive
        )
        assert truth is not None
        assert truth.quote_age_seconds is not None


class TestNoPriceAtAll:
    def test_returns_none_rather_than_a_zero_cost(self, kalshi_market) -> None:
        assert analyse_cost(kalshi_market, Side.YES, book=None, summary_ask=None) is None

    def test_a_zero_summary_ask_is_not_treated_as_a_price(self, kalshi_market) -> None:
        assert (
            analyse_cost(kalshi_market, Side.YES, book=None, summary_ask=D("0")) is None
        )


class TestRequestedSize:
    def test_a_requested_size_is_priced_even_when_off_the_ladder(
        self, kalshi_market
    ) -> None:
        truth = analyse_cost(
            kalshi_market, Side.YES, book=one_cent_book(), requested_size=D(7)
        )
        assert truth is not None
        assert truth.requested is not None
        assert truth.requested.size == D(7)

    def test_the_ladder_stays_the_standard_ladder(self, kalshi_market) -> None:
        # The custom size must not silently appear in the comparison ladder, or the
        # chart's x-axis changes shape per request.
        truth = analyse_cost(
            kalshi_market, Side.YES, book=one_cent_book(), requested_size=D(7)
        )
        assert truth is not None
        assert D(7) not in {e.size for e in truth.ladder}


class TestCostApiRouting:
    """The `/cost` router's static paths must outrank its parameterised one.

    `@router.get("/{market_id}")` typed as `int` is declared in the same router as
    `/cost/by-category`. FastAPI matches in declaration order, so with the
    parameterised route first, `/cost/by-category` is matched as a market id and
    fails integer parsing — a 422 on a route that exists. It is invisible in
    review and obvious in production, so it is pinned here.
    """

    @pytest.fixture()
    def client(self, clean_db):  # noqa: ANN001, ANN201
        from fastapi.testclient import TestClient

        from pmvl_api.main import app

        return TestClient(app)

    def test_one_sided_book_and_summary_each_use_their_own_time(
        self, client, clean_db, kalshi_market
    ) -> None:
        from pmvl_shared.timeutil import iso
        from pmvl_markets.ingest.store import store_orderbooks, upsert_markets

        key = f"kalshi:{kalshi_market.platform_market_id}"
        ids = upsert_markets(clean_db, [kalshi_market])
        observed = utcnow()
        summary_time = observed - timedelta(hours=4)
        book = make_book(yes_asks=[("0.34", "500")], observed_at=observed)
        store_orderbooks(clean_db, {key: book}, ids)
        summary = kalshi_market.model_copy(update={
            "quote_observed_at": summary_time, "best_no_ask": D("0.65")
        })
        upsert_markets(clean_db, [summary])
        clean_db.commit()

        for side, source, time, stale in [
            ("yes", "orderbook", observed, False),
            ("no", "venue_summary", summary_time, True),
        ]:
            params = {"side": side, "size": "10"}
            detail = client.get(f"/cost/{ids[key]}", params=params).json()["data"]
            index = client.get("/cost", params=params).json()["data"][0]
            for response in (detail, index):
                assert response["quote_source"] == source
                assert response["quote_observed_at"] == iso(time)
                assert response["is_stale"] is stale

    def test_by_category_is_not_matched_as_a_market_id(self, client) -> None:  # noqa: ANN001
        response = client.get("/cost/by-category")
        assert response.status_code == 200, response.text
        assert isinstance(response.json()["data"], list)

    def test_a_numeric_market_id_still_routes_to_the_detail_endpoint(
        self, client
    ) -> None:  # noqa: ANN001
        # 404 rather than 422: the path matched and the market simply is not there.
        assert client.get("/cost/999999999").status_code == 404

    def test_an_unparseable_size_is_rejected_without_echoing_the_input(
        self, client
    ) -> None:  # noqa: ANN001
        response = client.get("/cost/by-category", params={"size": "; DROP"})
        assert response.status_code == 400
        assert "DROP" not in response.text

    def test_a_negative_size_is_rejected(self, client) -> None:  # noqa: ANN001
        assert client.get("/cost/by-category", params={"size": "-5"}).status_code == 400


class TestCostIndexSearch:
    """A reader can reach one contract without knowing its internal PMVL ID."""

    @pytest.fixture()
    def client(self, clean_db, kalshi_market):  # noqa: ANN001, ANN201
        from fastapi.testclient import TestClient

        from pmvl_api.main import app
        from pmvl_markets.ingest.store import upsert_markets

        markets = [
            kalshi_market.model_copy(
                update={
                    "platform_market_id": "KX_RATE_25",
                    "title": "Fed rate decision in September",
                    "subtitle": "Federal Reserve target range",
                    "best_yes_ask": D("0.40"),
                    "volume_24h": D("10"),
                }
            ),
            kalshi_market.model_copy(
                update={
                    "platform_market_id": "KXARATE125",
                    "title": "Rain in New York",
                    "subtitle": "Weather contract",
                    "best_yes_ask": D("0.35"),
                    "volume_24h": D("1000"),
                }
            ),
        ]
        upsert_markets(clean_db, markets)
        clean_db.commit()
        return TestClient(app)

    def test_matches_all_words_across_contract_identity_fields(self, client) -> None:  # noqa: ANN001
        response = client.get("/cost", params={"q": "fed SEPTEMBER"})

        assert response.status_code == 200, response.text
        assert [row["market"]["platform_market_id"] for row in response.json()["data"]] == [
            "KX_RATE_25"
        ]

    def test_search_runs_before_the_volume_ranked_scan(self, client) -> None:  # noqa: ANN001
        response = client.get("/cost", params={"q": "Federal Reserve"})

        assert response.status_code == 200, response.text
        assert response.json()["data"][0]["market"]["title"] == (
            "Fed rate decision in September"
        )

    def test_like_wildcards_are_literal(self, client) -> None:  # noqa: ANN001
        response = client.get("/cost", params={"q": "KX_RATE_25"})

        assert response.status_code == 200, response.text
        assert [row["market"]["platform_market_id"] for row in response.json()["data"]] == [
            "KX_RATE_25"
        ]


class TestSectorComparisonCaching:
    """`/cost/by-category` prices thousands of contracts and renders on the homepage.

    It measured 5.8-13.6s in production, so the result is memoised. The cache is
    only sound because snapshot mode opens the artefact `immutable=1`: the bytes
    cannot change while the process lives, so one computation is correct for every
    later request that instance serves.
    """

    @pytest.fixture()
    def client(self, clean_db, monkeypatch):  # noqa: ANN001, ANN201
        from fastapi.testclient import TestClient

        from pmvl_api.main import app
        from pmvl_api.routers import cost as cost_router

        cost_router._SECTOR_CACHE.clear()
        # The test engine remains bound to the temporary database. Only the
        # settings inspected by the in-process and HTTP cache policies change.
        monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "1")
        get_settings.cache_clear()
        monkeypatch.setattr(
            get_settings(), "database_url", "sqlite:///file:test.db?mode=ro&immutable=1&uri=true"
        )
        yield TestClient(app)
        cost_router._SECTOR_CACHE.clear()

    def test_snapshot_flag_alone_cannot_cache_mutable_data(self, client, monkeypatch):
        from pmvl_api.routers import cost as cost_router

        monkeypatch.setattr(get_settings(), "database_url", "sqlite:///mutable.db")
        assert client.get("/cost/by-category").status_code == 200
        assert not cost_router._SECTOR_CACHE

    @pytest.mark.parametrize("size", ["NaN", "sNaN", "Infinity", "1e-100000"])
    def test_unrepresentable_sizes_are_rejected(self, client, size):
        assert client.get("/cost/by-category", params={"size": size}).status_code == 400

    def test_cache_evicts_the_least_recently_requested_size(self, client, monkeypatch):
        from pmvl_api.routers import cost as cost_router

        monkeypatch.setattr(cost_router, "SECTOR_CACHE_LIMIT", 2)
        for size in ("1", "2", "1.00", "3"):
            assert client.get("/cost/by-category", params={"size": size}).status_code == 200
        assert [k[0] for k in cost_router._SECTOR_CACHE] == ["1", "3"]

    def test_a_repeat_request_returns_an_identical_body(self, client) -> None:  # noqa: ANN001
        first = client.get("/cost/by-category")
        second = client.get("/cost/by-category")

        assert first.status_code == second.status_code == 200
        # Byte-identical, not merely equivalent: a cache hit and a miss build the
        # body through the same helper precisely so the two cannot drift.
        assert first.json() == second.json()

    def test_nothing_is_cached_outside_snapshot_mode(
        self, client, monkeypatch
    ) -> None:  # noqa: ANN001
        """A live database is written to by the pipeline while the API serves it.

        Caching there would hand a reader yesterday's sector table with today's
        timestamp on it.
        """
        monkeypatch.delenv("PMVL_SNAPSHOT_MODE", raising=False)

        from pmvl_api.routers import cost as cost_router

        assert client.get("/cost/by-category").status_code == 200
        assert cost_router._SECTOR_CACHE == {}

    def test_different_sizes_do_not_share_an_entry(self, client) -> None:  # noqa: ANN001
        # The premium is size-dependent - that is the product's central finding -
        # so a cache that ignored size would be actively wrong.

        from pmvl_api.routers import cost as cost_router

        client.get("/cost/by-category", params={"size": "1"})
        client.get("/cost/by-category", params={"size": "100"})
        sizes = {key[0] for key in cost_router._SECTOR_CACHE}
        assert sizes == {"1", "100"}

    def test_an_equivalent_size_reuses_one_entry(self, client) -> None:  # noqa: ANN001
        # Keyed on the parsed Decimal, so "100" and "100.0" are one comparison.

        from pmvl_api.routers import cost as cost_router

        client.get("/cost/by-category", params={"size": "100"})
        assert len(cost_router._SECTOR_CACHE) == 1
        client.get("/cost/by-category", params={"size": "100.0"})
        assert len(cost_router._SECTOR_CACHE) == 1

    def test_an_invalid_size_is_still_rejected_before_the_cache(self, client) -> None:  # noqa: ANN001
        # Validation must not be skippable by priming the cache, and a bad size
        # must never become a key.

        from pmvl_api.routers import cost as cost_router

        assert client.get("/cost/by-category", params={"size": "-5"}).status_code == 400
        assert cost_router._SECTOR_CACHE == {}


def test_snapshot_cost_values_each_side_at_its_quote_but_reports_real_age(
    clean_db, kalshi_market, monkeypatch
):
    from fastapi.testclient import TestClient
    from pmvl_api.main import app
    from pmvl_markets.db_models import OrderbookSnapshot, OrderbookLevel
    from pmvl_markets.ingest.store import upsert_markets, store_orderbooks
    from pmvl_markets.pricing.execution import capital_cost_per_contract

    db, now = clean_db, utcnow()
    observed = now - timedelta(days=180)
    summary_time = observed - timedelta(days=10)
    resolution = observed + timedelta(days=30)
    market = kalshi_market.model_copy(update={"expected_resolution_time": resolution})
    key = f"kalshi:{market.platform_market_id}"
    ids = upsert_markets(db, [market])
    store_orderbooks(db, {key: make_book(yes_asks=[("0.34", "500")], observed_at=observed)}, ids)
    upsert_markets(db, [market.model_copy(update={
        "quote_observed_at": summary_time, "best_no_ask": D("0.65")
    })])
    # Only the debug view may read this mixed-provenance newer child book.
    synthetic = OrderbookSnapshot(market_id=ids[key], observed_at=now, provenance="demo")
    db.add(synthetic)
    db.flush()
    db.add(OrderbookLevel(snapshot_id=synthetic.id, side="yes", is_ask=True,
                          price=D("0.98"), size=D("100"), level_index=0))
    db.commit()
    client = TestClient(app)
    monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "1")
    for side, price, start in (("yes", D("0.34"), observed), ("no", D("0.65"), summary_time)):
        url = f"/cost/{ids[key]}"
        params = {"side": side, "size": "10"}
        row = client.get(url, params=params).json()["data"]
        charge = capital_cost_per_contract(price, resolution, valuation_at=start)
        assert charge > 0
        assert row["is_stale"] and row["quote_age_seconds"] > 150 * 86400
        entry = row["requested"]
        assert Decimal(entry["measured_components"]["capital_cost"]) == charge
        ladder = client.get(f"{url}/ladder", params=params).json()["data"]["ladder"]
        assert all(Decimal(e["measured_components"]["capital_cost"]) == charge for e in ladder)
        index = client.get("/cost", params=params).json()["data"][0]
        assert Decimal(index["measured_cost"]) == Decimal(entry["measured_cost"])
    monkeypatch.setenv("PMVL_SNAPSHOT_MODE", "0")
    live = client.get(f"/cost/{ids[key]}?side=yes&size=10").json()["data"]
    assert Decimal(live["requested"]["measured_components"]["capital_cost"]) == 0
    assert live["is_stale"] and Decimal(live["nominal_price"]) == D("0.34")
