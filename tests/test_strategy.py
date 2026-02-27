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
