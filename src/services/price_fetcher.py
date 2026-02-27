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


def _rate_limit() -> None:
    """Enforce minimum delay between API requests."""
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
    ranges: list[tuple[date, date]] = []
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
    return [
        (s, e)
        for s, e in ranges
        if (e - s).days >= min_gap_days
        or len([dd for dd in missing if s <= dd <= e]) >= min_gap_days
    ]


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
                    {
                        "cik": issuer_cik,
                        "ticker": ticker,
                        "date": p["date"],
                        "price": p["close"],
                    },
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
