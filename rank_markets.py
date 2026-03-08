#!/usr/bin/env python3
"""
Rank Polymarket markets by quantitative scoring to find actionable trading opportunities.

Loads active markets and their history from the Polymarket SQLite DB, applies hard filters
and scoring attributes, and returns the top N markets by interest_score.

Usage:
    python rank_markets.py [--limit N] [--db-path PATH]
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
    score_ghost_awakens,
    score_information_drift,
    score_recent_breakout,
    score_spread_anomaly,
    score_volume_shock,
)


def load_markets_and_history(engine) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """
    Load active markets joined with latest change, and full market_change history.
    Returns (markets_with_latest, history_df, daily_activity_df).
    """
    # Markets with latest change (volume, liquidity, midpoint, spread from market_change)
    markets_sql = """
    SELECT
        m.market_id,
        m.status,
        m.question,
        m.slug,
        m.change_id,
        mc.datetime AS last_datetime,
        mc.midpoint AS midpoint,
        mc.spread AS spread,
        mc.volume,
        mc.liquidity,
        mc.last_trade_price
    FROM markets m
    LEFT JOIN market_change mc ON m.change_id = mc.change_id
    WHERE LOWER(m.status) = 'active'
      AND m.outcome IS NULL
    """
    markets = pd.read_sql(markets_sql, engine)
    markets["last_datetime"] = pd.to_datetime(markets["last_datetime"], utc=True)
    markets["liquidity"] = pd.to_numeric(markets["liquidity"], errors="coerce")
    markets["midpoint"] = pd.to_numeric(markets["midpoint"], errors="coerce")
    markets["spread"] = pd.to_numeric(markets["spread"], errors="coerce")

    # Full history for scoring (last 7+ days of changes per market)
    history_sql = """
    SELECT
        market_id,
        datetime,
        midpoint,
        spread,
        volume
    FROM market_change
    WHERE datetime >= datetime('now', '-8 days')
    ORDER BY market_id, datetime
    """
    history = pd.read_sql(history_sql, engine)
    history["datetime"] = pd.to_datetime(history["datetime"], utc=True)
    history["midpoint"] = pd.to_numeric(history["midpoint"], errors="coerce")
    history["spread"] = pd.to_numeric(history["spread"], errors="coerce")

    # Daily activity: sum of abs(midpoint diff) per market per day as volume proxy
    history["date"] = history["datetime"].dt.date
    history["mid_diff"] = history.groupby("market_id")["midpoint"].diff().abs()
    daily = (
        history.groupby(["market_id", "date"])["mid_diff"]
        .sum()
        .reset_index()
        .rename(columns={"mid_diff": "activity"})
    )

    return markets, history, daily


def compute_scores(
    markets: pd.DataFrame,
    history: pd.DataFrame,
    daily_activity: pd.DataFrame,
) -> pd.DataFrame:
    """
    Compute interest_score and triggered_attributes for each market.
    Returns enriched markets DataFrame.
    """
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

        ghost_pts, ghost_triggered = score_ghost_awakens(
            row.get("liquidity"), hist
        )
        vol_pts, vol_triggered = score_volume_shock(mid, hist, daily)
        breakout_pts, breakout_triggered = score_recent_breakout(
            row.get("midpoint"), hist
        )
        spread_pts, spread_triggered = score_spread_anomaly(
            row.get("spread"), hist
        )
        drift_pts, drift_triggered = score_information_drift(hist)

        total = ghost_pts + vol_pts + breakout_pts + spread_pts + drift_pts
        triggered = []
        if vol_triggered:
            triggered.append("Volume Shock")
        if breakout_triggered:
            triggered.append("Breakout")
        if spread_triggered:
            triggered.append("Spread Anomaly")
        if drift_triggered:
            triggered.append("Information Drift")
        if ghost_triggered:
            triggered.append("Ghost Awakens")

        rows.append({
            "market_id": mid,
            "slug": row["slug"],
            "question": row["question"],
            "interest_score": int(total),
            "triggered_attributes": triggered,
            "_ghost_triggered": ghost_triggered,
        })

    return pd.DataFrame(rows)


def run_ranker(limit: int = 90, db_path: Path | None = None) -> list[dict]:
    """
    Load data, apply filters, score, and return top `limit` markets.
    """
    if db_path is not None:
        os.environ["POLYMARKET_DB_PATH"] = str(db_path)

    engine = get_engine()
    markets, history, daily_activity = load_markets_and_history(engine)

    if markets.empty:
        return []

    scored = compute_scores(markets, history, daily_activity)
    merged = markets.merge(
        scored[["market_id", "_ghost_triggered"]],
        on="market_id",
        how="left",
    )
    merged["_ghost_triggered"] = merged["_ghost_triggered"].fillna(False)

    filtered = apply_hard_filters(
        merged.drop(columns=["_ghost_triggered"]),
        merged["_ghost_triggered"],
    )

    result = filtered.merge(
        scored.drop(columns=["_ghost_triggered"]),
        on="market_id",
        how="inner",
    )

    result = result.sort_values("interest_score", ascending=False)
    top = result.head(limit)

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
    args = parser.parse_args()

    try:
        results = run_ranker(limit=args.limit, db_path=args.db_path)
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
