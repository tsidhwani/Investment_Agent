"""Two-signal strategy: MA crossover (primary) filtered by RSI (secondary).
Deterministic. ARCHITECTURAL LAW: no LLM imports in this package.

This is the signal the rest of the system consumes. `ma_crossover.signal()`
and `rsi.rsi()` each stay pure and independently testable; this module is the
only place they're combined, so the filter logic has one home.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from src.strategy.ma_crossover import Signal, signal as ma_signal
from src.strategy.rsi import rsi as rsi_series

RSI_OVERBOUGHT = 70.0


@dataclass(frozen=True)
class CombinedSignal:
    action: str              # "BUY" | "SELL" | "HOLD" — final, post-filter
    raw_action: str          # what the MA crossover alone said
    fast_ma: float
    slow_ma: float
    crossed_today: bool
    rsi: float
    rsi_filtered: bool       # True if RSI suppressed a raw BUY
    as_of: str

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "raw_action": self.raw_action,
            "fast_ma": round(self.fast_ma, 4),
            "slow_ma": round(self.slow_ma, 4),
            "crossed_today": self.crossed_today,
            "rsi": round(self.rsi, 2),
            "rsi_filtered": self.rsi_filtered,
            "as_of": self.as_of,
        }


def signal(df: pd.DataFrame, rsi_overbought: float = RSI_OVERBOUGHT) -> CombinedSignal:
    """MA crossover gated by RSI: a golden cross is suppressed to HOLD if RSI
    is already overbought (>`rsi_overbought`) on the same bar — buying into an
    overbought market is exactly the case where a second signal should be able
    to disagree with the first.
    """
    base: Signal = ma_signal(df)
    r = rsi_series(df)
    r_now = float(r.iloc[-1])

    filtered = base.action == "BUY" and r_now > rsi_overbought
    action = "HOLD" if filtered else base.action

    return CombinedSignal(
        action=action,
        raw_action=base.action,
        fast_ma=base.fast_ma,
        slow_ma=base.slow_ma,
        crossed_today=base.crossed_today,
        rsi=r_now,
        rsi_filtered=filtered,
        as_of=base.as_of,
    )
