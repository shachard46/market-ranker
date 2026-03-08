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


def get_db_path() -> Path:
    """Return the database file path from env or default."""
    env_path = os.environ.get("POLYMARKET_DB_PATH")
    if env_path:
        return Path(env_path)
    return _DEFAULT_DB_PATH


def get_engine():
    """Return SQLAlchemy engine for the Polymarket database."""
    path = get_db_path()
    return create_engine(f"sqlite:///{path}", echo=False)
