# Fundamental Data Layer — Inspired by virattt/dexter

## Context

Our insider signal pipeline answers **"who is buying and how much?"** but stops there. A **post-signal validation layer** answers **"why are they buying?"** and **"is the stock actually undervalued?"** — which could improve the 50% win rate by filtering out clusters where fundamentals don't support the insider thesis.

Source of inspiration: `https://github.com/virattt/dexter/tree/main/src/tools/finance`

---

## To-Do List

### 1. Fundamental data fetcher
- [ ] Create `src/data/fundamentals.py` — Python wrapper around Financial Datasets API endpoints for balance sheets, income statements, cash flow
- [ ] Reuse existing `FINANCIAL_DATASETS_API_KEY` env var and `src/config.py` patterns
- [ ] Cache responses in a `company_fundamentals` DB table (keyed by ticker + period)

### 2. Valuation metrics tool
- [ ] Create `src/data/valuation_metrics.py` — pull P/E, P/B, EV/EBITDA, debt-to-equity, margins
- [ ] Compute a simple `valuation_score` (0-100) indicating undervaluation vs overvaluation
- [ ] Store in `valuation_snapshots` table (point-in-time, keyed by ticker + date)

### 3. Earnings estimates tool
- [ ] Fetch analyst consensus estimates (EPS, revenue) from Financial Datasets API
- [ ] Flag estimate revision direction (up/down/flat) at time of insider cluster

### 4. News/catalyst filter
- [ ] Fetch recent news around cluster detection date
- [ ] Flag clusters near known public catalysts (M&A rumors, FDA, earnings) vs. quiet-period buys
- [ ] Goal: distinguish asymmetric-info buys from momentum-chasing

### 5. SEC filing context reader
- [ ] Pull the actual Form 4 filing footnotes and related 8-K/10-Q filings
- [ ] Extract context clues (stock option exercises vs. open-market buys, 10b5-1 plan mentions)

### 6. Fundamental screen pipeline stage
- [ ] Create `src/analytics/fundamental_screen.py` — runs after cluster detection, before final ranking
- [ ] Combine valuation_score + estimate_direction + catalyst_flag into a `fundamental_score`
- [ ] Add `fundamental_score` column to enriched signals export

### 7. Backtest the filter
- [ ] Re-run backtest with fundamental_score as an additional filter/factor
- [ ] Quintile analysis: do fundamentally-supported insider clusters outperform?
- [ ] Compare filtered win rate vs. baseline 50%

### 8. Agent tool integration
- [ ] Expose fundamental tools to the research agent team (data-analyst, strategy-lead)
- [ ] Let agents use fundamental data in factor discovery experiments

---

## Out of Scope

- Dexter's TypeScript agent loop (we have our own Python agent system)
- Dexter's insider_trades.ts (our cluster detection is far more sophisticated)
- DCF modeling (premature — validate simpler metrics first)
