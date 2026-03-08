# Market Ranker

Ranks Polymarket markets by quantitative scoring to surface the top actionable trading opportunities.

## Setup

```bash
pip install -r requirements.txt
```

Requires: `pandas`, `sqlalchemy`.

The database must exist at `../market-scarper/polymarket.db` (market-ranker is a sibling of market-scarper) or set `POLYMARKET_DB_PATH`.

## Usage

```bash
python rank_markets.py [--limit N] [--output json|table]
```

Example:
```bash
python rank_markets.py --limit 90
```

Output: JSON list of top markets with `market_id`, `slug`, `question`, `interest_score`, `triggered_attributes`.
