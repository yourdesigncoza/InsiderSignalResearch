"""
Portfolio simulation engine for research strategy backtesting.

Takes a Strategy + enriched signals + initial capital, simulates
chronological portfolio management, and produces performance metrics.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from src.research.strategy import Strategy


@dataclass
class Trade:
    """Record of a single position from entry to exit."""
    ticker: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    shares: float
    cost_basis: float
    proceeds: float
    return_pct: float
    hold_days: int
    exit_reason: str  # "hold_period" | "stop_loss" | "take_profit"
    signal: dict = field(default_factory=dict, repr=False)


@dataclass
class PortfolioSnapshot:
    """Point-in-time portfolio state."""
    date: str
    cash: float
    positions_value: float
    total_value: float
    open_positions: int


@dataclass
class SimulationResult:
    """Complete output from a portfolio simulation run."""
    strategy_name: str
    initial_capital: float
    final_value: float
    total_return_pct: float
    cagr: float
    max_drawdown_pct: float
    sharpe_ratio: float
    win_rate: float
    total_trades: int
    avg_return_pct: float
    median_return_pct: float
    trades: list[Trade] = field(default_factory=list, repr=False)
    equity_curve: list[PortfolioSnapshot] = field(default_factory=list, repr=False)
    signals_seen: int = 0
    signals_accepted: int = 0
    signals_skipped_no_cash: int = 0

    def summary_text(self) -> str:
        return (
            f"Strategy: {self.strategy_name}\n"
            f"  ${self.initial_capital:,.0f} -> ${self.final_value:,.0f} "
            f"({self.total_return_pct:+.1f}%)\n"
            f"  CAGR: {self.cagr:.1f}%  |  Max DD: {self.max_drawdown_pct:.1f}%  |  "
            f"Sharpe: {self.sharpe_ratio:.2f}\n"
            f"  Win rate: {self.win_rate:.1f}%  |  Trades: {self.total_trades}  |  "
            f"Avg return: {self.avg_return_pct:.1f}%\n"
            f"  Signals: {self.signals_seen} seen, {self.signals_accepted} accepted, "
            f"{self.signals_skipped_no_cash} skipped (no cash)"
        )


def _interpolate_return(signal: dict, hold_days: int) -> Optional[float]:
    """
    Estimate return for a given hold period using available 30/60/90d data.

    Returns percentage return or None if no data available.
    """
    horizons = [
        (30, signal.get("return_30d")),
        (60, signal.get("return_60d")),
        (90, signal.get("return_90d")),
    ]
    available = [(d, r) for d, r in horizons if r is not None and not (isinstance(r, float) and math.isnan(r))]

    if not available:
        return None

    # Exact match
    for d, r in available:
        if d == hold_days:
            return r

    # If hold_days < min available, scale linearly from 0 at day 0
    if hold_days < available[0][0]:
        d, r = available[0]
        return r * (hold_days / d)

    # If hold_days > max available, extrapolate from last known
    if hold_days > available[-1][0]:
        d, r = available[-1]
        # Conservative: don't extrapolate aggressively, cap at 1.2x
        ratio = min(hold_days / d, 1.2)
        return r * ratio

    # Interpolate between two bracketing horizons
    for i in range(len(available) - 1):
        d1, r1 = available[i]
        d2, r2 = available[i + 1]
        if d1 <= hold_days <= d2:
            frac = (hold_days - d1) / (d2 - d1)
            return r1 + frac * (r2 - r1)

    return available[-1][1]


def _check_stop_loss(signal: dict, hold_days: int, stop_loss_pct: float) -> Optional[int]:
    """
    Check if stop loss would have triggered during hold period.

    Returns hold day when stop triggered, or None if it didn't.
    Uses max_drawdown fields as conservative approximation.
    """
    drawdown_fields = [
        (30, signal.get("max_drawdown_30d")),
        (60, signal.get("max_drawdown_60d")),
        (90, signal.get("max_drawdown_90d")),
    ]

    for horizon_days, max_dd in drawdown_fields:
        if max_dd is None or (isinstance(max_dd, float) and math.isnan(max_dd)):
            continue
        if horizon_days > hold_days:
            break
        # max_drawdown is stored as negative percentage
        if abs(max_dd) >= stop_loss_pct:
            # Approximate: assume stop triggered halfway through this horizon
            prev_horizon = 0
            return max(1, (prev_horizon + horizon_days) // 2)

    return None


def run_simulation(
    strategy: Strategy,
    signals: list[dict],
    initial_capital: float = 100_000.0,
) -> SimulationResult:
    """
    Run a chronological portfolio simulation.

    Args:
        strategy: Strategy defining filters, sizing, and exit rules.
        signals: List of enriched signal dicts (from load_enriched_signals).
        initial_capital: Starting cash.

    Returns:
        SimulationResult with all metrics and trade details.
    """
    sf = strategy.signal_filter
    ps = strategy.position_sizing
    er = strategy.exit_rules

    # Sort by entry date
    sorted_signals = sorted(signals, key=lambda s: s.get("entry_date", ""))

    cash = initial_capital
    open_positions: list[dict] = []  # {signal, allocated, entry_date}
    completed_trades: list[Trade] = []
    equity_curve: list[PortfolioSnapshot] = []
    peak_value = initial_capital

    stats = {"seen": 0, "accepted": 0, "skipped_no_cash": 0}

    for signal in sorted_signals:
        entry_date = signal.get("entry_date", "")
        if not entry_date:
            continue

        stats["seen"] += 1

        # Close positions that have reached hold period
        still_open = []
        for pos in open_positions:
            # Simplified: we don't track real dates, use hold_days from signal returns
            # Each position exits immediately based on return data
            pass
        # In practice, since we use pre-computed returns, positions resolve at entry time

        # Check filter
        if not sf.accepts(signal):
            continue

        # Check return data exists
        test_return = _interpolate_return(signal, er.hold_days)
        if test_return is None:
            continue

        # Calculate current portfolio value (cash + estimated open positions)
        portfolio_value = cash + sum(p["allocated"] for p in open_positions)

        # Position sizing
        allocation = ps.compute_allocation(portfolio_value, signal, len(open_positions))
        if allocation <= 0:
            continue

        if allocation > cash:
            stats["skipped_no_cash"] += 1
            continue

        stats["accepted"] += 1

        # Determine exit
        entry_price = signal.get("price_at_entry", 0)
        if entry_price <= 0:
            continue

        hold_days = er.hold_days
        exit_reason = "hold_period"
        return_pct = test_return

        # Check stop loss
        if er.stop_loss_pct is not None:
            stop_day = _check_stop_loss(signal, hold_days, er.stop_loss_pct)
            if stop_day is not None:
                hold_days = stop_day
                return_pct = -er.stop_loss_pct
                exit_reason = "stop_loss"

        # Check take profit (only if stop didn't trigger)
        if exit_reason != "stop_loss" and er.take_profit_pct is not None:
            if return_pct >= er.take_profit_pct:
                return_pct = er.take_profit_pct
                exit_reason = "take_profit"

        # Execute trade
        shares = allocation / entry_price
        exit_price = entry_price * (1 + return_pct / 100.0)
        proceeds = shares * exit_price

        cash -= allocation
        cash += proceeds

        trade = Trade(
            ticker=signal.get("ticker", "???"),
            entry_date=entry_date if isinstance(entry_date, str) else str(entry_date)[:10],
            exit_date="",  # approximate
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
        peak_value = max(peak_value, portfolio_value)

        equity_curve.append(PortfolioSnapshot(
            date=trade.entry_date,
            cash=round(cash, 2),
            positions_value=0,
            total_value=round(portfolio_value, 2),
            open_positions=len(open_positions),
        ))

    # Final metrics
    final_value = cash + sum(p["allocated"] for p in open_positions)

    total_return_pct = ((final_value / initial_capital) - 1) * 100
    returns = [t.return_pct for t in completed_trades]
    win_rate = (sum(1 for r in returns if r > 0) / len(returns) * 100) if returns else 0
    avg_return = sum(returns) / len(returns) if returns else 0
    sorted_returns = sorted(returns)
    median_return = sorted_returns[len(sorted_returns) // 2] if sorted_returns else 0

    # CAGR — use date range from signals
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

    # Max drawdown from equity curve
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
            # Estimate trades per year from date range
            years = 5.0  # default
            if completed_trades and len(completed_trades) > 1:
                try:
                    from datetime import datetime
                    d1 = datetime.strptime(completed_trades[0].entry_date[:10], "%Y-%m-%d")
                    d2 = datetime.strptime(completed_trades[-1].entry_date[:10], "%Y-%m-%d")
                    years = max((d2 - d1).days / 365.25, 0.5)
                except (ValueError, TypeError):
                    pass
            trades_per_year = len(returns) / years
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


def run_yearly_breakdown(
    strategy: Strategy,
    signals: list[dict],
    initial_capital: float = 100_000.0,
) -> dict[int, SimulationResult]:
    """Run simulation separately for each year. Returns {year: SimulationResult}."""
    by_year: dict[int, list[dict]] = {}
    for s in signals:
        ed = s.get("entry_date", "")
        if not ed:
            continue
        year = int(str(ed)[:4])
        by_year.setdefault(year, []).append(s)

    results = {}
    for year in sorted(by_year):
        results[year] = run_simulation(strategy, by_year[year], initial_capital)

    return results


def compare_strategies(
    strategies: list[Strategy],
    signals: list[dict],
    initial_capital: float = 100_000.0,
) -> list[SimulationResult]:
    """Run multiple strategies on the same signals and return sorted results."""
    results = [run_simulation(s, signals, initial_capital) for s in strategies]
    results.sort(key=lambda r: r.total_return_pct, reverse=True)
    return results
