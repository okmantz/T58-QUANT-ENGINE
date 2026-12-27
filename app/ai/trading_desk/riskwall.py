"""The Risk Wall: plain code that runs before EVERY paper order. No model can talk its way past it.

Size halves once the drawdown reaches the smaller of 5% of the account or a third of the loss limit, and everything stops at the
smaller of 15% of the account or the loss limit itself (on a $50,000 prop account with a $2,000 limit: halve at $667, stop at $2,000).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class RiskWall:
    account_size: float = 50_000.0
    max_loss: float = 2_000.0
    risk_per_trade: float = 200.0
    kill_file: Path | None = None
    peak: float = 0.0
    equity: float = 0.0
    stopped: str = ""

    @property
    def halve_at(self) -> float:
        return min(0.05 * self.account_size, self.max_loss / 3.0)

    @property
    def stop_at(self) -> float:
        return min(0.15 * self.account_size, self.max_loss)

    def check(self, stop_distance: float, point_value: float) -> tuple:
        """(contracts, reason). 0 contracts means the order is blocked."""
        if self.kill_file is not None and Path(self.kill_file).exists():
            return 0, "kill switch is on"
        if not stop_distance or not stop_distance > 0:
            return 0, "no stop"
        down = self.peak - self.equity
        if self.stopped or down >= self.stop_at:
            self.stopped = self.stopped or f"drawdown ${down:,.0f} reached the ${self.stop_at:,.0f} stop"
            return 0, self.stopped
        budget = self.risk_per_trade * (0.5 if down >= self.halve_at else 1.0)
        budget = min(budget, self.stop_at - down)
        n = int(budget // (stop_distance * point_value))
        return (n, "") if n >= 1 else (0, "one contract risks more than the budget")

    def book(self, pnl: float) -> None:
        self.equity += float(pnl)
        self.peak = max(self.peak, self.equity)
