"""
Quantitative scoring attributes for market ranking.

Each function computes (points, triggered) for a market.
Uses vectorized Pandas operations where possible.
"""

from __future__ import annotations

import pandas as pd

# --- Constants ---
MIN_MIDPOINT = 0.03
MAX_MIDPOINT = 0.97
MIN_LIQUIDITY = 500.0
GHOST_LIQUIDITY_THRESHOLD = 2000.0
GHOST_PRICE_CHANGE_THRESHOLD = 0.05
GHOST_LOOKBACK_MINUTES = 30
BREAKOUT_THRESHOLD = 0.10
BREAKOUT_LOOKBACK_HOURS = 24
SPREAD_ANOMALY_MULTIPLIER = 2.0
SPREAD_LOOKBACK_HOURS = 48
INFO_DRIFT_PCT = 0.80
INFO_DRIFT_LOOKBACK = 20
VOLUME_ROLLING_DAYS = 7
VOLUME_ZSCORE_2_PTS = 10
VOLUME_ZSCORE_3_PTS = 20
VOLUME_ZSCORE_5_PTS = 50


def _result(pts: int, triggered: bool) -> tuple[int, bool]:
    return (pts if triggered else 0, triggered)


def _history_in_window(
    history: pd.DataFrame,
    *,
    hours: float | None = None,
    minutes: int | None = None,
    before: bool = False,
) -> pd.DataFrame:
    """Slice history by time window. before=True uses rows before cutoff, else after."""
    if history is None or len(history) < 2:
        return pd.DataFrame()
    delta = pd.Timedelta(hours=hours or 0, minutes=minutes or 0)
    cutoff = pd.Timestamp.utcnow() - delta
    if before:
        return history[history["datetime"] < cutoff]
    return history[history["datetime"] >= cutoff]


def _volume_zscore_points(z: float) -> int:
    """Map Z-score to points (10/20/50)."""
    if z >= 5:
        return VOLUME_ZSCORE_5_PTS
    if z >= 3:
        return VOLUME_ZSCORE_3_PTS
    if z >= 2:
        return VOLUME_ZSCORE_2_PTS
    return 0


def score_volume_shock(
    market_id: str,
    history: pd.DataFrame,
    daily_activity: pd.DataFrame,
) -> tuple[int, bool]:
    """
    Volume Shock: Z-score of last 24h activity vs 7-day rolling mean/std.
    Uses daily activity (sum of abs midpoint changes) as volume proxy.
    """
    if (
        history is None or history.empty
        or daily_activity is None or daily_activity.empty
        or len(daily_activity) < VOLUME_ROLLING_DAYS + 1
    ):
        return 0, False

    activity_series = daily_activity["activity"].astype(float)
    last_24h = activity_series.iloc[-1]
    rolling = activity_series.rolling(VOLUME_ROLLING_DAYS, min_periods=3)
    mean_7d = rolling.mean().iloc[-2]
    std_7d = rolling.std().iloc[-2]
    if pd.isna(std_7d) or std_7d == 0:
        return 0, False
    z = (last_24h - mean_7d) / std_7d
    if pd.isna(z) or z < 2:
        return 0, False
    return _volume_zscore_points(z), True


def score_recent_breakout(
    current_midpoint: float,
    history: pd.DataFrame,
    cutoff_hours: float = BREAKOUT_LOOKBACK_HOURS,
) -> tuple[int, bool]:
    """Recent Breakout: midpoint changed >10% in last 24h. +30 pts."""
    recent = _history_in_window(history, hours=cutoff_hours)
    if recent.empty:
        return 0, False
    oldest_mid = recent["midpoint"].iloc[0]
    if pd.isna(oldest_mid) or pd.isna(current_midpoint):
        return 0, False
    triggered = abs(current_midpoint - oldest_mid) >= BREAKOUT_THRESHOLD
    return _result(30, triggered)


def score_spread_anomaly(
    current_spread: float,
    history: pd.DataFrame,
    lookback_hours: float = SPREAD_LOOKBACK_HOURS,
) -> tuple[int, bool]:
    """Spread Anomaly: current spread > 2x average of prior 48h. +20 pts."""
    if pd.isna(current_spread):
        return 0, False
    prior = _history_in_window(history, hours=lookback_hours, before=True)
    if prior.empty or prior["spread"].isna().all():
        return 0, False
    avg_spread = prior["spread"].mean()
    if pd.isna(avg_spread) or avg_spread <= 0:
        return 0, False
    triggered = current_spread >= SPREAD_ANOMALY_MULTIPLIER * avg_spread
    return _result(20, triggered)


def score_information_drift(
    history: pd.DataFrame,
    lookback: int = INFO_DRIFT_LOOKBACK,
    pct_threshold: float = INFO_DRIFT_PCT,
) -> tuple[int, bool]:
    """Information Drift: >=80% of last 20 midpoint changes in same direction. +25 pts."""
    if history is None or len(history) < lookback + 1:
        return 0, False
    diffs = history.tail(lookback + 1)["midpoint"].diff().dropna()
    if len(diffs) < lookback:
        return 0, False
    positive = (diffs > 0).sum()
    negative = (diffs < 0).sum()
    total_dir = positive + negative
    if total_dir == 0:
        return 0, False
    triggered = max(positive, negative) / total_dir >= pct_threshold
    return _result(25, triggered)


def score_ghost_awakens(
    liquidity: float,
    history: pd.DataFrame,
    lookback_minutes: int = GHOST_LOOKBACK_MINUTES,
    price_change_threshold: float = GHOST_PRICE_CHANGE_THRESHOLD,
) -> tuple[int, bool]:
    """
    Ghost Awakens: liquidity < 2000, trade in last 30 min, price change > 5%.
    Bypasses min liquidity filter. +40 pts.
    """
    if pd.isna(liquidity) or liquidity >= GHOST_LIQUIDITY_THRESHOLD:
        return 0, False
    recent = _history_in_window(history, minutes=lookback_minutes)
    if recent.empty:
        return 0, False
    midpoints = recent["midpoint"].dropna()
    if len(midpoints) < 2:
        return 0, False
    triggered = abs(midpoints.iloc[-1] - midpoints.iloc[0]) >= price_change_threshold
    return _result(40, triggered)


def apply_hard_filters(
    df: pd.DataFrame,
    ghost_mask: pd.Series,
) -> pd.DataFrame:
    """
    Apply hard filters: status=active, liquidity>=500 (or ghost), midpoint in [0.03, 0.97].
    Midpoint NaN = dead market (no recent data), disqualify.
    """
    out = df.copy()
    out["_pass_status"] = out["status"].str.lower() == "active"
    # Midpoint must be valid and in range; NaN = disqualify
    out["_pass_midpoint"] = out["midpoint"].notna() & out["midpoint"].between(
        MIN_MIDPOINT, MAX_MIDPOINT, inclusive="both"
    )
    # NULL = pass (batch-only). 0 = fail (fake). > 0: require >= 500 or ghost.
    liq = out["liquidity"]
    out["_pass_liquidity"] = liq.isna() | (
        (liq > 0) & ((liq >= MIN_LIQUIDITY) | ghost_mask)
    )
    out = out[
        out["_pass_status"]
        & out["_pass_midpoint"]
        & out["_pass_liquidity"]
    ].drop(columns=["_pass_status", "_pass_midpoint", "_pass_liquidity"])
    return out
