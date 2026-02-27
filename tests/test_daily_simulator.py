import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import date, timedelta

from src.research.strategy import ExitRules
from src.research.daily_simulator import simulate_exit, ExitResult


def _make_prices(entry_price, daily_returns_pct):
    """Build {date: price} from daily return percentages."""
    prices = {}
    price = entry_price
    d = date(2021, 1, 4)  # Monday
    for r in daily_returns_pct:
        price = price * (1 + r / 100)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        prices[d] = round(price, 4)
        d += timedelta(days=1)
    return prices


def test_stop_loss_triggers():
    """5 flat days then 5 days of -2.5% each (~12% drop). stop_loss at 10%."""
    daily_returns = [0.0] * 5 + [-2.5] * 5
    prices = _make_prices(100.0, daily_returns)
    rules = ExitRules(hold_days=90, stop_loss_pct=10.0)

    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=rules,
    )

    assert result is not None
    assert result.exit_reason == "stop_loss"
    assert result.hold_days < 90
    assert result.return_pct < 0


def test_take_profit_triggers():
    """25 days of +1.0% each (~28% gain). take_profit at 20%."""
    daily_returns = [1.0] * 25
    prices = _make_prices(100.0, daily_returns)
    rules = ExitRules(hold_days=90, take_profit_pct=20.0)

    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=rules,
    )

    assert result is not None
    assert result.exit_reason == "take_profit"
    assert result.hold_days < 90
    assert result.return_pct >= 20.0


def test_trailing_stop_triggers():
    """15 days of +1.0% (rise ~16%), then 10 days of -1.3% (~12% drop from peak).
    Trailing stop: 10% drop from peak, activates after 5% gain."""
    daily_returns = [1.0] * 15 + [-1.3] * 10
    prices = _make_prices(100.0, daily_returns)
    rules = ExitRules(
        hold_days=90,
        trailing_stop_pct=10.0,
        trailing_stop_activation_pct=5.0,
    )

    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=rules,
    )

    assert result is not None
    assert result.exit_reason == "trailing_stop"
    assert result.hold_days < 90


def test_time_exit_when_no_triggers():
    """100 days of +0.1% (slow drift). hold_days=30. Should exit at hold period."""
    daily_returns = [0.1] * 100
    prices = _make_prices(100.0, daily_returns)
    rules = ExitRules(hold_days=30)

    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices=prices,
        exit_rules=rules,
    )

    assert result is not None
    assert result.exit_reason == "hold_period"
    assert result.hold_days <= 30


def test_no_prices_returns_none():
    """Empty price dict should return None."""
    rules = ExitRules(hold_days=90)

    result = simulate_exit(
        entry_price=100.0,
        entry_date=date(2021, 1, 4),
        daily_prices={},
        exit_rules=rules,
    )

    assert result is None
