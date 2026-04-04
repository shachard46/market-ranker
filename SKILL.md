---
name: polymarket-market-ranker
description: Ranks Polymarket markets by quantitative scoring to surface the top actionable trading opportunities. Use daily to find the top 90 markets worth researching.
---

# Polymarket Market Ranker Skill

This skill runs a quantitative scoring system over the Polymarket database (~35,000 markets) and returns the **top 90 most actionable markets** for research and potential trading. It uses vectorized Pandas/SQLAlchemy for speed and connects directly to the database. Invoke it via the **`market-ranker`** shell command after install (see below).

## When to Use

- **Daily research:** Run once per day to get a fresh ranked list of markets to investigate.
- **Finding opportunities:** User asks for "markets to research," "trading opportunities," "what Polymarket markets should I look at," or "ranked Polymarket markets."
- **Quantitative screening:** User wants a data-driven shortlist instead of browsing thousands of markets.

## Command

**market-ranker** is a standalone project (sibling to **market-scraper**, not inside it). Install so the CLI is on your `PATH`:

```bash
cd /path/to/market-ranker
pip install -e .
```

Then run:

```bash
market-ranker [--limit N] [--db-path PATH] [--output json|table] [--no-domain-exclusions] [--verbose]
```

The database usually lives in **market-scraper**. Default resolution follows `db.py` (e.g. sibling `market-scraper/polymarket.db`). Override with `--db-path` or:

```bash
POLYMARKET_DB_PATH=/path/to/market-scraper/polymarket.db market-ranker --limit 90
```

**Arguments:**

- `--limit N` – Number of top markets to return (default: 90).
- `--db-path PATH` – Override database path (default: `POLYMARKET_DB_PATH` or resolved sibling path).
- `--output json|table` – Output format (default: json).
- `--no-domain-exclusions` – By default, sports and Middle East conflict markets are removed before scoring; pass this flag to include them.
- `--verbose` – Print how many markets were removed by the domain filter to stderr (only when that filter is enabled).

**Domain exclusions (default on):** Before scoring, markets are dropped if they look like **sports** (e.g. `market_category` / `category` = sports, esports, or text matches leagues such as NFL, NBA, Premier League, World Cup, Olympics) or **Middle East wars / conflict** (keywords and phrases on `question`, `slug`, `description`, `tags`, and category fields—aligned with the market-ranker-agent Trash Filter in `SOUL.md`). This is heuristic; use `--no-domain-exclusions` if you need an unfiltered rank.

## Output Interpretation

The command prints a JSON list of markets (or a table with `--output table`), each with:

| Field | Meaning |
|-------|---------|
| `market_id` | Polymarket condition_id; use with `poly-scan get_market <id>` (from market-scraper) for details. |
| `slug` | URL-friendly identifier. |
| `question` | The market question. |
| `interest_score` | Total points from the scoring system (higher = more actionable). |
| `triggered_attributes` | List of signals that contributed to the score (e.g. `["Breakout", "Volume Shock"]`). |

**Scoring attributes:**

- **Volume Shock** (10–50 pts) – Unusual trading activity in the last 24h vs 7-day baseline.
- **Breakout** (30 pts) – Midpoint moved >10% in the last 24h.
- **Spread Anomaly** (20 pts) – Current spread is 2x the 48h average (possible liquidity withdrawal).
- **Information Drift** (25 pts) – Last 20 midpoint moves are ≥80% in the same direction.
- **Ghost Awakens** (40 pts) – Low liquidity (<$2K) but recent trade with >5% price move; bypasses min liquidity filter.

**Hard filters applied:** Domain exclusions (sports / Middle East conflict, unless `--no-domain-exclusions`); then status = active, liquidity ≥ $500 (or Ghost Awakens), midpoint between 0.03 and 0.97.

## Dependencies

Install before first use:

```bash
pip install -e .
```

Or: `pip install -r requirements.txt` (same deps as `pyproject.toml`).

Requires: `pandas`, `sqlalchemy`. The database must exist and be populated by the market-scraper scanner (see the polymarket-scraper skill: **`poly-scan`**).

## Example Workflow

1. Ensure the Polymarket database is up to date (run `poly-scan scan` from market-scraper, or use its background poll).
2. Run: `market-ranker --limit 90`
3. Use the returned `market_id` values with `poly-scan get_market <market_id>` to fetch full details for deep research.
