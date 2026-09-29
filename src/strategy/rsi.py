"""RSI(14). Deterministic. ARCHITECTURAL LAW: no LLM imports in this package.

Second signal alongside the MA crossover. Used to filter the crossover signal
(e.g. suppress BUY when overbought) and to give the Analyst/Guardian agents a
real second data point that can disagree with the primary signal.
"""
from __future__ import annotations

import pandas as pd

PERIOD = 14


def rsi(df: pd.DataFrame, period: int = PERIOD) -> pd.Series:
    """Wilder's RSI on `close`. Returns a Series aligned to `df.index`.

    First `period` values are NaN (insufficient history to smooth).
    """
    delta = df["close"].diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    # Wilder's smoothing = EMA with alpha = 1/period, seeded by the plain mean
    avg_gain = gain.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, float("nan"))
    out = 100 - (100 / (1 + rs))
    out = out.where(avg_loss != 0, 100.0)  # no losses at all => RSI 100 (max strength)
    return out
