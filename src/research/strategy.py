"""
Strategy definition format for research experiments.

Encodes a complete investment strategy as composable dataclasses:
SignalFilter -> PositionSizing -> ExitRules -> Strategy
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Callable, Optional


@dataclass
class SignalFilter:
    """Which signals to accept from the enriched dataset."""
    min_insiders: int = 1
    max_insiders: Optional[int] = None
    min_vpi: Optional[float] = None
    max_vpi: Optional[float] = None
    min_total_value: Optional[float] = None
    max_total_value: Optional[float] = None
    blocked_sectors: Optional[list[int]] = None  # SIC codes
    require_officer: bool = False
    min_price: Optional[float] = None  # min price_at_entry
    max_price: Optional[float] = None  # max price_at_entry
    max_trades_per_insider: Optional[float] = None
    # Escape hatch for complex filters — callable(signal_dict) -> bool
    custom_filter_fn: Optional[Callable[[dict], bool]] = None

    @property
    def _blocked_set(self) -> set[int]:
        """Cached set conversion of blocked_sectors for O(1) lookup."""
        if not hasattr(self, "_cached_blocked_set"):
            object.__setattr__(self, "_cached_blocked_set", set(self.blocked_sectors or []))
        return self._cached_blocked_set

    def accepts(self, signal: dict) -> bool:
        """Return True if signal passes all filter criteria."""
        ni = signal.get("num_insiders", 0)
        if ni < self.min_insiders:
            return False
        if self.max_insiders is not None and ni > self.max_insiders:
            return False

        vpi = signal.get("value_per_insider", 0)
        if self.min_vpi is not None and vpi < self.min_vpi:
            return False
        if self.max_vpi is not None and vpi > self.max_vpi:
            return False

        tv = signal.get("total_value", 0)
        if self.min_total_value is not None and tv < self.min_total_value:
            return False
        if self.max_total_value is not None and tv > self.max_total_value:
            return False

        if self.blocked_sectors and signal.get("sic_code"):
            try:
                sic = int(signal["sic_code"])
            except (ValueError, TypeError):
                sic = None
            if sic is not None and sic in self._blocked_set:
                return False

        price = signal.get("price_at_entry")
        if price is not None:
            if self.min_price is not None and price < self.min_price:
                return False
            if self.max_price is not None and price > self.max_price:
                return False

        tpi = signal.get("trades_per_insider")
        if tpi is not None and self.max_trades_per_insider is not None:
            if tpi > self.max_trades_per_insider:
                return False

        if self.require_officer:
            top = signal.get("top_insiders", "")
            officer_keywords = ["CEO", "CFO", "COO", "VP", "President", "Officer"]
            if not any(kw in top for kw in officer_keywords):
                return False

        if self.custom_filter_fn is not None:
            if not self.custom_filter_fn(signal):
                return False

        return True

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("custom_filter_fn", None)
        return d


@dataclass
class PositionSizing:
    """How to allocate capital to accepted signals."""
    method: str = "equal_weight"  # equal_weight | vpi_scaled | fixed_dollar
    max_position_pct: float = 10.0  # max % of portfolio in one position
    max_positions: int = 20
    fixed_dollar_amount: Optional[float] = None  # only for fixed_dollar method

    def compute_allocation(self, portfolio_value: float, signal: dict, open_positions: int) -> float:
        """Return dollar amount to allocate. 0 means skip."""
        if open_positions >= self.max_positions:
            return 0.0

        max_dollars = portfolio_value * (self.max_position_pct / 100.0)

        if self.method == "equal_weight":
            target = portfolio_value / self.max_positions
            return min(target, max_dollars)

        elif self.method == "vpi_scaled":
            # Smaller VPI = higher conviction = larger allocation
            vpi = signal.get("value_per_insider", 100_000)
            if vpi < 50_000:
                scale = 1.5
            elif vpi < 200_000:
                scale = 1.0
            else:
                scale = 0.6
            target = (portfolio_value / self.max_positions) * scale
            return min(target, max_dollars)

        elif self.method == "fixed_dollar":
            amount = self.fixed_dollar_amount or 5000.0
            return min(amount, max_dollars)

        return min(portfolio_value / self.max_positions, max_dollars)


@dataclass
class ExitRules:
    """When to exit positions."""
    hold_days: int = 90
    stop_loss_pct: Optional[float] = None  # e.g. 15.0 means exit at -15%
    take_profit_pct: Optional[float] = None  # e.g. 30.0 means exit at +30%
    trailing_stop_pct: Optional[float] = None  # e.g. 10.0 means trail 10% from peak
    trailing_stop_activation_pct: Optional[float] = None  # e.g. 5.0 means activate after +5%


@dataclass
class Strategy:
    """Complete strategy combining signal filter, sizing, and exit rules."""
    name: str = "baseline"
    description: str = ""
    signal_filter: SignalFilter = field(default_factory=SignalFilter)
    position_sizing: PositionSizing = field(default_factory=PositionSizing)
    exit_rules: ExitRules = field(default_factory=ExitRules)
    entry_delay_days: int = 1  # days after filing to enter

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "signal_filter": self.signal_filter.to_dict(),
            "position_sizing": asdict(self.position_sizing),
            "exit_rules": asdict(self.exit_rules),
            "entry_delay_days": self.entry_delay_days,
        }

    @classmethod
    def from_dict(cls, d: dict) -> Strategy:
        sf_data = d.get("signal_filter", {})
        sf_data.pop("custom_filter_fn", None)
        return cls(
            name=d.get("name", "unnamed"),
            description=d.get("description", ""),
            signal_filter=SignalFilter(**sf_data),
            position_sizing=PositionSizing(**d.get("position_sizing", {})),
            exit_rules=ExitRules(**d.get("exit_rules", {})),
            entry_delay_days=d.get("entry_delay_days", 1),
        )
