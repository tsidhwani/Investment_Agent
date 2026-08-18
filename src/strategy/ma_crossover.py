"""Deterministic strategy layer. ARCHITECTURAL LAW: no LLM imports in this package.

The signal is a pure function of price history. Agents may explain it,
they may never change it.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

FAST = 50
SLOW = 200


@dataclass(frozen=True)
class Signal:
    action: str          # "BUY" | "SELL" | "HOLD"
    fast_ma: float
    slow_ma: float
    crossed_today: bool
    as_of: str           # ISO date of the bar the decision is based on

    def to_dict(self) -> dict:
        return {
            "action": self.action,
            "fast_ma": round(self.fast_ma, 4),
            "slow_ma": round(self.slow_ma, 4),
            "crossed_today": self.crossed_today,
            "as_of": self.as_of,
        }


def signal(df: pd.DataFrame) -> Signal:
    """50/200 SMA crossover on `close`.

    BUY  = golden cross occurred on the latest bar (fast crossed above slow)
    SELL = death cross occurred on the latest bar (fast crossed below slow)
    HOLD = anything else

    Raises ValueError if history is insufficient. Uses only completed bars —
    the caller is responsible for passing data that excludes any partial bar.
    """
    if len(df) < SLOW + 1:
        raise ValueError(f"Need >= {SLOW + 1} bars, got {len(df)}")

    close = df["close"]
    fast = close.rolling(FAST).mean()
    slow = close.rolling(SLOW).mean()

    f_now, s_now = float(fast.iloc[-1]), float(slow.iloc[-1])
    f_prev, s_prev = float(fast.iloc[-2]), float(slow.iloc[-2])

    golden = f_prev <= s_prev and f_now > s_now
    death = f_prev >= s_prev and f_now < s_now

    action = "BUY" if golden else "SELL" if death else "HOLD"
    return Signal(
        action=action,
        fast_ma=f_now,
        slow_ma=s_now,
        crossed_today=golden or death,
        as_of=str(pd.Timestamp(df.index[-1]).date()),
    )
