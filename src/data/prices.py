"""Market data layer. Deterministic. No LLM imports allowed in this module."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pandas as pd


class DataError(Exception):
    """Raised on missing, malformed, or stale data. Callers must fail closed."""


def fetch_daily_bars(ticker: str, lookback_days: int = 400) -> pd.DataFrame:
    """Fetch daily bars for `ticker` from Alpaca. Returns DataFrame indexed by date
    with columns [open, high, low, close, volume]. Raises DataError on any problem.
    """
    try:
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame
    except ImportError as e:  # pragma: no cover
        raise DataError(f"alpaca-py not installed: {e}")

    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise DataError("Missing ALPACA_API_KEY / ALPACA_SECRET_KEY in environment")

    client = StockHistoricalDataClient(key, secret)
    start = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    try:
        req = StockBarsRequest(symbol_or_symbols=ticker, timeframe=TimeFrame.Day, start=start)
        bars = client.get_stock_bars(req).df
    except Exception as e:
        raise DataError(f"Alpaca data fetch failed for {ticker}: {e}")

    if bars is None or bars.empty:
        raise DataError(f"No bars returned for {ticker}")

    df = bars.xs(ticker, level="symbol") if "symbol" in (bars.index.names or []) else bars
    df = df[["open", "high", "low", "close", "volume"]].copy()
    df.index = pd.to_datetime(df.index).tz_convert("UTC")
    validate_bars(df, ticker)
    return df


def validate_bars(df: pd.DataFrame, ticker: str, max_staleness_minutes: int = 1440) -> None:
    """Structural + freshness validation. Raises DataError on failure."""
    if len(df) < 200:
        raise DataError(f"{ticker}: only {len(df)} bars; need >=200 for slow MA")
    if df["close"].isna().any() or (df["close"] <= 0).any():
        raise DataError(f"{ticker}: NaN or non-positive closes present")
    # Freshness: last bar must be within staleness window of the most recent
    # trading day. Weekends/holidays widen the window naturally (we compare to
    # now minus staleness, using calendar days as an upper bound of 4 days).
    last = df.index[-1]
    age = datetime.now(timezone.utc) - last.to_pydatetime()
    if age > timedelta(minutes=max_staleness_minutes) + timedelta(days=3):
        raise DataError(f"{ticker}: last bar {last} is stale (age {age})")
