# CLAUDE.md

## Project Overview

Research-focused insider signal analysis. Reuses the hydrated `insider_data` PostgreSQL database from `get-insider-db` but provides a clean codebase for new research directions.

**Key finding:** $/insider (value_per_insider) is the best ranking metric. Conviction score was anti-predictive. Smaller officer-level buys outperform large fund purchases.

## Commands

```bash
# Install dependencies
uv pip install -r requirements.txt

# Daily screener — clusters ranked by $/insider with historical win rates
python scripts/dashboard.py --days-back 30 --print

# Scan clusters — detect, score, filter, export JSON
python scripts/scan_clusters.py --limit 50 --print

# Backtest — 5-year strategy analysis with multiple entry policies
python scripts/backtest_cluster_strategy.py
```

## Environment Variables

```bash
DATABASE_URL=postgresql://user:pass@localhost:5432/insider_data  # pragma: allowlist secret
FINANCIAL_DATASETS_API_KEY=<key>           # for price enrichment
```

## Architecture

**Data flow:** Shared DB → Detect clusters (sliding window) → Score conviction → Export JSON → Enrich with prices → Backtest

**Core modules:**
- `src/scoring_config/scoring_weights.py` — Single source of truth for all tunable weights/thresholds
- `src/cluster_scoring.py` — Composite conviction scoring (0-100 scale)
- `src/insider_roles.py` — Role-based weighting (CFO=4, COO/VP=3, CEO=2, Director=1)
- `src/insider_classification.py` — Entity type detection (person vs fund_like)
- `src/analytics/cluster_buys.py` — Main cluster detection engine
- `src/analytics/window_detection.py` — Sliding window algorithm
- `src/analytics/historical_rates.py` — Win rate computation from backtest JSONs
- `src/services/cluster_detection_fast.py` — Fast SQL cluster detection

**Conviction scoring formula:**
```
raw_score = w_role * role_score + w_people * people_count + w_value * log10(total_value + 1)
          - w_fund * fund_ratio + w_percent_change * avg_percent_change
          + w_days_to_file * avg_days_to_file + w_sale_to_purchase_ratio * avg_sale_to_purchase_ratio

final_score = 100 * (1 - exp(-raw_score / saturation_k))
```

**Key thresholds** (from `ClusterThresholds`):
- `window_days`: 10, `min_unique_insiders`: 3, `min_cluster_score`: 60
- `max_fund_ratio`: 0.25, `lookback_days_for_features`: 120

## Database Schema (shared with get-insider-db)

**Primary tables:** `form345_submission`, `form345_reportingowner`, `form345_nonderiv_trans`, `form345_deriv_trans`, `insider_entities`, `insider_trades`, `cluster_events`, `cluster_event_members`, `market_prices`, `market_fundamentals`

**Key views:** `insider_buy_signals` (clean open-market 'P' transactions), `insider_trades_with_title` (derived officer titles)

## Backtest Results

- 5 years (2021-2025), 4,143 enriched signals, 50% overall win rate at 90d
- vpi_under_50k: 56% win rate (best), vpi_50k_200k: 54%, vpi_over_200k: 46% (worst)

## Sector Filtering

- `sector_lookup` table: 8,982 rows with SIC codes from SEC EDGAR
- Blocklist in `src/scoring_config/sector_blocklist.py` — 13 categories
- Dashboard filters blocked sectors + no-SIC issuers by default; `--no-sector-filter` to disable
