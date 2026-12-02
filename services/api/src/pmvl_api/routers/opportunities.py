"""Top-N value opportunities per resolution horizon."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, NamedTuple

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Select, false, func, or_, select
from sqlalchemy.orm import Session

from pmvl_shared.enums import JobStatus, MarketStatus, RecommendationState, Side
from pmvl_shared.timeutil import HORIZONS, Horizon, horizon_bounds, horizons_for

from pmvl_markets.db_models import JobRun, Market, ModelPrediction, Recommendation

from ..deps import DataMode, DbDep, ModeDep, apply_provenance, envelope
from ..snapshot_timing import horizon_reference_time

router = APIRouter(prefix="/opportunities", tags=["opportunities"])


def _serialize(rec: Recommendation, market: Market | None) -> dict[str, Any]:
    return {
        "id": rec.id,
        "rank": rec.rank,
        "horizon": rec.horizon,
        "batch_id": rec.batch_id,
        "market_id": rec.market_id,
        "platform": market.platform if market else None,
        "platform_market_id": market.platform_market_id if market else None,
        "title": market.title if market else "",
        "category": market.category if market else None,
        "side": rec.side,
        # Executable entry price - the VWAP of the ask ladder at reference size,
        # never a last-trade or midpoint.
        "entry_price": rec.entry_price,
        "current_price": rec.current_price,
        "total_cost_per_contract": rec.total_cost_per_contract,
        "executable_size": rec.executable_size,
        "fair_probability": rec.fair_probability,
        "fair_probability_low": rec.fair_probability_low,
        "fair_probability_high": rec.fair_probability_high,
        "net_edge": rec.net_ev_per_contract,
        "conservative_net_ev": rec.conservative_net_ev,
        "net_roi": rec.net_roi,
        "expected_profit_10": rec.expected_profit_10,
        "expected_profit_50": rec.expected_profit_50,
        "expected_profit_100": rec.expected_profit_100,
        "expected_profit_per_100_usd": rec.expected_profit_per_100_usd,
        "fractional_kelly": rec.fractional_kelly,
        "recommended_position_cap": rec.recommended_position_cap,
        "composite_score": rec.composite_score,
        "model_confidence": rec.model_confidence,
        "spread": rec.spread,
        "liquidity_usd": rec.liquidity_usd,
        "expected_resolution_time": rec.expected_resolution_time,
        "risk_flags": rec.risk_flags or [],
        "cost_breakdown": rec.cost_breakdown or {},
        "model_version": rec.model_version,
        "state": rec.state,
        "created_at": rec.created_at,
        "evidence_updated_at": rec.evidence_updated_at,
        "settlement_result": rec.settlement_result,
        "realized_profit_per_contract": rec.realized_profit_per_contract,
        "provenance": rec.provenance,
    }


class _RankBatch(NamedTuple):
    batch_id: str
    generated_at: datetime
    published_count: int | None = None


def _latest_rank_batch(db: Session, mode: DataMode) -> _RankBatch | None:
    """A completed live ranking may supersede all earlier rows by publishing zero."""
    row_stmt = select(Recommendation.batch_id, Recommendation.created_at).order_by(
        Recommendation.created_at.desc(), Recommendation.id.desc()
    )
    live = None
    if mode is not DataMode.DEMO:
        run = db.execute(
            select(JobRun.finished_at, JobRun.details)
            .where(JobRun.job_name == "rank", JobRun.status == JobStatus.SUCCESS.value,
                   JobRun.finished_at.is_not(None))
            .order_by(JobRun.finished_at.desc(), JobRun.id.desc()).limit(1)
        ).first()
        details = (run.details or {}) if run else {}
        if details.get("batch_id"):
            live = _RankBatch(
                details["batch_id"], run.finished_at, details.get("recommendations_written")
            )
        else:
            # Legacy snapshots may have only recommendation rows. Never select rows
            # written by a running or failed first job as a completed publication.
            legacy = apply_provenance(row_stmt, Recommendation.provenance, DataMode.LIVE)
            if run:
                legacy = legacy.where(Recommendation.created_at <= run.finished_at)
            else:
                first_attempt = db.scalar(
                    select(func.min(JobRun.started_at)).where(JobRun.job_name == "rank")
                )
                if first_attempt is not None:
                    legacy = legacy.where(Recommendation.created_at < first_attempt)
            row = db.execute(legacy.limit(1)).first()
            if row:
                live = _RankBatch(row.batch_id, row.created_at)
    if mode is DataMode.LIVE:
        return live

    # Synthetic batches are seeded independently of rank jobs. The debug "all"
    # view still shows one latest batch, including a newer empty live one.
    demo = db.execute(
        apply_provenance(row_stmt, Recommendation.provenance, DataMode.DEMO).limit(1)
    ).first()
    if demo and (live is None or demo.created_at > live.generated_at):
        return _RankBatch(demo.batch_id, demo.created_at)
    return live


def _batch_recommendations(
    mode: DataMode, batch: _RankBatch | None, *, include_inactive: bool = False
) -> Select:
    stmt = apply_provenance(
        select(Recommendation).where(Recommendation.batch_id == (batch.batch_id if batch else None)),
        Recommendation.provenance,
        mode,
    )
    if not include_inactive:
        stmt = stmt.where(Recommendation.state.in_((
            RecommendationState.STILL_ACTIONABLE.value, RecommendationState.EDGE_REDUCED.value,
        )))
    return stmt


@router.get("")
def list_opportunities(
    horizon: str = Query("24h", pattern="^(24h|7d|30d)$"),
    platform: str | None = Query(None),
    category: str | None = Query(None),
    side: Side | None = Query(None),
    min_liquidity: Decimal | None = Query(None),
    min_edge: Decimal | None = Query(None),
    min_confidence: Decimal | None = Query(None),
    include_inactive: bool = Query(
        False,
        description=(
            "Include recommendations whose edge has since disappeared. They are "
            "retained and labelled rather than deleted, so the list cannot be made "
            "to look better than it was."
        ),
    ),
    limit: int = Query(10, ge=1, le=100),
    db: Session = DbDep,
    mode: DataMode = ModeDep,
) -> dict[str, Any]:
    """Ranked value opportunities for one resolution horizon.

    Only markets whose fair probability rests on an *independent* prior can appear
    here; see ``/opportunities/watchlist`` for those that do not qualify.
    """
    batch = _latest_rank_batch(db, mode)
    if batch is None:
        return envelope(
            [], mode, horizon=horizon, batch_id=None, generated_at=None, count=0,
            empty_reason="No completed ranking is available in this data mode.",
        )
    stmt = (
        _batch_recommendations(mode, batch, include_inactive=include_inactive)
        .where(Recommendation.horizon == horizon)
        .order_by(Recommendation.rank, Recommendation.id)
    )
    if side is not None:
        stmt = stmt.where(Recommendation.side == side.value)
    if min_liquidity is not None:
        stmt = stmt.where(Recommendation.liquidity_usd >= min_liquidity)
    if min_edge is not None:
        stmt = stmt.where(Recommendation.conservative_net_ev >= min_edge)
    if min_confidence is not None:
        stmt = stmt.where(Recommendation.model_confidence >= min_confidence)

    recs = list(db.scalars(stmt))
    market_ids = {r.market_id for r in recs}
    markets = {
        m.id: m for m in db.scalars(select(Market).where(Market.id.in_(market_ids)))
    } if market_ids else {}

    rows = []
    for rec in recs:
        market = markets.get(rec.market_id)
        if platform and (not market or market.platform != platform):
            continue
        if category and (not market or market.category != category):
            continue
        rows.append(_serialize(rec, market))
        if len(rows) >= limit:
            break

    empty_reason = None
    if not rows:
        empty_reason = (
            "The completed ranking published no recommendations across any horizon."
            if batch.published_count == 0 else
            "No recommendations from this batch match the selected horizon and filters."
        )
    return envelope(
        rows, mode, horizon=horizon, batch_id=batch.batch_id, count=len(rows),
        generated_at=batch.generated_at, empty_reason=empty_reason,
    )


@router.get("/summary")
def summary(
    include_inactive: bool = Query(False),
    db: Session = DbDep,
    mode: DataMode = ModeDep,
) -> dict[str, Any]:
    """Counts per horizon for the latest batch, for the home page tabs.

    Applies the *same* state filter as the listing endpoint. Counting all
    recommendations while the list showed only actionable ones produced tabs
    advertising opportunities next to an empty page - the tab count must mean the
    same thing as the list beneath it.
    """
    batch = _latest_rank_batch(db, mode)
    counts = {h: 0 for h in HORIZONS}
    if batch:
        stmt = (
            _batch_recommendations(mode, batch, include_inactive=include_inactive)
            .with_only_columns(Recommendation.horizon, func.count())
            .group_by(Recommendation.horizon)
        )
        counts.update(db.execute(stmt).all())
    return envelope(
        counts, mode, batch_id=batch.batch_id if batch else None,
        generated_at=batch.generated_at if batch else None,
    )


@router.get("/funnel")
def funnel(
    horizon: str = Query("24h", pattern="^(24h|7d|30d)$"),
    db: Session = DbDep,
    mode: DataMode = ModeDep,
) -> dict[str, Any]:
    """How many markets survived each stage of the filter, and why the rest did not.

    An empty recommendation list is the normal result, but a paragraph explaining
    that reads as an excuse. The counts are the actual evidence: they show the system
    looked at everything and declined on stated grounds, which is the point of it.
    """
    now = horizon_reference_time(db, mode)

    scanned = db.scalar(
        apply_provenance(
            select(func.count()).select_from(Market), Market.provenance, mode
        )
    ) or 0

    open_markets = list(
        db.scalars(
            apply_provenance(
                select(Market).where(Market.status == MarketStatus.OPEN.value),
                Market.provenance,
                mode,
            )
        )
    )
    in_horizon = [
        m for m in open_markets
        if now is not None and horizons_for(m.expected_resolution_time, now=now)[:1] == (horizon,)
    ]
    with_book = [m for m in in_horizon if m.orderbook_depth_usd is not None]

    market_ids = {m.id for m in with_book}
    predictions = {}
    if market_ids:
        latest_at = apply_provenance(
            select(
                ModelPrediction.market_id,
                func.max(ModelPrediction.created_at).label("latest_at"),
            ).where(ModelPrediction.market_id.in_(market_ids)),
            ModelPrediction.provenance, mode,
        ).group_by(ModelPrediction.market_id).subquery()
        latest_rows = select(ModelPrediction).join(
            latest_at,
            (ModelPrediction.market_id == latest_at.c.market_id)
            & (ModelPrediction.created_at == latest_at.c.latest_at),
        )
        for prediction in db.scalars(apply_provenance(latest_rows, ModelPrediction.provenance, mode)):
            # Two predictions can share a created_at and the join then returns
            # both; the highest id is the later write within that instant.
            current = predictions.get(prediction.market_id)
            if current is None or (prediction.created_at, prediction.id) > (
                current.created_at,
                current.id,
            ):
                predictions[prediction.market_id] = prediction

    scored = [m for m in with_book if m.id in predictions]
    independent = [m for m in scored if predictions[m.id].has_independent_prior]

    batch = _latest_rank_batch(db, mode)
    recommended = db.scalar(
        _batch_recommendations(mode, batch)
        .where(Recommendation.horizon == horizon)
        .with_only_columns(func.count(), maintain_column_froms=True)
    ) or 0

    stages = [
        {"label": "Markets tracked", "count": scanned,
         "note": "across both venues"},
        {"label": "Open and resolving in this window", "count": len(in_horizon),
         "note": f"expected to settle within {horizon}"},
        {"label": "With a live orderbook", "count": len(with_book),
         "note": "a quote nobody can trade against is not a price"},
        {"label": "Scored by a probability model", "count": len(scored),
         "note": "requires a model that covers the category"},
        {"label": "With an independent prior", "count": len(independent),
         "note": "estimate does not come from the market's own price"},
        {"label": "Positive edge after all costs", "count": recommended,
         "note": "fees, slippage, transfer and capital cost deducted"},
    ]

    if batch is None:
        conclusion = "No completed ranking is available in this data mode."
    elif recommended == 0:
        conclusion = "The latest ranking has no active recommendations in this horizon."
    else:
        noun = "recommendation" if recommended == 1 else "recommendations"
        conclusion = f"The latest ranking has {recommended} active {noun} in this horizon."
    return envelope(
        stages, mode, horizon=horizon, recommended=recommended, conclusion=conclusion,
        batch_id=batch.batch_id if batch else None,
        generated_at=batch.generated_at if batch else None,
    )


def _current_market_predictions(mode: DataMode, horizon: Horizon, now: datetime | None) -> Select:
    """Join each open market to its latest prediction visible in this data mode."""
    if now is None:
        return select(Market, ModelPrediction).join(ModelPrediction).where(false())
    start, end = horizon_bounds(horizon, now=now)
    # Choose the current row before checking its independence. A newer model can
    # withdraw its estimate, including in two writes with the same timestamp.
    latest_id = (
        apply_provenance(
            select(ModelPrediction.id).where(ModelPrediction.market_id == Market.id),
            ModelPrediction.provenance,
            mode,
        )
        .order_by(ModelPrediction.created_at.desc(), ModelPrediction.id.desc())
        .limit(1)
        .correlate(Market)
        .scalar_subquery()
    )
    stmt = (
        select(Market, ModelPrediction)
        .select_from(Market)
        .join(ModelPrediction, ModelPrediction.id == latest_id)
        .where(
            Market.status == MarketStatus.OPEN.value,
            Market.expected_resolution_time > start,
            Market.expected_resolution_time <= end,
            or_(Market.event_occurrence_time.is_(None), Market.event_occurrence_time > now),
        )
    )
    return apply_provenance(stmt, Market.provenance, mode)


@router.get("/watchlist")
def watchlist(
    horizon: str = Query("24h", pattern="^(24h|7d|30d)$"),
    limit: int = Query(25, ge=1, le=100),
    db: Session = DbDep,
    mode: DataMode = ModeDep,
) -> dict[str, Any]:
    """Markets scored but **not** eligible to be recommended.

    These are markets where the only information the model had was the market's own
    price. Their "fair probability" is a restatement of that price, so any apparent
    edge would be circular. They are surfaced explicitly - rather than hidden - so the
    coverage gap is visible, but they are never presented as opportunities.
    """
    stmt = (
        _current_market_predictions(mode, horizon, horizon_reference_time(db, mode))
        .where(ModelPrediction.has_independent_prior.is_(False))
        .order_by(ModelPrediction.created_at.desc(), ModelPrediction.id.desc())
        .limit(limit)
    )
    rows = []
    for market, prediction in db.execute(stmt):
        rows.append(
            {
                "market_id": market.id,
                "platform": market.platform,
                "platform_market_id": market.platform_market_id,
                "title": market.title,
                "category": market.category,
                "best_yes_ask": market.best_yes_ask,
                "best_no_ask": market.best_no_ask,
                "spread": market.spread,
                "liquidity_usd": market.orderbook_depth_usd,
                "volume_24h": market.volume_24h,
                "expected_resolution_time": market.expected_resolution_time,
                "market_implied_probability": prediction.market_implied_probability,
                "model_confidence": prediction.model_confidence,
                "reason": "no independent prior - fair value is the market's own price",
            }
        )

    return envelope(
        rows, mode,
        horizon=horizon,
        count=len(rows),
        explanation=(
            "These markets are NOT opportunities. The model had no information source "
            "independent of the market itself, so no edge can be demonstrated against "
            "its price."
        ),
    )


@router.get("/disagreements")
def disagreements(
    horizon: str = Query("24h", pattern="^(24h|7d|30d)$"),
    min_divergence: Decimal = Query(
        Decimal("0.03"),
        description="Minimum |model - market| in probability terms.",
    ),
    max_spread: Decimal = Query(
        Decimal("0.10"),
        description=(
            "Reject markets wider than this. A book quoting 1c bid against a 41c ask "
            "has no meaningful mid, so a 'divergence' against it measures illiquidity "
            "rather than disagreement."
        ),
    ),
    limit: int = Query(20, ge=1, le=100),
    db: Session = DbDep,
    mode: DataMode = ModeDep,
) -> dict[str, Any]:
    """Markets where an **independent** model most disagrees with the market price.

    This is the platform's research output when nothing clears the recommendation
    gate, which on efficiently-priced venues is most of the time. Every row here has
    a probability estimate that does *not* come from the market's own price, so the
    divergence is real information rather than an artefact - but none of them has
    cleared the conservative bound after costs, so **none is a recommendation**.

    Ranked by divergence, not by expected value, because the point is to surface
    where the model and the market see the world differently and let a human judge
    which one is wrong. A large divergence usually means the model is missing
    something the market knows.
    """
    stmt = _current_market_predictions(mode, horizon, horizon_reference_time(db, mode)).where(
        ModelPrediction.has_independent_prior.is_(True),
        # Historical predictions may have an independence flag without a saved
        # independent probability. The blended estimate cannot stand in for it.
        ModelPrediction.independent_probability.is_not(None),
        ModelPrediction.market_implied_probability.is_not(None),
        Market.best_yes_bid.is_not(None),
        Market.best_yes_ask.is_not(None),
    )
    rows = []
    for market, prediction in db.execute(stmt):
        # A crossed or wide book does not establish a meaningful market midpoint.
        spread = market.best_yes_ask - market.best_yes_bid
        if spread < 0 or spread > max_spread:
            continue
        implied = prediction.market_implied_probability
        divergence = prediction.independent_probability - implied
        if abs(divergence) < min_divergence:
            continue

        rows.append(
            {
                "market_id": market.id,
                "platform": market.platform,
                "platform_market_id": market.platform_market_id,
                "title": market.title,
                "subtitle": market.subtitle,
                "category": market.category,
                "market_implied_probability": implied,
                "model_probability": prediction.independent_probability,
                "model_low": prediction.independent_probability_low,
                "model_high": prediction.independent_probability_high,
                "divergence": divergence,
                "abs_divergence": abs(divergence),
                "direction": "model_higher" if divergence > 0 else "model_lower",
                "model_confidence": prediction.model_confidence,
                "best_yes_ask": market.best_yes_ask,
                "best_no_ask": market.best_no_ask,
                "spread": spread,
                "liquidity_usd": market.orderbook_depth_usd,
                "volume_24h": market.volume_24h,
                "expected_resolution_time": market.expected_resolution_time,
                "explanation": prediction.explanation,
                "model_version": prediction.model_version,
            }
        )

    rows.sort(key=lambda r: (-r["abs_divergence"], r["market_id"]))
    rows = rows[:limit]

    return envelope(
        rows, mode,
        horizon=horizon,
        count=len(rows),
        is_recommendation_list=False,
        explanation=(
            "These are NOT recommendations. Each row has an independent model estimate "
            "that differs from the market price, and is ranked by the absolute difference. "
            "The ranking does not evaluate execution costs. A large divergence more "
            "often means the model is missing information than that the market is wrong."
        ),
    )
