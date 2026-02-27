#!/usr/bin/env python
"""
Fetch daily prices for all enriched signal tickers.

Usage:
    python scripts/fetch_daily_prices.py [--dry-run] [--limit N]
"""

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.research.data_explorer import load_enriched_signals
from src.services.price_fetcher import fetch_daily_prices_for_ticker, get_cached_prices
from src.logging_config import configure_logging, get_logger

configure_logging()
logger = get_logger(__name__)

CHECKPOINT_FILE = ROOT / "exports" / "research" / "fetch_checkpoint.json"


def _load_checkpoint():
    if CHECKPOINT_FILE.exists():
        return set(json.loads(CHECKPOINT_FILE.read_text()))
    return set()


def _save_checkpoint(completed):
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.write_text(json.dumps(sorted(completed)))


def main():
    p = argparse.ArgumentParser(description="Fetch daily prices for all signal tickers")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--hold-days", type=int, default=90)
    p.add_argument("--reset", action="store_true")
    args = p.parse_args()

    df = load_enriched_signals()

    # Build per-ticker date ranges
    ticker_ranges = {}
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
            s, e, c = ticker_ranges[ticker]
            ticker_ranges[ticker] = (min(s, entry), max(e, end), c or cik)
        else:
            ticker_ranges[ticker] = (entry, end, cik)

    print(f"Unique tickers: {len(ticker_ranges)}")

    completed = set() if args.reset else _load_checkpoint()
    remaining = {t: v for t, v in ticker_ranges.items() if t not in completed}
    print(f"Completed: {len(completed)}, Remaining: {len(remaining)}")

    if args.limit:
        remaining = dict(list(remaining.items())[:args.limit])
        print(f"Limited to: {len(remaining)}")

    if args.dry_run:
        for ticker, (start, end, cik) in sorted(remaining.items()):
            cached = get_cached_prices(ticker, start, end)
            days = (end - start).days
            print(f"  {ticker}: {start} to {end} ({days}d), {len(cached)} cached prices")
        return

    success = 0
    errors = 0
    for i, (ticker, (start, end, cik)) in enumerate(sorted(remaining.items())):
        count = 0
        try:
            prices = fetch_daily_prices_for_ticker(ticker, cik, start, end)
            count = len(prices)
            completed.add(ticker)
            success += 1
            if (i + 1) % 25 == 0:
                _save_checkpoint(completed)
        except Exception as e:
            errors += 1
            logger.warning("fetch_failed", ticker=ticker, error=str(e))

        if (i + 1) % 10 == 0:
            print(f"  [{i+1}/{len(remaining)}] {ticker}: {count} prices, {success} ok, {errors} err")

    _save_checkpoint(completed)
    print(f"\nDone: {success} ok, {errors} errors, {len(completed)} total completed")


if __name__ == "__main__":
    main()
