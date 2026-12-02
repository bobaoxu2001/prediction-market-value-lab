"""Per-venue observation evidence required to promote a new SQLite snapshot."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from .timeutil import iso, parse_ts

# The research product allows a two-hour quote age. A delayed publication must
# meet the same limit even when the candidate passed at the end of its run.
MAX_QUOTE_AGE = timedelta(hours=2)
CLOCK_SKEW = timedelta(seconds=30)
VENUES = ("kalshi", "polymarket")


def publication_quote_evidence(
    candidate: Path,
    *,
    run_started_at: datetime,
    run_finished_at: datetime,
    now: datetime,
) -> tuple[dict[str, dict], list[str]]:
    """Count distinct live markets with an observed, usable ask in this run.

    The observed time is the collector's receipt time. A supplied exchange book
    timestamp must also be recent. Kalshi books can omit it. Either outcome may
    have liquidity, so an actual ask level with a valid price and size suffices.
    """
    if run_started_at > run_finished_at or run_finished_at > now + CLOCK_SKEW:
        return {}, ["invalid publication observation window: reversed or in the future"]

    evidence = {
        venue: {"market_count": 0, "latest_observed_at": None} for venue in VENUES
    }
    observed_markets: dict[str, set[int]] = {venue: set() for venue in VENUES}
    latest: dict[str, datetime] = {}
    future: set[str] = set()
    currently_usable: set[str] = set()
    try:
        with closing(sqlite3.connect(candidate.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                """
                SELECT m.platform, m.id, b.observed_at, b.source_timestamp, m.close_time
                FROM markets AS m JOIN orderbook_snapshots AS b ON b.market_id = m.id
                WHERE m.platform IN (?, ?) AND m.provenance = 'live' AND b.provenance = 'live'
                  AND m.status = 'open' AND m.accepting_orders = 1
                  AND (m.close_time IS NULL OR julianday(m.close_time) > julianday(?))
                  AND julianday(b.observed_at) >= julianday(?)
                  AND EXISTS (
                    SELECT 1 FROM orderbook_levels AS l
                    WHERE l.snapshot_id = b.id AND l.is_ask = 1 AND l.side IN ('yes', 'no')
                      AND CAST(l.price AS REAL) > 0 AND CAST(l.price AS REAL) < 1
                      AND CAST(l.size AS REAL) > 0
                  )
                """,
                (*VENUES, iso(run_finished_at), iso(run_started_at)),
            )
            for venue, market_id, received, source, closed in rows:
                observed_at = parse_ts(received)
                if observed_at is None or observed_at < run_started_at:
                    continue
                source_at = parse_ts(source)
                if observed_at > min(now, run_finished_at) + CLOCK_SKEW or (
                    source_at is not None and source_at > observed_at + CLOCK_SKEW
                ):
                    future.add(venue)
                    continue
                if source is not None and (
                    source_at is None or run_finished_at - source_at > MAX_QUOTE_AGE
                ):
                    continue
                # The report describes evidence at run completion and must remain
                # reproducible. Promotion also requires one still-open market whose
                # receipt AND exchange timestamps remain recent at verification.
                closes_at = parse_ts(closed)
                if (
                    (closes_at is None or closes_at > now)
                    and now - min(observed_at, source_at or observed_at) <= MAX_QUOTE_AGE
                ):
                    currently_usable.add(venue)
                observed_markets[venue].add(market_id)
                if venue not in latest or observed_at > latest[venue]:
                    latest[venue] = observed_at
    except (sqlite3.Error, OverflowError, OSError, ValueError) as exc:
        return evidence, [f"cannot read candidate quote coverage: {exc}"]

    problems = []
    for venue in VENUES:
        last = latest.get(venue)
        evidence[venue] = {
            "market_count": len(observed_markets[venue]),
            "latest_observed_at": iso(last),
        }
        if venue in future:
            problems.append(f"{venue}: usable order book has a future observation timestamp")
        if last is None:
            problems.append(f"{venue}: no usable live open-market ask observed during this run")
        elif now - last > MAX_QUOTE_AGE:
            problems.append(f"{venue}: latest in-run ask observation is over two hours old")
        elif venue not in currently_usable:
            problems.append(f"{venue}: no still-open market with a fresh in-run ask at publication")
    return evidence, problems
