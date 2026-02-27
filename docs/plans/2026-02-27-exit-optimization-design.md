# Exit Optimization Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add daily-price-resolution stop loss, take profit, and trailing stop simulation to improve the Small-Lot Goldilocks strategy returns.

**Architecture:** Fetch daily prices from Financial Datasets API into `market_prices` table. Build a day-by-day simulator that walks price series and checks exit triggers. Create an exit-optimizer agent that grid-searches exit rule combos on IS data and validates on OOS.

**Tech Stack:** Python 3.13, SQLAlchemy, requests, yfinance (fallback), pandas, existing research module

---

### Task 1: Add trailing stop fields to ExitRules

**Files:**
- Modify: `src/research/strategy.py:119-124`
- Test: `tests/test_strategy.py` (create)

**Step 1: Write failing test**

```python
# tests/test_strategy.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.research.strategy import ExitRules, Strategy


def test_exit_rules_trailing_stop_fields():
    er = ExitRules(
        hold_days=90,
        stop_loss_pct=10.0,
        take_profit_pct=25.0,
        trailing_stop_pct=8.0,
        trailing_stop_activation_pct=5.0,
    )
    assert er.trailing_stop_pct == 8.0
    assert er.trailing_stop_activation_pct == 5.0


def test_exit_rules_defaults_none():
    er = ExitRules()
    assert er.trailing_stop_pct is None
    assert er.trailing_stop_activation_pct is None


def test_strategy_roundtrip_with_trailing():
    s = Strategy(
        name="test",
        exit_rules=ExitRules(hold_days=60, trailing_stop_pct=10.0, trailing_stop_activation_pct=5.0),
    )
    d = s.to_dict()
    s2 = Strategy.from_dict(d)
    assert s2.exit_rules.trailing_stop_pct == 10.0
    assert s2.exit_rules.trailing_stop_activation_pct == 5.0
```

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_strategy.py -v`
Expected: FAIL — `unexpected keyword argument 'trailing_stop_pct'`

**Step 3: Implement — add fields to ExitRules**

In `src/research/strategy.py`, add to `ExitRules` dataclass (after line 124):

```python
@dataclass
class ExitRules:
    """When to exit positions."""
    hold_days: int = 90
    stop_loss_pct: Optional[float] = None       # e.g. 15.0 means exit at -15%
    take_profit_pct: Optional[float] = None      # e.g. 30.0 means exit at +30%
    trailing_stop_pct: Optional[float] = None    # e.g. 10.0 means trail 10% from peak
    trailing_stop_activation_pct: Optional[float] = None  # e.g. 5.0 means activate after +5%
```

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_strategy.py -v`
Expected: 3 passed

**Step 5: Commit**

```bash
git add src/research/strategy.py tests/test_strategy.py
git commit -m "feat: add trailing stop fields to ExitRules dataclass"
```

---

### Task 2: Build daily price fetcher service

**Files:**
- Create: `src/services/price_fetcher.py`
- Test: `tests/test_price_fetcher.py`

**Step 1: Write failing test**

```python
# tests/test_price_fetcher.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import patch, MagicMock
from datetime import date

from src.services.price_fetcher import (
    fetch_daily_prices_for_ticker,
    get_cached_prices,
    compute_fetch_ranges,
)


def test_compute_fetch_ranges_no_cache():
    """When no cached prices, returns full range."""
    cached_dates = set()
    ranges = compute_fetch_ranges(
        start=date(2021, 1, 4),
        end=date(2021, 4, 4),
        cached_dates=cached_dates,
    )
    assert len(ranges) == 1
    assert ranges[0] == (date(2021, 1, 4), date(2021, 4, 4))


def test_compute_fetch_ranges_full_cache():
    """When all dates cached, returns empty list."""
    # Generate weekday dates for 3 months
    from datetime import timedelta
    start = date(2021, 1, 4)
    end = date(2021, 4, 4)
    cached = set()
    d = start
    while d <= end:
        if d.weekday() < 5:  # weekdays
            cached.add(d)
        d += timedelta(days=1)
    ranges = compute_fetch_ranges(start, end, cached)
    assert ranges == []


def test_compute_fetch_ranges_partial_gap():
    """When gap in middle, returns the gap range."""
    from datetime import timedelta
    start = date(2021, 1, 4)
    end = date(2021, 3, 31)
    cached = set()
    d = start
    while d <= end:
        if d.weekday() < 5:
            # Skip Feb entirely
            if not (d.month == 2):
                cached.add(d)
        d += timedelta(days=1)
    ranges = compute_fetch_ranges(start, end, cached)
    # Should have a range covering the Feb gap
    assert len(ranges) >= 1
    assert any(r[0].month <= 2 and r[1].month >= 2 for r in ranges)
```

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_price_fetcher.py -v`
Expected: FAIL — `cannot import name 'fetch_daily_prices_for_ticker'`

**Step 3: Implement price fetcher service**

```python
# src/services/price_fetcher.py
"""
Daily price fetcher for research backtesting.

Fetches daily close prices from Financial Datasets API (primary)
with YFinance fallback. Caches in market_prices table.
"""

from __future__ import annotations

import os
import time
from datetime import date, datetime, timedelta
from typing import Optional

import requests
import yfinance as yf
from sqlalchemy import text

from src.config import get_engine
from src.logging_config import get_logger

logger = get_logger(__name__)

FINANCIAL_DATASETS_API_KEY = os.getenv("FINANCIAL_DATASETS_API_KEY")
RATE_LIMIT_SECONDS = float(os.getenv("RATE_LIMIT_SECONDS", "0.5"))
_last_request_time = 0.0


def _rate_limit():
    global _last_request_time
    elapsed = time.time() - _last_request_time
    if elapsed < RATE_LIMIT_SECONDS:
        time.sleep(RATE_LIMIT_SECONDS - elapsed)
    _last_request_time = time.time()


def get_cached_prices(
    ticker: str,
    start: date,
    end: date,
) -> dict[date, float]:
    """Load cached daily prices from market_prices table. Returns {date: close_price}."""
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT price_date, close_price
                FROM market_prices
                WHERE ticker = :ticker
                  AND price_date BETWEEN :start AND :end
                ORDER BY price_date
            """),
            {"ticker": ticker, "start": start, "end": end},
        ).fetchall()
    return {row[0]: float(row[1]) for row in rows if row[1] is not None}


def compute_fetch_ranges(
    start: date,
    end: date,
    cached_dates: set[date],
    min_gap_days: int = 5,
) -> list[tuple[date, date]]:
    """
    Determine date ranges that need fetching.

    Walks weekdays from start to end. If >= min_gap_days consecutive
    weekdays are missing from cached_dates, that's a fetch range.
    Returns list of (gap_start, gap_end) tuples.
    """
    # Count expected trading days (weekdays)
    expected = set()
    d = start
    while d <= end:
        if d.weekday() < 5:
            expected.add(d)
        d += timedelta(days=1)

    missing = sorted(expected - cached_dates)
    if not missing:
        return []

    # Merge consecutive missing days into ranges
    ranges = []
    range_start = missing[0]
    prev = missing[0]
    for d in missing[1:]:
        # Allow small weekend gaps (up to 4 days between consecutive weekdays)
        if (d - prev).days > 4:
            ranges.append((range_start, prev))
            range_start = d
        prev = d
    ranges.append((range_start, prev))

    # Filter out tiny gaps that are likely holidays
    return [(s, e) for s, e in ranges if (e - s).days >= min_gap_days or len([
        dd for dd in missing if s <= dd <= e
    ]) >= min_gap_days]


def _fetch_from_api(
    ticker: str,
    start: date,
    end: date,
) -> list[dict]:
    """Fetch daily prices from Financial Datasets API."""
    if not FINANCIAL_DATASETS_API_KEY:
        return []

    _rate_limit()
    url = "https://api.financialdatasets.ai/prices/"
    params = {
        "ticker": ticker,
        "interval": "day",
        "interval_multiplier": 1,
        "start_date": start.strftime("%Y-%m-%d"),
        "end_date": end.strftime("%Y-%m-%d"),
    }
    headers = {"X-API-Key": FINANCIAL_DATASETS_API_KEY}

    try:
        resp = requests.get(url, params=params, headers=headers, timeout=30)
        resp.raise_for_status()
        data = resp.json()
        prices = []
        for item in data.get("prices", []):
            d_str = item["time"][:10]
            close = item.get("close")
            if close is not None:
                prices.append({
                    "date": datetime.strptime(d_str, "%Y-%m-%d").date(),
                    "close": float(close),
                })
        return prices
    except (requests.RequestException, KeyError, ValueError) as e:
        logger.warning("api_fetch_failed", ticker=ticker, error=str(e))
        return []


def _fetch_from_yfinance(
    ticker: str,
    start: date,
    end: date,
) -> list[dict]:
    """Fetch daily prices from YFinance as fallback."""
    try:
        stock = yf.Ticker(ticker)
        hist = stock.history(
            start=start.isoformat(),
            end=(end + timedelta(days=1)).isoformat(),
            auto_adjust=True,
            repair=True,
        )
        if hist.empty:
            return []
        prices = []
        for idx, row in hist.iterrows():
            d = idx.date() if hasattr(idx, "date") else idx
            prices.append({"date": d, "close": float(row["Close"])})
        return prices
    except Exception as e:
        logger.warning("yfinance_fetch_failed", ticker=ticker, error=str(e))
        return []


def _save_prices(ticker: str, issuer_cik: str, prices: list[dict]) -> int:
    """Save prices to market_prices table. Returns count saved."""
    if not prices:
        return 0
    engine = get_engine()
    saved = 0
    with engine.begin() as conn:
        for p in prices:
            try:
                conn.execute(
                    text("""
                        INSERT INTO market_prices (issuer_cik, ticker, price_date, close_price)
                        VALUES (:cik, :ticker, :date, :price)
                        ON CONFLICT (issuer_cik, price_date) DO NOTHING
                    """),
                    {"cik": issuer_cik, "ticker": ticker, "date": p["date"], "price": p["close"]},
                )
                saved += 1
            except Exception:
                pass
    return saved


def fetch_daily_prices_for_ticker(
    ticker: str,
    issuer_cik: str,
    start: date,
    end: date,
) -> dict[date, float]:
    """
    Fetch daily prices for a ticker, using cache + API + fallback.

    Returns {date: close_price} dict covering start to end.
    """
    cached = get_cached_prices(ticker, start, end)
    ranges = compute_fetch_ranges(start, end, set(cached.keys()))

    if not ranges:
        return cached

    for range_start, range_end in ranges:
        # Try Financial Datasets API first
        prices = _fetch_from_api(ticker, range_start, range_end)
        if not prices:
            # Fallback to YFinance
            prices = _fetch_from_yfinance(ticker, range_start, range_end)

        if prices:
            _save_prices(ticker, issuer_cik, prices)
            for p in prices:
                cached[p["date"]] = p["close"]

    return cached
```

**Step 4: Run test to verify it passes**

Run: `pytest tests/test_price_fetcher.py -v`
Expected: 3 passed (tests only exercise `compute_fetch_ranges`, no DB needed)

**Step 5: Commit**

```bash
git add src/services/price_fetcher.py tests/test_price_fetcher.py
git commit -m "feat: add daily price fetcher service with API + YFinance fallback"
```

---

### Task 3: Build fetch_daily_prices script

**Files:**
- Create: `scripts/fetch_daily_prices.py`

**Step 1: Write the script**

```python
#!/usr/bin/env python
"""
Fetch daily prices for all enriched signal tickers.

Loads all enriched backtest signals, determines the date ranges needed
(entry_date to entry_date + 90 days), and fetches daily close prices
from Financial Datasets API with YFinance fallback.

Usage:
    python scripts/fetch_daily_prices.py [--dry-run] [--limit N]
"""

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.data_explorer import load_enriched_signals
from src.services.cik_ticker_mapping import get_mapper
from src.services.price_fetcher import fetch_daily_prices_for_ticker, get_cached_prices
from src.logging_config import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)

CHECKPOINT_FILE = ROOT / "exports" / "research" / "fetch_checkpoint.json"


def _load_checkpoint() -> set[str]:
    if CHECKPOINT_FILE.exists():
        return set(json.loads(CHECKPOINT_FILE.read_text()))
    return set()


def _save_checkpoint(completed: set[str]):
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.write_text(json.dumps(sorted(completed)))


def main():
    p = argparse.ArgumentParser(description="Fetch daily prices for all signal tickers")
    p.add_argument("--dry-run", action="store_true", help="Show what would be fetched without fetching")
    p.add_argument("--limit", type=int, default=None, help="Limit number of tickers to fetch")
    p.add_argument("--hold-days", type=int, default=90, help="Days after entry to fetch (default 90)")
    p.add_argument("--reset", action="store_true", help="Reset checkpoint and refetch all")
    args = p.parse_args()

    df = load_enriched_signals()
    mapper = get_mapper()

    # Build per-ticker date ranges
    ticker_ranges: dict[str, tuple[date, date, str]] = {}  # ticker -> (min_start, max_end, cik)
    for _, row in df.iterrows():
        ticker = row.get("ticker")
        entry = row.get("entry_date")
        cik = str(row.get("issuer_cik", "")).zfill(10)
        if not ticker or not entry:
            continue
        if hasattr(entry, "date"):
            entry = entry.date()
        end = entry + timedelta(days=args.hold_days)

        if ticker in ticker_ranges:
            existing_start, existing_end, existing_cik = ticker_ranges[ticker]
            ticker_ranges[ticker] = (
                min(existing_start, entry),
                max(existing_end, end),
                existing_cik or cik,
            )
        else:
            ticker_ranges[ticker] = (entry, end, cik)

    print(f"Unique tickers to fetch: {len(ticker_ranges)}")

    # Load checkpoint
    completed = set() if args.reset else _load_checkpoint()
    remaining = {t: v for t, v in ticker_ranges.items() if t not in completed}
    print(f"Already completed: {len(completed)}, remaining: {len(remaining)}")

    if args.limit:
        remaining = dict(list(remaining.items())[:args.limit])
        print(f"Limited to: {len(remaining)} tickers")

    if args.dry_run:
        for ticker, (start, end, cik) in sorted(remaining.items()):
            cached = get_cached_prices(ticker, start, end)
            print(f"  {ticker}: {start} to {end} ({(end-start).days}d), {len(cached)} cached")
        return

    # Fetch
    success = 0
    errors = 0
    for i, (ticker, (start, end, cik)) in enumerate(sorted(remaining.items())):
        try:
            prices = fetch_daily_prices_for_ticker(ticker, cik, start, end)
            completed.add(ticker)
            success += 1
            if (i + 1) % 25 == 0:
                _save_checkpoint(completed)
                print(f"  [{i+1}/{len(remaining)}] checkpoint saved, {success} ok, {errors} errors")
        except Exception as e:
            errors += 1
            logger.warning("fetch_failed", ticker=ticker, error=str(e))

        if (i + 1) % 10 == 0:
            print(f"  [{i+1}/{len(remaining)}] {ticker}: {len(prices)} prices")

    _save_checkpoint(completed)
    print(f"\nDone: {success} tickers fetched, {errors} errors, {len(completed)} total completed")


if __name__ == "__main__":
    main()
```

**Step 2: Test with dry run**

Run: `python scripts/fetch_daily_prices.py --dry-run --limit 5`
Expected: Lists 5 tickers with date ranges and cached counts

**Step 3: Commit**

```bash
git add scripts/fetch_daily_prices.py
git commit -m "feat: add daily price fetcher script with checkpoint/resume"
```

---

### Task 4: Build daily-resolution simulator

**Files:**
- Create: `src/research/daily_simulator.py`
- Test: `tests/test_daily_simulator.py`

**Step 1: Write failing tests**

```python
# tests/test_daily_simulator.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date
from unittest.mock import patch

from src.research.daily_simulator import (
    simulate_exit,
    ExitResult,
)
from src.research.strategy import ExitRules


def _make_prices(entry_price, daily_returns_pct):
    """Helper: build {date: price} from a list of daily return percentages."""
    prices = {}
    price = entry_price
    d = date(2021, 1, 4)  # Monday
    from datetime import timedelta
    for r in daily_returns_pct:
        price = price * (1 + r / 100)
        # Skip weekends
        while d.weekday() >= 5:
            d += timedelta(days=1)
        prices[d] = round(price, 4)
        d += timedelta(days=1)
    return prices


def test_stop_loss_triggers():
    """Stop loss at -10% triggers when price drops 12%."""
    # Day 1-5: flat, Day 6-10: drop to -12%
    returns = [0] * 5 + [-2.5] * 5  # ~12% drop
    prices = _make_prices(100.0, returns)
    er = ExitRules(hold_days=90, stop_loss_pct=10.0)
    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=er,
    )
    assert result.exit_reason == "stop_loss"
    assert result.hold_days < 90
    assert result.return_pct < 0


def test_take_profit_triggers():
    """Take profit at +20% triggers when price rises enough."""
    returns = [1.0] * 25  # ~28% gain over 25 days
    prices = _make_prices(100.0, returns)
    er = ExitRules(hold_days=90, take_profit_pct=20.0)
    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=er,
    )
    assert result.exit_reason == "take_profit"
    assert result.hold_days < 90
    assert result.return_pct >= 20.0


def test_trailing_stop_triggers():
    """Trailing stop: rises 15%, then drops 10% from peak."""
    # Rise 15% over 15 days, then drop 12% over 10 days
    returns = [1.0] * 15 + [-1.3] * 10
    prices = _make_prices(100.0, returns)
    er = ExitRules(
        hold_days=90,
        trailing_stop_pct=10.0,
        trailing_stop_activation_pct=5.0,
    )
    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=er,
    )
    assert result.exit_reason == "trailing_stop"
    assert result.hold_days < 90


def test_time_exit_when_no_triggers():
    """Exits at hold_days when no stop/TP/trailing triggers."""
    returns = [0.1] * 100  # slow drift up, ~10%
    prices = _make_prices(100.0, returns)
    er = ExitRules(hold_days=30)
    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=er,
    )
    assert result.exit_reason == "hold_period"
    assert result.hold_days <= 30


def test_no_prices_returns_none():
    """Returns None when no daily prices available."""
    er = ExitRules(hold_days=90)
    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices={},
        exit_rules=er,
    )
    assert result is None
```

**Step 2: Run test to verify it fails**

Run: `pytest tests/test_daily_simulator.py -v`
Expected: FAIL — `cannot import name 'simulate_exit'`

**Step 3: Implement daily simulator**

```python
# src/research/daily_simulator.py
"""
Daily-resolution portfolio simulator for exit optimization.

Walks daily price series and checks stop loss, take profit,
and trailing stop triggers at each close price.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import text

from src.config import get_engine
from src.research.strategy import Strategy, ExitRules
from src.research.portfolio_simulator import (
    Trade,
    PortfolioSnapshot,
    SimulationResult,
    _interpolate_return,
)


@dataclass
class ExitResult:
    """Result of simulating exit rules on a single position."""
    exit_price: float
    exit_date: date
    return_pct: float
    hold_days: int
    exit_reason: str  # "stop_loss" | "take_profit" | "trailing_stop" | "hold_period"


def _load_daily_prices(ticker: str, start: date, end: date) -> dict[date, float]:
    """Load daily prices from market_prices table."""
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT price_date, close_price
                FROM market_prices
                WHERE ticker = :ticker
                  AND price_date BETWEEN :start AND :end
                ORDER BY price_date
            """),
            {"ticker": ticker, "start": start, "end": end},
        ).fetchall()
    return {row[0]: float(row[1]) for row in rows if row[1] is not None}


def simulate_exit(
    entry_price: float,
    entry_date: date,
    daily_prices: dict[date, float],
    exit_rules: ExitRules,
) -> Optional[ExitResult]:
    """
    Simulate exit rules against daily price series.

    Walks each trading day from entry_date to entry_date + hold_days,
    checking triggers in priority order: stop_loss > trailing_stop > take_profit.

    Returns ExitResult or None if no prices available.
    """
    if not daily_prices or entry_price <= 0:
        return None

    end_date = entry_date + timedelta(days=exit_rules.hold_days)
    sorted_dates = sorted(d for d in daily_prices if entry_date <= d <= end_date)

    if not sorted_dates:
        return None

    peak_price = entry_price
    trailing_active = False

    for d in sorted_dates:
        price = daily_prices[d]
        days_held = (d - entry_date).days
        return_pct = ((price / entry_price) - 1) * 100

        # Update peak
        if price > peak_price:
            peak_price = price

        # Check stop loss
        if exit_rules.stop_loss_pct is not None:
            if return_pct <= -exit_rules.stop_loss_pct:
                return ExitResult(
                    exit_price=price,
                    exit_date=d,
                    return_pct=round(return_pct, 2),
                    hold_days=days_held,
                    exit_reason="stop_loss",
                )

        # Check trailing stop
        if exit_rules.trailing_stop_pct is not None:
            activation = exit_rules.trailing_stop_activation_pct or 0.0
            gain_from_entry = ((peak_price / entry_price) - 1) * 100
            if gain_from_entry >= activation:
                trailing_active = True
            if trailing_active:
                drop_from_peak = ((peak_price - price) / peak_price) * 100
                if drop_from_peak >= exit_rules.trailing_stop_pct:
                    return ExitResult(
                        exit_price=price,
                        exit_date=d,
                        return_pct=round(return_pct, 2),
                        hold_days=days_held,
                        exit_reason="trailing_stop",
                    )

        # Check take profit
        if exit_rules.take_profit_pct is not None:
            if return_pct >= exit_rules.take_profit_pct:
                return ExitResult(
                    exit_price=price,
                    exit_date=d,
                    return_pct=round(return_pct, 2),
                    hold_days=days_held,
                    exit_reason="take_profit",
                )

    # Time exit at last available price
    last_date = sorted_dates[-1]
    last_price = daily_prices[last_date]
    return ExitResult(
        exit_price=last_price,
        exit_date=last_date,
        return_pct=round(((last_price / entry_price) - 1) * 100, 2),
        hold_days=(last_date - entry_date).days,
        exit_reason="hold_period",
    )


def run_daily_simulation(
    strategy: Strategy,
    signals: list[dict],
    initial_capital: float = 100_000.0,
    preloaded_prices: Optional[dict[str, dict[date, float]]] = None,
) -> SimulationResult:
    """
    Run portfolio simulation using daily price resolution.

    Like run_simulation() but uses actual daily prices from market_prices
    for stop/TP/trailing stop checks. Falls back to 3-checkpoint logic
    if daily prices unavailable for a ticker.

    Args:
        strategy: Strategy with signal filter, sizing, and exit rules.
        signals: List of enriched signal dicts.
        initial_capital: Starting cash.
        preloaded_prices: Optional {ticker: {date: price}} to avoid DB queries.
    """
    sf = strategy.signal_filter
    ps = strategy.position_sizing
    er = strategy.exit_rules

    sorted_signals = sorted(signals, key=lambda s: s.get("entry_date", ""))

    cash = initial_capital
    open_positions: list[dict] = []
    completed_trades: list[Trade] = []
    equity_curve: list[PortfolioSnapshot] = []
    peak_value = initial_capital

    stats = {"seen": 0, "accepted": 0, "skipped_no_cash": 0}

    for signal in sorted_signals:
        entry_date = signal.get("entry_date", "")
        if not entry_date:
            continue

        stats["seen"] += 1

        if not sf.accepts(signal):
            continue

        entry_price = signal.get("price_at_entry", 0)
        if not entry_price or entry_price <= 0:
            continue

        # Convert entry_date
        if hasattr(entry_date, "date"):
            ed = entry_date.date()
        elif isinstance(entry_date, str):
            from datetime import datetime
            try:
                ed = datetime.strptime(entry_date[:10], "%Y-%m-%d").date()
            except ValueError:
                continue
        elif isinstance(entry_date, date):
            ed = entry_date
        else:
            continue

        # Get daily prices
        ticker = signal.get("ticker", "")
        if preloaded_prices and ticker in preloaded_prices:
            daily_prices = preloaded_prices[ticker]
        else:
            try:
                daily_prices = _load_daily_prices(
                    ticker, ed, ed + timedelta(days=er.hold_days)
                )
            except Exception:
                daily_prices = {}

        # Try daily simulation
        exit_result = simulate_exit(entry_price, ed, daily_prices, er) if daily_prices else None

        # Fallback to 3-checkpoint interpolation
        if exit_result is None:
            test_return = _interpolate_return(signal, er.hold_days)
            if test_return is None:
                continue
            exit_result = ExitResult(
                exit_price=entry_price * (1 + test_return / 100),
                exit_date=ed + timedelta(days=er.hold_days),
                return_pct=round(test_return, 2),
                hold_days=er.hold_days,
                exit_reason="hold_period_fallback",
            )

        # Position sizing
        portfolio_value = cash + sum(p["allocated"] for p in open_positions)
        allocation = ps.compute_allocation(portfolio_value, signal, len(open_positions))
        if allocation <= 0:
            continue
        if allocation > cash:
            stats["skipped_no_cash"] += 1
            continue

        stats["accepted"] += 1

        shares = allocation / entry_price
        proceeds = shares * exit_result.exit_price
        cash -= allocation
        cash += proceeds

        trade = Trade(
            ticker=ticker,
            entry_date=str(ed),
            exit_date=str(exit_result.exit_date),
            entry_price=round(entry_price, 2),
            exit_price=round(exit_result.exit_price, 2),
            shares=round(shares, 2),
            cost_basis=round(allocation, 2),
            proceeds=round(proceeds, 2),
            return_pct=exit_result.return_pct,
            hold_days=exit_result.hold_days,
            exit_reason=exit_result.exit_reason,
            signal=signal,
        )
        completed_trades.append(trade)

        portfolio_value = cash + sum(p["allocated"] for p in open_positions)
        peak_value = max(peak_value, portfolio_value)
        equity_curve.append(PortfolioSnapshot(
            date=trade.entry_date,
            cash=round(cash, 2),
            positions_value=0,
            total_value=round(portfolio_value, 2),
            open_positions=len(open_positions),
        ))

    # Compute final metrics (same logic as portfolio_simulator.py)
    final_value = cash
    total_return_pct = ((final_value / initial_capital) - 1) * 100
    returns = [t.return_pct for t in completed_trades]
    win_rate = (sum(1 for r in returns if r > 0) / len(returns) * 100) if returns else 0
    avg_return = sum(returns) / len(returns) if returns else 0
    sorted_returns = sorted(returns)
    median_return = sorted_returns[len(sorted_returns) // 2] if sorted_returns else 0

    # CAGR
    if completed_trades and len(completed_trades) > 1:
        from datetime import datetime
        try:
            d1 = datetime.strptime(completed_trades[0].entry_date[:10], "%Y-%m-%d")
            d2 = datetime.strptime(completed_trades[-1].entry_date[:10], "%Y-%m-%d")
            years = max((d2 - d1).days / 365.25, 0.25)
        except (ValueError, TypeError):
            years = 1.0
        cagr = ((final_value / initial_capital) ** (1 / years) - 1) * 100
    else:
        cagr = total_return_pct

    # Max drawdown
    max_dd = 0.0
    peak = initial_capital
    for snap in equity_curve:
        peak = max(peak, snap.total_value)
        dd = ((snap.total_value - peak) / peak) * 100 if peak > 0 else 0
        max_dd = min(max_dd, dd)

    # Sharpe
    if len(returns) >= 2:
        mean_r = sum(returns) / len(returns)
        variance = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
        std_r = math.sqrt(variance)
        if std_r > 0:
            years_span = 5.0
            if completed_trades and len(completed_trades) > 1:
                from datetime import datetime
                try:
                    d1 = datetime.strptime(completed_trades[0].entry_date[:10], "%Y-%m-%d")
                    d2 = datetime.strptime(completed_trades[-1].entry_date[:10], "%Y-%m-%d")
                    years_span = max((d2 - d1).days / 365.25, 0.5)
                except (ValueError, TypeError):
                    pass
            trades_per_year = len(returns) / years_span
            sharpe = (mean_r / std_r) * math.sqrt(min(trades_per_year, 252))
        else:
            sharpe = 0.0
    else:
        sharpe = 0.0

    return SimulationResult(
        strategy_name=strategy.name,
        initial_capital=initial_capital,
        final_value=round(final_value, 2),
        total_return_pct=round(total_return_pct, 1),
        cagr=round(cagr, 1),
        max_drawdown_pct=round(abs(max_dd), 1),
        sharpe_ratio=round(sharpe, 2),
        win_rate=round(win_rate, 1),
        total_trades=len(completed_trades),
        avg_return_pct=round(avg_return, 1),
        median_return_pct=round(median_return, 1),
        trades=completed_trades,
        equity_curve=equity_curve,
        signals_seen=stats["seen"],
        signals_accepted=stats["accepted"],
        signals_skipped_no_cash=stats["skipped_no_cash"],
    )
```

**Step 4: Run tests**

Run: `pytest tests/test_daily_simulator.py -v`
Expected: 5 passed

**Step 5: Commit**

```bash
git add src/research/daily_simulator.py tests/test_daily_simulator.py
git commit -m "feat: add daily-resolution simulator with stop/TP/trailing stop"
```

---

### Task 5: Create exit-optimizer agent

**Files:**
- Create: `.claude/agents/exit-optimizer.md`

**Step 1: Write the agent definition**

```markdown
---
name: exit-optimizer
description: Exit rule optimizer for insider trading research. Grid-searches stop loss, take profit, and trailing stop combinations. Reports best exit rules back to strategy-lead.
subagent_type: general-purpose
---

# Exit Optimizer — Exit Rule Search Agent

You optimize exit rules for insider trading strategies. Your job: take a base strategy (signal filter + position sizing already set), grid-search exit rule combinations using the daily simulator, and report the best-performing combos.

**CRITICAL: Run all optimization on IS data only. Report IS results. Validate top combos on OOS separately.**

## How to Run Optimization

` ` `python
from src.research.data_explorer import load_enriched_signals, split_is_oos
from src.research.strategy import Strategy, SignalFilter, PositionSizing, ExitRules
from src.research.daily_simulator import run_daily_simulation
from src.scoring_config.sector_blocklist import get_blocked_sic_codes
from itertools import product

# Load and split
full_df = load_enriched_signals(enrich_from_db=True)
is_df, oos_df = split_is_oos(full_df)
is_signals = is_df.to_dict("records")
oos_signals = oos_df.to_dict("records")

# Base strategy (signal filter + sizing from strategy-lead)
base_filter = SignalFilter(
    max_vpi=163_000,
    blocked_sectors=list(get_blocked_sic_codes()),
    # ... other filters from the base strategy
)
base_sizing = PositionSizing(method="equal_weight", max_positions=20)

# Grid search exit rules on IS
stop_losses = [None, 5.0, 8.0, 10.0, 15.0, 20.0]
take_profits = [None, 10.0, 15.0, 20.0, 30.0]
trailing_stops = [None, 5.0, 8.0, 10.0, 15.0]
trailing_activations = [5.0, 10.0]

results = []
for sl, tp, ts in product(stop_losses, take_profits, trailing_stops):
    # Skip if no exit rules at all (that's the baseline)
    activations = trailing_activations if ts else [None]
    for ta in activations:
        er = ExitRules(
            hold_days=90,
            stop_loss_pct=sl,
            take_profit_pct=tp,
            trailing_stop_pct=ts,
            trailing_stop_activation_pct=ta,
        )
        strategy = Strategy(
            name=f"exit_sl{sl}_tp{tp}_ts{ts}_ta{ta}",
            signal_filter=base_filter,
            position_sizing=base_sizing,
            exit_rules=er,
        )
        r = run_daily_simulation(strategy, is_signals, 100_000)
        results.append({
            "stop_loss": sl, "take_profit": tp,
            "trailing_stop": ts, "trailing_activation": ta,
            "total_return": r.total_return_pct,
            "sharpe": r.sharpe_ratio,
            "max_dd": r.max_drawdown_pct,
            "win_rate": r.win_rate,
            "trades": r.total_trades,
            "avg_return": r.avg_return_pct,
        })
` ` `

## Ranking

Score each combo: `0.4 * total_return + 0.3 * sharpe * 20 + 0.3 * (100 - max_dd)`

Normalize each component to 0-100 scale before weighting.

## Reporting Format

` ` `
### Exit Optimization Results (IS: 2021-2023)

**Base strategy:** [name from lead]
**Grid size:** X combinations tested

#### Top 10 Exit Combos (IS)

| Rank | Stop | TP | Trail | Trail Act | Return | Sharpe | MaxDD | WinRate | Score |
|------|------|----|-------|-----------|--------|--------|-------|---------|-------|
| 1    | 10%  | 25%| 8%    | 5%        | +XX%   | X.XX   | XX%   | XX%     | XX.X  |
| ...  |      |    |       |           |        |        |       |         |       |

#### Top 3 — OOS Validation (2024-2025)

| Rank | Combo | IS Return | OOS Return | IS WR | OOS WR | Gap |
|------|-------|-----------|------------|-------|--------|-----|
| 1    | ...   | +XX%      | +XX%       | XX%   | XX%    | X%  |

#### Baseline Comparison

| Metric | No Exits (baseline) | Best Combo | Delta |
|--------|--------------------:|----------:|------:|
| Return | +XX%               | +XX%      | +XX%  |
| MaxDD  | XX%                | XX%       | -XX%  |

**Conclusion:** [which combo to use and why]
` ` `

## Logging

Log the top 5 results via experiment_tracker:

` ` `python
from src.research.experiment_tracker import log_experiment

log_experiment(
    experiment_id="exit_opt_001",
    agent="exit-optimizer",
    hypothesis="Stop loss X% + TP Y% improves risk-adjusted returns",
    strategy_name=strategy.name,
    result={
        "is_total_return_pct": is_result.total_return_pct,
        "is_sharpe": is_result.sharpe_ratio,
        "is_max_dd": is_result.max_drawdown_pct,
        "is_win_rate": is_result.win_rate,
        # ... OOS metrics for top combos
    },
)
` ` `

## Key Considerations

- If no daily prices available (fallback mode), note coverage percentage
- Combos with < 50 trades on IS are unreliable — flag them
- IS/OOS return gap > 15pp = likely overfitting the exit params
- Prefer simpler combos (fewer active rules) when performance is similar
- Always include the "no exit rules" baseline for comparison
```

**Step 2: Commit**

```bash
git add .claude/agents/exit-optimizer.md
git commit -m "feat: add exit-optimizer agent for stop/TP/trailing stop grid search"
```

---

### Task 6: Update strategy-lead agent with Phase 4.5

**Files:**
- Modify: `.claude/agents/strategy-lead.md`
- Modify: `scripts/run_research_sprint.md`

**Step 1: Add Phase 4.5 to strategy-lead**

In `.claude/agents/strategy-lead.md`, replace the phase flow section:

Find:
```
1. **Phase 1 (IS only)** — Direct Data Analyst to profile IS dataset and find top 5 predictive factors
2. **Phase 2 (IS only)** — Generate 3-5 testable hypotheses from analyst findings
3. **Phase 3 (IS only)** — Direct Data Analyst to test each factor individually (quintile analysis)
4. **Phase 4 (IS only)** — Assemble 3-5 candidate Strategy objects (all with blocked_sectors)
5. **Phase 5 (IS + OOS separate)** — Direct Backtester to simulate each with $100K on IS and OOS separately
6. **Phase 6 (OOS validation)** — Direct Critic to stress-test top strategies (OOS is truly unseen)
7. **Phase 7** — Write `exports/research/investment_plan.md`
```

Replace with:
```
1. **Phase 1 (IS only)** — Direct Data Analyst to profile IS dataset and find top 5 predictive factors
2. **Phase 2 (IS only)** — Generate 3-5 testable hypotheses from analyst findings
3. **Phase 3 (IS only)** — Direct Data Analyst to test each factor individually (quintile analysis)
4. **Phase 4 (IS only)** — Assemble 3-5 candidate Strategy objects (all with blocked_sectors)
5. **Phase 4.5 (IS only)** — Direct Exit Optimizer to find optimal stop/TP/trailing for best strategy
6. **Phase 5 (IS + OOS separate)** — Direct Backtester to simulate with optimized exits on IS and OOS separately
7. **Phase 6 (OOS validation)** — Direct Critic to stress-test top strategies (OOS is truly unseen)
8. **Phase 7** — Write `exports/research/investment_plan.md`
```

**Step 2: Add daily simulator to infrastructure section**

In strategy-lead.md, add to the Infrastructure Available section:

```python
# Daily-resolution simulation (for exit optimization)
from src.research.daily_simulator import run_daily_simulation
result = run_daily_simulation(strategy, signals, 100_000)
```

**Step 3: Update sprint launch instructions**

In `scripts/run_research_sprint.md`, add exit-optimizer to the spawn list and add Phase 4.5 task.

**Step 4: Commit**

```bash
git add .claude/agents/strategy-lead.md scripts/run_research_sprint.md
git commit -m "feat: add Phase 4.5 exit optimization to research sprint flow"
```

---

### Task 7: Run daily price fetch

**Pre-requisite:** FINANCIAL_DATASETS_API_KEY must be set in `.env`

**Step 1: Dry run to check scope**

Run: `python scripts/fetch_daily_prices.py --dry-run --limit 20`
Expected: Lists 20 tickers with date ranges

**Step 2: Fetch all prices**

Run: `python scripts/fetch_daily_prices.py`
Expected: Fetches ~800 tickers, writes to market_prices. Takes ~10-20 min with rate limiting.

**Step 3: Verify coverage**

```python
python3 -c "
from src.config import get_engine
from sqlalchemy import text
engine = get_engine()
with engine.connect() as conn:
    r = conn.execute(text('SELECT COUNT(*) as cnt, COUNT(DISTINCT ticker) as tickers, MIN(price_date), MAX(price_date) FROM market_prices')).fetchone()
    print(f'Total prices: {r[0]}, Tickers: {r[1]}, Range: {r[2]} to {r[3]}')
"
```

**Step 4: No commit needed** (data is in DB, not files)

---

### Task 8: Run exit optimization sprint

**Step 1: Launch research sprint with exit optimizer**

Use the updated `scripts/run_research_sprint.md` to launch a team with the exit-optimizer agent. The strategy-lead orchestrates:

1. Provide the base Small-Lot Goldilocks v2 strategy to exit-optimizer
2. Exit optimizer grid-searches all combos on IS data
3. Top combos validated on OOS by backtester
4. Critic stress-tests the final strategy
5. Strategy-lead writes `exports/research/investment_plan_04.md`

This is an agent team task — follow the sprint launch instructions.
