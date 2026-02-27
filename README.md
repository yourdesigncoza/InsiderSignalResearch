# InsiderSignalResearch

> **Status: SHELVED** — After extensive research across 4,143 signals (2021-2025), 12+ strategy variants, and 3 research sprints, the conclusion is that SEC insider trading signals lack sufficient edge to build a reliable investment strategy. The best strategy achieved a 50% win rate — essentially a coin flip on individual trades, with returns driven by portfolio construction (position concentration, stop losses) rather than signal quality. This codebase is preserved as a research archive.

## Post-Mortem

### What We Built
A full research pipeline: SEC Form 3/4/5 data ingestion, cluster buy detection (sliding window + SQL fast-path), insider classification (rule-based + AI fallback), role-weighted conviction scoring, factor analysis, portfolio simulation with daily stop-loss support, and an agent-driven research sprint framework.

### What We Found

**The signal is weak.** The best predictive factor — value per insider (VPI) — produced a monotonic but modest spread: 56% win rate in the best quintile vs 39% in the worst. That 17pp spread sounds good, but 56% is barely above chance. Every other factor added marginal lift at best:

| Factor | Best Bucket WR | Worst Bucket WR | Spread |
|--------|---------------|-----------------|--------|
| value_per_insider | 56.0% (Q1) | 39.1% (Q5) | 17pp |
| trades_per_insider | 51.9% (<2.5) | 41.1% (>2.5) | 11pp |
| officer_present | 49.8% (yes) | 45.5% (no) | 4pp |

**Portfolio construction did the heavy lifting.** The single biggest return lever was position count — cutting from 20 to 10 positions produced a 5x return improvement with identical signals and win rate. That's a concentration bet, not an edge.

**Take profit always hurt OOS.** Every take-profit level tested degraded out-of-sample returns — a classic overfitting signature. The signal doesn't produce clean, predictable winners.

**Stop losses masked the problem.** Tighter stop losses (10%) boosted returns by cutting losers fast, but crushed win rate to 40%. Looser stops (20%+) preserved win rate but reduced returns. No stop-loss setting could create alpha — only redistribute it.

### Best Strategy Achieved (officer_conviction_20)

| Metric | In-Sample (2021-23) | Out-of-Sample (2024-25) |
|--------|---------------------|-------------------------|
| Return | +37.1% | +113.2% |
| Win Rate | 49.4% | 50.0% |
| Max Drawdown | 29.0% | 18.3% |
| Trades | 166 | 118 |

Filters: VPI < $75K, officer required, trades_per_insider < 2.5, sector blocklist. Exit: 90d hold, 20% stop loss, no take profit. Sizing: 10 equal-weight positions (~$10K each), 1-day entry delay.

**Year-by-year:** +20.4%, -1.4%, +15.4%, +44.3%, +47.8% (4/5 years profitable).

The OOS outperformance (+113% vs +37% IS) is suspicious — likely driven by the strong 2024-25 bull market rather than signal quality.

### Why It's Not Enough

1. **50% win rate** — You need conviction to hold through losers. A coin flip doesn't provide that.
2. **Returns are fragile** — Small parameter changes (SL 10% vs 15% vs 20%) produce wildly different outcomes. A robust strategy should be parameter-stable.
3. **Concentration risk** — 10 positions at $10K each means one bad trade costs ~2% of portfolio. The math only works if you're willing to accept that variance.
4. **3-checkpoint price interpolation** — Stop losses used interpolated prices at 30/60/90 day marks, not daily prices. Real execution would differ.
5. **No take profit works** — Letting winners run indefinitely is uncomfortable for real trading and suggests the upside is from outliers, not consistent alpha.

### Research Sprints Summary

**Sprint 1** (Phase 5 — initial simulation): Tested 6 hypotheses on full dataset without IS/OOS split. Found VPI and officer presence as top factors. Identified position concentration as key lever.

**Sprint 2** (IS/OOS with exit optimization): Proper train/test split. Grid-searched 64 exit rule combinations (8 SL x 8 TP). Produced v1 strategy `deliberate_sl10` (+19.5% IS, +20.7% OOS). Discovered take profit always hurts OOS.

**Sprint 3** (officer_conviction_20): Removed price filter, added officer requirement, cut positions from 20 to 10, loosened SL to 20%. Produced v2 with 5x OOS improvement — but at the cost of higher drawdown and still-mediocre win rate.

### Strategies Tested

| Strategy | IS Ret | OOS Ret | OOS WR | OOS MaxDD | Verdict |
|----------|--------|---------|--------|-----------|---------|
| baseline (no filters) | -76.5% | +714.7% | 52.3% | 44.1% | Unusable — extreme DD |
| vpi_simple (VPI<75K) | -4.9% | +64.4% | 49.5% | 14.3% | Weak IS |
| goldilocks (VPI<75K, price 5-44) | +2.2% | +12.7% | 50.5% | 14.4% | Too conservative |
| goldilocks_plus (+3 insiders) | +3.0% | +5.3% | 48.5% | 7.3% | Over-filtered |
| bank_inclusive (unblock banks) | +73.8% | +53.5% | 61.2% | 12.4% | Best WR, but niche |
| small_lot_goldilocks | +40.4% | +34.5% | 61.1% | 7.0% | Solid but low return |
| diversified_quality | +41.2% | +34.6% | 61.3% | 7.0% | Similar to above |
| multi_insider_conviction | +16.1% | +20.4% | 55.4% | 3.5% | Lowest DD, low return |
| deliberate_sl10 (v1) | +19.5% | +20.7% | 43.4% | 10.2% | Stable but modest |
| **officer_conviction_20 (v2)** | **+37.1%** | **+113.2%** | **50.0%** | **18.3%** | **Best overall** |

### Lessons Learned

- **Conviction score was anti-predictive** — the original composite scoring formula (exponential saturation, role weights) didn't help. Raw VPI was better.
- **Smaller officer buys outperform large fund purchases** — counterintuitive but consistent across all tests.
- **Agent-driven research sprints work well** — the strategy-lead/data-analyst/backtester/critic framework produced systematic, reproducible research.
- **IS/OOS discipline matters** — Sprint 1 without proper splits gave misleading results. Sprint 2+ with strict splits told the real story.

---

## Architecture

**Data flow:** Shared DB (`insider_buy_signals` view) -> Detect clusters (sliding window) -> Score conviction -> Export JSON -> Enrich with prices -> Backtest

### Two Cluster Detection Paths

1. **Full pipeline** (`src/analytics/cluster_buys.py`): Python-side sliding window, per-insider classification, role scoring, feature engineering, composite scoring. Used by `scan_clusters.py`.
2. **Fast SQL path** (`src/services/cluster_detection_fast.py`): Single SQL query with self-join. Skips classification/scoring. Used by `dashboard.py`.

### Research Module (`src/research/`)

- `strategy.py` — `Strategy` dataclass (combines `SignalFilter`, `PositionSizing`, `ExitRules`)
- `data_explorer.py` — `load_enriched_signals()`, `load_in_sample_signals()`, `split_is_oos()`, `compute_factor_stats()`
- `portfolio_simulator.py` — `run_simulation()`, `run_yearly_breakdown()`, `compare_strategies()`
- `daily_simulator.py` — Day-by-day sim with stop-loss support (falls back to 3-checkpoint interpolation)
- `experiment_tracker.py` — JSON-based experiment logging and leaderboard

### Agent Definitions (`.claude/agents/`)

- `strategy-lead` — Orchestrator: sets hypotheses, coordinates team, writes investment plan
- `data-analyst` — Pattern finder: factor-return correlations, quintile analysis
- `backtester` — Simulator: runs Strategy objects through portfolio simulation
- `critic` — Devil's advocate: overfitting checks, OOS validation, stress tests
- `exit-optimizer` — Grid-search agent for exit rule combinations

## Database (shared with get-insider-db)

**Key view:** `insider_buy_signals` — clean open-market purchase ('P') transactions.

**Tables:** `form345_submission`, `form345_reportingowner`, `form345_nonderiv_trans`, `insider_entities` (classification cache), `cluster_events`/`cluster_event_members`, `market_prices` (676K rows, 2,176 tickers), `sector_lookup`, `issuer_cik_ticker_map`

## Setup

```bash
uv venv
uv pip install -r requirements.txt
cp .env.example .env  # Configure DATABASE_URL
```

## Usage

```bash
# Daily screener
python scripts/dashboard.py --days-back 30 --print

# Cluster scanner
python scripts/scan_clusters.py --limit 50 --print

# Backtesting
python scripts/backtest_cluster_strategy.py \
  --start-filing-date 2021-01-01 --end-filing-date 2025-12-31 \
  --horizons 30,60,90 --entry-delay-days 0,1,2,5

# Tests
python -m pytest
```

## Key Files

| File | Purpose |
|------|---------|
| `exports/research/investment_plan.md` | Full strategy spec for officer_conviction_20 |
| `exports/research/experiments.json` | All experiment results (12+ strategies) |
| `exports/backtest/backtest_*_enriched.json` | Yearly enriched backtest data (2021-2025) |
| `scripts/run_research_sprint.md` | Launch instructions for agent research sprints |
