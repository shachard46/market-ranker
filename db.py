"""
Database connection for market-ranker. Reads from market-scarper's database.

market-ranker is a standalone project (sibling to market-scarper). Default DB path
points to ../market-scarper/polymarket.db. Override via POLYMARKET_DB_PATH.
"""

import os
from pathlib import Path

from sqlalchemy import create_engine

# market-ranker root; DB lives in sibling market-scarper
_MARKET_RANKER_ROOT = Path(__file__).resolve().parent
_DEFAULT_DB_PATH = _MARKET_RANKER_ROOT.parent / "market-scarper" / "polymarket.db"
# Fallbacks when default layout differs: DB in market-ranker first, then market-scarper sibling of projects
_FALLBACK_PATHS = [
    _MARKET_RANKER_ROOT / "polymarket.db",
    _MARKET_RANKER_ROOT.parent.parent / "market-scarper" / "polymarket.db",
]


def _count_markets(path: Path) -> int:
    """Return number of active markets in DB, or -1 if unreadable."""
    try:
        import sqlite3
        conn = sqlite3.connect(str(path), timeout=30)
        cur = conn.execute(
            "SELECT COUNT(*) FROM markets WHERE LOWER(status)='active'"
        )
        n = cur.fetchone()[0]
        conn.close()
        return n
    except Exception:
        return -1


def get_db_path() -> Path:
    """Return the database file path from env or default."""
    env_path = os.environ.get("POLYMARKET_DB_PATH")
    candidates = []
    if env_path:
        candidates.append(Path(env_path))
    if _DEFAULT_DB_PATH.exists() and _DEFAULT_DB_PATH not in candidates:
        candidates.append(_DEFAULT_DB_PATH)
    for p in _FALLBACK_PATHS:
        if p.exists() and p not in candidates:
            candidates.append(p)
    if not candidates:
        return _DEFAULT_DB_PATH
    # Prefer the candidate with the most active markets (skip empty DBs)
    best = candidates[0]
    best_n = _count_markets(best)
    for p in candidates[1:]:
        n = _count_markets(p)
        if n > best_n:
            best, best_n = p, n
    return best


def get_engine():
    """Return SQLAlchemy engine for the Polymarket database."""
    from sqlalchemy import event

    path = get_db_path()
    engine = create_engine(f"sqlite:///{path}", echo=False, connect_args={"timeout": 30})

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_conn, *_):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    return engine
