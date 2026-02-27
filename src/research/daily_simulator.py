"""
Daily-resolution portfolio simulator.

Walks actual daily prices to simulate stop-loss, take-profit, and trailing-stop
exits, rather than relying on pre-computed 30/60/90d return buckets.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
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
    """Outcome of walking daily prices through exit rules."""
    exit_price: float
    exit_date: date
    return_pct: float
    hold_days: int
    exit_reason: str  # "stop_loss" | "take_profit" | "trailing_stop" | "hold_period"


def simulate_exit(
    entry_price: float,
    entry_date: date,
    daily_prices: dict[date, float],
    exit_rules: ExitRules,
) -> Optional[ExitResult]:
    """
    Walk daily prices and apply exit rules to determine trade outcome.

    Pure function -- no DB access. Returns None if no prices are available
    in the hold window.

    Priority order each day: stop_loss > trailing_stop > take_profit.
    If nothing triggers by end of hold period, exits at last available price.
    """
    if not daily_prices:
        return None

    end_date = entry_date + timedelta(days=exit_rules.hold_days)

    # Filter and sort prices within the hold window
    window_prices = sorted(
        ((d, p) for d, p in daily_prices.items() if entry_date <= d <= end_date),
        key=lambda x: x[0],
    )

    if not window_prices:
        return None

    peak_price = entry_price
    trailing_active = False

    for price_date, price in window_prices:
        return_pct = ((price / entry_price) - 1) * 100
        hold_days = (price_date - entry_date).days

        # Update peak for trailing stop tracking
        if price > peak_price:
            peak_price = price

        # --- Check triggers in priority order ---

        # 1. Stop loss
        if exit_rules.stop_loss_pct is not None:
            if return_pct <= -exit_rules.stop_loss_pct:
                return ExitResult(
                    exit_price=price,
                    exit_date=price_date,
                    return_pct=round(return_pct, 4),
                    hold_days=hold_days,
                    exit_reason="stop_loss",
                )

        # 2. Trailing stop
        if (
            exit_rules.trailing_stop_pct is not None
            and exit_rules.trailing_stop_activation_pct is not None
        ):
            # Check activation: peak must have gained enough from entry
            peak_gain_pct = ((peak_price / entry_price) - 1) * 100
            if peak_gain_pct >= exit_rules.trailing_stop_activation_pct:
                trailing_active = True

            if trailing_active:
                drop_from_peak_pct = ((peak_price - price) / peak_price) * 100
                if drop_from_peak_pct >= exit_rules.trailing_stop_pct:
                    return ExitResult(
                        exit_price=price,
                        exit_date=price_date,
                        return_pct=round(return_pct, 4),
                        hold_days=hold_days,
                        exit_reason="trailing_stop",
                    )

        # 3. Take profit
        if exit_rules.take_profit_pct is not None:
            if return_pct >= exit_rules.take_profit_pct:
                return ExitResult(
                    exit_price=price,
                    exit_date=price_date,
                    return_pct=round(return_pct, 4),
                    hold_days=hold_days,
                    exit_reason="take_profit",
                )

    # No trigger fired -- exit at last available price
    last_date, last_price = window_prices[-1]
    final_return = ((last_price / entry_price) - 1) * 100
    return ExitResult(
        exit_price=last_price,
        exit_date=last_date,
        return_pct=round(final_return, 4),
        hold_days=(last_date - entry_date).days,
        exit_reason="hold_period",
    )


def _load_daily_prices(ticker: str, start: date, end: date) -> dict[date, float]:
    """Load daily close prices from the market_prices table."""
    engine = get_engine()
    with engine.connect() as conn:
        rows = conn.execute(
            text("""
                SELECT price_date, close_price FROM market_prices
                WHERE ticker = :ticker AND price_date BETWEEN :start AND :end
                ORDER BY price_date
            """),
            {"ticker": ticker, "start": start, "end": end},
        ).fetchall()
    return {row[0]: float(row[1]) for row in rows if row[1] is not None}


def run_daily_simulation(
    strategy: Strategy,
    signals: list[dict],
    initial_capital: float = 100_000.0,
    preloaded_prices: Optional[dict[str, dict[date, float]]] = None,
) -> SimulationResult:
    """
    Run chronological portfolio simulation using daily price resolution.

    For each accepted signal, loads daily prices and walks them through
    simulate_exit() to determine exit timing and reason. Falls back to
    _interpolate_return() when no daily prices are available.

    Args:
        strategy: Strategy defining filters, sizing, and exit rules.
        signals: List of enriched signal dicts.
        initial_capital: Starting cash.
        preloaded_prices: Optional {ticker: {date: price}} to avoid DB calls.

    Returns:
        SimulationResult with all metrics and trade details.
    """
    sf = strategy.signal_filter
    ps = strategy.position_sizing
    er = strategy.exit_rules

    sorted_signals = sorted(signals, key=lambda s: s.get("entry_date", ""))

    cash = initial_capital
    open_positions: list[dict] = []
    completed_trades: list[Trade] = []
    equity_curve: list[PortfolioSnapshot] = []

    stats = {"seen": 0, "accepted": 0, "skipped_no_cash": 0}

    for signal in sorted_signals:
        entry_date_raw = signal.get("entry_date", "")
        if not entry_date_raw:
            continue

        stats["seen"] += 1

        # Parse entry date
        if isinstance(entry_date_raw, date):
            entry_date = entry_date_raw
        else:
            try:
                from datetime import datetime as dt
                entry_date = dt.strptime(str(entry_date_raw)[:10], "%Y-%m-%d").date()
            except (ValueError, TypeError):
                continue

        # Check filter
        if not sf.accepts(signal):
            continue

        entry_price = signal.get("price_at_entry", 0)
        if entry_price <= 0:
            continue

        # Get daily prices for this ticker
        ticker = signal.get("ticker", "")
        hold_end = entry_date + timedelta(days=er.hold_days)

        if preloaded_prices is not None and ticker in preloaded_prices:
            daily_prices = preloaded_prices[ticker]
        elif preloaded_prices is not None:
            daily_prices = {}
        else:
            daily_prices = _load_daily_prices(ticker, entry_date, hold_end)

        # Simulate exit with daily prices
        exit_result = simulate_exit(entry_price, entry_date, daily_prices, er)

        # Determine return and exit info
        if exit_result is not None:
            return_pct = exit_result.return_pct
            hold_days = exit_result.hold_days
            exit_reason = exit_result.exit_reason
            exit_price = exit_result.exit_price
            exit_date_str = str(exit_result.exit_date)
        else:
            # Fallback to interpolated returns
            fallback_return = _interpolate_return(signal, er.hold_days)
            if fallback_return is None:
                continue
            return_pct = fallback_return
            hold_days = er.hold_days
            exit_reason = "hold_period"
            exit_price = entry_price * (1 + return_pct / 100.0)
            exit_date_str = ""

        # Portfolio value and position sizing
        portfolio_value = cash + sum(p["allocated"] for p in open_positions)
        allocation = ps.compute_allocation(portfolio_value, signal, len(open_positions))
        if allocation <= 0:
            continue

        if allocation > cash:
            stats["skipped_no_cash"] += 1
            continue

        stats["accepted"] += 1

        # Execute trade
        shares = allocation / entry_price
        proceeds = shares * exit_price

        cash -= allocation
        cash += proceeds

        trade = Trade(
            ticker=ticker,
            entry_date=str(entry_date),
            exit_date=exit_date_str,
            entry_price=round(entry_price, 2),
            exit_price=round(exit_price, 2),
            shares=round(shares, 2),
            cost_basis=round(allocation, 2),
            proceeds=round(proceeds, 2),
            return_pct=round(return_pct, 2),
            hold_days=hold_days,
            exit_reason=exit_reason,
            signal=signal,
        )
        completed_trades.append(trade)

        # Track equity
        portfolio_value = cash + sum(p["allocated"] for p in open_positions)

        equity_curve.append(PortfolioSnapshot(
            date=trade.entry_date,
            cash=round(cash, 2),
            positions_value=0,
            total_value=round(portfolio_value, 2),
            open_positions=len(open_positions),
        ))

    # --- Final metrics ---
    final_value = cash + sum(p["allocated"] for p in open_positions)
    total_return_pct = ((final_value / initial_capital) - 1) * 100

    returns = [t.return_pct for t in completed_trades]
    win_rate = (sum(1 for r in returns if r > 0) / len(returns) * 100) if returns else 0
    avg_return = sum(returns) / len(returns) if returns else 0
    sorted_returns = sorted(returns)
    median_return = sorted_returns[len(sorted_returns) // 2] if sorted_returns else 0

    # CAGR
    if completed_trades and len(completed_trades) > 1:
        first_date = completed_trades[0].entry_date
        last_date = completed_trades[-1].entry_date
        try:
            from datetime import datetime
            d1 = datetime.strptime(first_date[:10], "%Y-%m-%d")
            d2 = datetime.strptime(last_date[:10], "%Y-%m-%d")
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

    # Sharpe ratio (annualized, rf=0)
    if len(returns) >= 2:
        mean_r = sum(returns) / len(returns)
        variance = sum((r - mean_r) ** 2 for r in returns) / (len(returns) - 1)
        std_r = math.sqrt(variance)
        if std_r > 0:
            years_span = 5.0
            if completed_trades and len(completed_trades) > 1:
                try:
                    from datetime import datetime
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
