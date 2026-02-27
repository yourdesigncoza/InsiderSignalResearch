# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Research-focused insider signal analysis. Reuses the hydrated `insider_data` PostgreSQL database from `get-insider-db` but provides a clean codebase for new research directions.

**Key finding:** $/insider (value_per_insider) is the best ranking metric. Conviction score was anti-predictive. Smaller officer-level buys outperform large fund purchases.

## Commands

```bash
# Install dependencies (Python 3.13, uv-managed)
uv pip install -r requirements.txt

# Daily screener — clusters ranked by $/insider with historical win rates
python scripts/dashboard.py --days-back 30
python scripts/dashboard.py --days-back 30 --json --links --no-sector-filter

# Scan clusters — detect, score, filter, export JSON to exports/cluster_runs/
python scripts/scan_clusters.py --limit 50 --print
python scripts/scan_clusters.py --deduplicate --min-cluster-score 60 --print

# Backtest — strategy analysis with configurable horizons and entry delays
python scripts/backtest_cluster_strategy.py \
  --start-filing-date 2021-01-01 --end-filing-date 2025-12-31 \
  --horizons 30,60,90 --entry-delay-days 0,1,2,5

# Tests
pytest
pytest tests/test_specific.py::test_function -v
```

## Environment Variables

```bash
DATABASE_URL=postgresql://user:pass@localhost:5432/insider_data  # pragma: allowlist secret
FINANCIAL_DATASETS_API_KEY=<key>           # for price enrichment
ANTHROPIC_API_KEY=<key>                    # for AI insider classification (optional, falls back to rules)
```

## Architecture

**Data flow:** Shared DB (`insider_buy_signals` view) -> Detect clusters (sliding window) -> Score conviction -> Export JSON -> Enrich with prices -> Backtest

### Two cluster detection paths

1. **Full pipeline** (`src/analytics/cluster_buys.py`): Python-side sliding window via `window_detection.py`, per-insider classification, role scoring, feature engineering, composite scoring. Used by `scan_clusters.py`.
2. **Fast SQL path** (`src/services/cluster_detection_fast.py`): Single SQL query with self-join approach. Skips classification/scoring for speed. Used by `dashboard.py`.

### Scoring pipeline (full path only)

For each issuer's transactions in the lookback window:
1. **Classify insiders** — rule-based (name token matching for fund detection), AI fallback via Claude Haiku when confidence < threshold. Results cached in `insider_entities` table.
2. **Compute role weights** — `insider_roles.py` maps officer titles to conviction weights (CFO=4 > VP=3 > CEO=2 > Director=1)
3. **Feature engineering** — `days_to_file`, `sale_to_purchase_ratio`, `percent_change` per insider
4. **Composite score** — `cluster_scoring.py`: exponential saturation formula, 0-100 scale
5. **Post-filters** — sector blocklist, fund ratio cap, deduplication

### Key config dataclasses (all in `src/scoring_config/scoring_weights.py`)

- `RoleWeights` — title-to-conviction-weight mapping
- `ClusterScoringWeights` — formula weights + saturation constant
- `ClusterThresholds` — detection window, min insiders, min values, scoring filters

Singletons: `ROLE_WEIGHTS`, `SCORING_WEIGHTS`, `CLUSTER_THRESHOLDS`

### Sector filtering

- `sector_lookup` table: SIC codes from SEC EDGAR
- `src/scoring_config/sector_blocklist.py` — 13 blocked categories with SIC ranges
- Dashboard: blocks + hides no-SIC issuers; `--no-sector-filter` to disable
- Scan: permissive unknown policy (no sector data = pass through)

## Database (shared with get-insider-db)

All DB access via SQLAlchemy engine from `src/config.get_engine()` (singleton, lru_cached).

**Critical view:** `insider_buy_signals` — clean open-market purchase ('P') transactions with ticker, CIK, insider info, shares, total_value. Both detection paths start here.

**Other key tables:** `form345_submission`, `form345_reportingowner`, `form345_nonderiv_trans`, `insider_entities` (classification cache), `cluster_events`/`cluster_event_members` (persisted events), `market_prices` (EOD close for backtesting), `sector_lookup`, `issuer_cik_ticker_map`

## Exports

- `exports/backtest/backtest_YYYY_enriched.json` — yearly enriched backtest data (tracked in git), consumed by `historical_rates.py` for win rate context
- `exports/cluster_runs/` — scan output JSONs (gitignored)

## Backtest Results

- 5 years (2021-2025), 4,143 enriched signals, 50% overall win rate at 90d
- vpi_under_50k: 56% win rate (best), vpi_50k_200k: 54%, vpi_over_200k: 46% (worst)

## Research Module (`src/research/`)

Strategy discovery infrastructure for agent-driven experiments.

- `strategy.py` — `Strategy` dataclass (combines `SignalFilter`, `PositionSizing`, `ExitRules`). Serializable via `to_dict()`/`from_dict()`
- `data_explorer.py` — `load_enriched_signals()` loads all 4,143 signals. `load_in_sample_signals()` loads IS-only (2021-2023, ~2,505 signals) — agents MUST use this for factor discovery. `split_is_oos()` splits full dataset into (IS, OOS) tuple. `compute_factor_stats()` for quintile analysis. `cross_tabulate()` for 2D factor interaction
- `portfolio_simulator.py` — `run_simulation(strategy, signals, capital)` → `SimulationResult`. `run_yearly_breakdown()` for per-year analysis. `compare_strategies()` for head-to-head
- `experiment_tracker.py` — `log_experiment()` appends to `exports/research/experiments.json`. `get_best_experiments()` for leaderboard

### Agent Definitions (`.claude/agents/`)

- `strategy-lead.md` — Orchestrator: sets hypotheses, coordinates team, writes final investment plan
- `data-analyst.md` — Pattern finder: factor-return correlations, quintile analysis
- `backtester.md` — Simulator: runs Strategy objects through portfolio simulation
- `critic.md` — Devil's advocate: overfitting checks, OOS validation, stress tests

### Research Sprint

See `scripts/run_research_sprint.md` for launch instructions. Output: `exports/research/investment_plan.md`

## Conventions

- Scripts use `sys.path.insert(0, ROOT)` for direct execution without package install
- `conftest.py` ensures project root on sys.path for pytest
- All imports use `from src.xxx` pattern
- Structured logging via `structlog` (`src/logging_config.py`)
- Pydantic for LLM response schemas (`src/llm/schemas.py`)
