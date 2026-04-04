#!/usr/bin/env python3
"""
Rank Polymarket markets by quantitative scoring to find actionable trading opportunities.

Loads active markets and their history from the Polymarket SQLite DB, applies hard filters
and scoring attributes, and returns the top N markets by interest_score.

Usage:
    python rank_markets.py [--limit N] [--db-path PATH] [--no-domain-exclusions] [--verbose]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import pandas as pd

from db import get_engine
from scoring import (
    apply_hard_filters,
    domain_exclusion_mask,
    score_ghost_awakens,
    score_information_drift,
    score_recent_breakout,
    score_spread_anomaly,
    score_volume_shock,
)

def _effective_liquidity(current: float | None, hist: pd.DataFrame | None) -> float | None:
    """Use current liquidity if valid (>0); else use most recent non-null from history."""
    if hist is None or hist.empty or "liquidity" not in hist.columns:
        return current
    if not (pd.isna(current) or current == 0):
        return float(current)
    # Get most recent non-null liquidity from history (sorted by datetime desc)
    valid = hist["liquidity"].dropna()
    valid = valid[valid > 0]
    if valid.empty:
        return current
    return float(valid.iloc[-1])  # last row = most recent (history is asc by datetime)


# (scorer_fn, args_getter, attribute_name). args_getter(row, hist, daily, eff_liq) -> tuple
def _scorer_args(row, hist, daily, eff_liq):
    return [
        (score_volume_shock, (row["market_id"], hist, daily), "Volume Shock"),
        (score_recent_breakout, (row.get("price"), hist), "Breakout"),
        (score_spread_anomaly, (row.get("spread"), hist), "Spread Anomaly"),
        (score_information_drift, (hist,), "Information Drift"),
        (score_ghost_awakens, (eff_liq, hist), "Ghost Awakens"),
    ]


def load_markets_and_history(engine) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Load active markets joined with latest change, and full market_change history.
    Returns (markets_with_latest, history_df, daily_activity_df).
    """
    # Markets with latest change (volume, liquidity, midpoint, spread from market_change)
    # status='active' = tradeable. outcome NULL = unresolved in market-scarper. Some DBs
    # (e.g. market-ranker/polymarket.db) set outcome for active markets; use status only.
    markets_sql = """
    SELECT
        m.market_id,
        m.status,
        m.question,
        m.slug,
        m.market_category,
        m.category,
        m.tags,
        m.description,
        m.change_id,
        mc.datetime AS last_datetime,
        mc.midpoint AS midpoint,
        mc.spread AS spread,
        mc.volume,
        mc.liquidity,
        mc.last_trade_price,
        mc.yes_price,
        COALESCE(mc.last_trade_price, mc.yes_price) AS price
    FROM markets m
    LEFT JOIN market_change mc ON m.change_id = mc.change_id
    WHERE LOWER(m.status) = 'active'
    """
    markets = pd.read_sql(markets_sql, engine)
    markets["last_datetime"] = pd.to_datetime(markets["last_datetime"], utc=True)
    for col in ("liquidity", "midpoint", "spread", "price", "yes_price", "last_trade_price"):
        markets[col] = pd.to_numeric(markets[col], errors="coerce")

    # Full history for scoring (last 7+ days of changes per market)
    history_sql = """
    SELECT
        market_id,
        datetime,
        COALESCE(last_trade_price, yes_price) AS price,
        spread,
        volume,
        liquidity
    FROM market_change
    WHERE datetime >= datetime('now', '-8 days')
    ORDER BY market_id, datetime
    """
    history = pd.read_sql(history_sql, engine)
    history["datetime"] = pd.to_datetime(history["datetime"], utc=True)
    for col in ("price", "spread", "liquidity"):
        history[col] = pd.to_numeric(history[col], errors="coerce")

    # Daily activity: sum of abs(price diff) per market per day as volume proxy
    history["date"] = history["datetime"].dt.date
    history["price_diff"] = history.groupby("market_id")["price"].diff().abs()
    daily = (
        history.groupby(["market_id", "date"])["price_diff"]
        .sum()
        .reset_index()
        .rename(columns={"price_diff": "activity"})
    )

    return markets, history, daily


def compute_scores(
    markets: pd.DataFrame,
    history: pd.DataFrame,
    daily_activity: pd.DataFrame,
) -> pd.DataFrame:
    """Compute interest_score and triggered_attributes for each market."""
    history_by_market = {
        mid: g.sort_values("datetime")
        for mid, g in history.groupby("market_id")
    }
    daily_by_market = {
        mid: g.sort_values("date")
        for mid, g in daily_activity.groupby("market_id")
    }

    rows = []
    for _, row in markets.iterrows():
        mid = row["market_id"]
        hist = history_by_market.get(mid)
        daily = daily_by_market.get(mid)
        eff_liq = _effective_liquidity(row.get("liquidity"), hist)

        total = 0
        triggered = []
        ghost_triggered = False
        for fn, args, name in _scorer_args(row, hist, daily, eff_liq):
            pts, ok = fn(*args)
            total += pts
            if ok:
                triggered.append(name)
                if name == "Ghost Awakens":
                    ghost_triggered = True
        rows.append({
            "market_id": mid,
            "slug": row["slug"],
            "question": row["question"],
            "interest_score": int(total),
            "triggered_attributes": triggered,
            "_ghost_triggered": ghost_triggered,
            "effective_liquidity": eff_liq,
        })

    return pd.DataFrame(rows)


def run_ranker(
    limit: int = 90,
    db_path: Path | None = None,
    *,
    domain_exclusions: bool = True,
    verbose: bool = False,
) -> list[dict]:
    """
    Load data, apply filters, score, and return top `limit` markets.
    """
    if db_path is not None:
        os.environ["POLYMARKET_DB_PATH"] = str(db_path)

    engine = get_engine()
    markets, history, daily_activity = load_markets_and_history(engine)

    if markets.empty:
        return []

    if domain_exclusions:
        excl = domain_exclusion_mask(markets)
        n_excl = int(excl.sum())
        if n_excl and verbose:
            print(
                f"Excluded {n_excl} markets (sports / Middle East domain filter).",
                file=sys.stderr,
            )
        markets = markets.loc[~excl].reset_index(drop=True)

    if markets.empty:
        return []

    scored = compute_scores(markets, history, daily_activity)
    merged = markets.merge(
        scored[["market_id", "interest_score", "triggered_attributes", "_ghost_triggered", "effective_liquidity"]],
        on="market_id",
        how="left",
    )
    merged["_ghost_triggered"] = merged["_ghost_triggered"].fillna(False)
    # Use effective liquidity (fallback from history when current is null/0) for hard filters
    merged["liquidity"] = merged["effective_liquidity"].combine_first(merged["liquidity"])

    filtered = apply_hard_filters(
        merged.drop(columns=["_ghost_triggered"]),
        merged["_ghost_triggered"],
    )
    top = filtered.sort_values("interest_score", ascending=False).head(limit)

    return top[
        ["market_id", "slug", "question", "interest_score", "triggered_attributes"]
    ].to_dict(orient="records")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rank Polymarket markets by quantitative scoring."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=90,
        help="Number of top markets to return (default: 90)",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Override database path (default: POLYMARKET_DB_PATH or market-scarper/polymarket.db)",
    )
    parser.add_argument(
        "--output",
        choices=["json", "table"],
        default="json",
        help="Output format: json (default) or table",
    )
    parser.add_argument(
        "--no-domain-exclusions",
        action="store_true",
        help="Do not exclude sports or Middle East conflict markets (default: exclusions on)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Log domain exclusion count to stderr",
    )
    args = parser.parse_args()

    try:
        results = run_ranker(
            limit=args.limit,
            db_path=args.db_path,
            domain_exclusions=not args.no_domain_exclusions,
            verbose=args.verbose,
        )
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if args.output == "json":
        print(json.dumps(results, indent=2))
    else:
        df = pd.DataFrame(results)
        if df.empty:
            print("No markets matched filters.")
        else:
            print(df.to_string(index=False))

    return 0


if __name__ == "__main__":
    sys.exit(main())
