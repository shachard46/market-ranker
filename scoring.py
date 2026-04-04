"""
Quantitative scoring attributes for market ranking.

Each function computes (points, triggered) for a market.
Uses vectorized Pandas operations where possible.
"""

from __future__ import annotations

import re

import pandas as pd

# --- Constants ---
# Domain exclusions: keep aligned with market-ranker-agent SOUL.md (Trash Filter, restricted domains).

# Sports: category label and high-signal text (avoid bare "football" / bare "jordan" for ME).
_SPORTS_TEXT_PARTS = (
    r"\bnfl\b",
    r"\bnba\b",
    r"\bmlb\b",
    r"\bnhl\b",
    r"\bmls\b",
    r"\bwnba\b",
    r"\bufc\b",
    r"\bf1\b",
    r"formula\s*1",
    r"premier\s+league",
    r"bundesliga",
    r"serie\s+a\b",
    r"la\s+liga",
    r"champions\s+league",
    r"world\s+cup",
    r"\bolympics\b",
    r"super\s+bowl",
    r"\bplayoffs\b",
    r"march\s+madness",
    r"wimbledon",
    r"\bpga\b",
    r"\bnascar\b",
    r"motorsports?",
    r"horse\s+racing",
    r"\bncaa\b",
    r"\bufl\b",
    r"\bxfl\b",
    r"\bcfb\b",
    r"\bcbb\b",
)
SPORTS_TEXT_REGEX = re.compile("|".join(_SPORTS_TEXT_PARTS))

# Middle East conflict / geopolitics (no bare \bjordan\b — collides with Michael Jordan).
_MIDDLE_EAST_PARTS = (
    r"\bgaza\b",
    r"\bpalestine\b",
    r"\bpalestinian\b",
    r"west\s+bank",
    r"\bhamas\b",
    r"\bhezbollah\b",
    r"houthi",
    r"\bisrael\b",
    r"\bisraeli\b",
    r"\bidf\b",
    r"tel\s+aviv",
    r"\bjerusalem\b",
    r"\bsyria\b",
    r"\bsyrian\b",
    r"\byemen\b",
    r"\byemeni\b",
    r"\biraq\b",
    r"\biraqi\b",
    r"\biran\b",
    r"\biranian\b",
    r"\blebanon\b",
    r"\blebanese\b",
    r"saudi\s+arabia",
    r"\bsaudi\b",
    r"\buae\b",
    r"united\s+arab\s+emirates",
    r"\bqatar\b",
    r"\bkuwait\b",
    r"\bbahrain\b",
    r"\boman\b",
    r"\bamman\b",
    r"\bjordanian\b",
    r"\bpkk\b",
    r"\bisis\b",
    r"\bisil\b",
    r"middle\s+east",
    r"\bkurdistan\b",
    r"\bgolan\b",
    r"\bturkish\b",
    r"\berdogan\b",
    r"\bankara\b",
    r"\bred\s+sea\b",
)
MIDDLE_EAST_REGEX = re.compile("|".join(_MIDDLE_EAST_PARTS))


def _text_col(df: pd.DataFrame, name: str) -> pd.Series:
    if name not in df.columns:
        return pd.Series("", index=df.index, dtype=str)
    return df[name].fillna("").astype(str)


def combined_market_text(df: pd.DataFrame) -> pd.Series:
    """Lowercase blob: question, slug, description, tags, categories (for keyword exclusion)."""
    blob = (
        _text_col(df, "question")
        + " "
        + _text_col(df, "slug")
        + " "
        + _text_col(df, "description")
        + " "
        + _text_col(df, "tags")
        + " "
        + _text_col(df, "market_category")
        + " "
        + _text_col(df, "category")
    )
    return blob.str.lower()


def sports_category_mask(df: pd.DataFrame) -> pd.Series:
    """True where market_category / category indicates sports (vectorized)."""
    mc = _text_col(df, "market_category").str.lower().str.strip()
    cat = _text_col(df, "category").str.lower().str.strip()
    return (mc == "sports") | (cat == "sports") | mc.str.contains(
        r"\besports\b", regex=True, na=False
    )


def domain_exclusion_mask(df: pd.DataFrame) -> pd.Series:
    """
    True = exclude this market (sports or Middle East conflict domain).

    Expects columns: question, slug, and optionally description, tags,
    market_category, category.
    """
    if df.empty:
        return pd.Series(dtype=bool)
    text = combined_market_text(df)
    sports_text = text.str.contains(SPORTS_TEXT_REGEX, na=False, regex=True)
    me_text = text.str.contains(MIDDLE_EAST_REGEX, na=False, regex=True)
    return sports_category_mask(df) | sports_text | me_text


MIN_PRICE = 0.03
MAX_PRICE = 0.97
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
    current_price: float,
    history: pd.DataFrame,
    cutoff_hours: float = BREAKOUT_LOOKBACK_HOURS,
) -> tuple[int, bool]:
    """Recent Breakout: price changed >10% in last 24h. +30 pts."""
    recent = _history_in_window(history, hours=cutoff_hours)
    if recent.empty:
        return 0, False
    oldest_price = recent["price"].iloc[0]
    if pd.isna(oldest_price) or pd.isna(current_price):
        return 0, False
    triggered = abs(current_price - oldest_price) >= BREAKOUT_THRESHOLD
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
    """Information Drift: >=80% of last 20 price changes in same direction. +25 pts."""
    if history is None or len(history) < lookback + 1:
        return 0, False
    diffs = history.tail(lookback + 1)["price"].diff().dropna()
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
    prices = recent["price"].dropna()
    if len(prices) < 2:
        return 0, False
    triggered = abs(prices.iloc[-1] - prices.iloc[0]) >= price_change_threshold
    return _result(40, triggered)


def apply_hard_filters(
    df: pd.DataFrame,
    ghost_mask: pd.Series,
) -> pd.DataFrame:
    """
    Apply hard filters: status=active, liquidity>=500 (or ghost), price in [0.03, 0.97].
    Price NaN = dead market (no recent data), disqualify.
    """
    out = df.copy()
    out["_pass_status"] = out["status"].str.lower() == "active"
    # Price must be valid and in range; NaN = disqualify
    out["_pass_midpoint"] = out["price"].notna() & out["price"].between(
        MIN_PRICE, MAX_PRICE, inclusive="both"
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
