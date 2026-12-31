"""Walk-forward validation of daily directional setups; no look-ahead."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _rsi_series(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    down = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = up / down.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def walk_forward_validation(
    df: pd.DataFrame,
    horizon: int = 5,
    cost_per_side: float = 0.002,
    train_fraction: float = 0.70,
) -> dict:
    """Evaluate only signals in the chronological holdout; outcomes use future bars."""
    if df is None or len(df) < 260:
        return {"status": "insufficient_history", "sample_size": 0}
    close = df["Close"].astype(float)
    high = df["High"].astype(float)
    low = df["Low"].astype(float)
    volume = df["Volume"].astype(float)
    ema20 = close.ewm(span=20, adjust=False).mean()
    ema50 = close.ewm(span=50, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()
    rsi = _rsi_series(close)
    prior_low = low.shift(20).rolling(20).min()
    recent_low = low.rolling(20).min()
    prior_high = high.shift(20).rolling(20).max()
    recent_high = high.rolling(20).max()
    volume_ratio = volume / volume.shift(1).rolling(20).mean()
    long_score = (
        (close > ema20).astype(int)
        + (ema20 > ema50).astype(int)
        + (close > ema200).astype(int)
        + (rsi > 50).astype(int)
        + (recent_low > prior_low).astype(int)
    )
    short_score = (
        (close < ema20).astype(int)
        + (ema20 < ema50).astype(int)
        + (close < ema200).astype(int)
        + (rsi < 50).astype(int)
        + (recent_high < prior_high).astype(int)
    )
    direction = pd.Series(0, index=df.index, dtype=int)
    direction[(long_score >= 4) & (long_score > short_score)] = 1
    direction[(short_score >= 4) & (short_score > long_score)] = -1
    # Split is chronological; no training-period outcomes enter reported metrics.
    split_at = int(len(df) * train_fraction)
    future_return = close.shift(-horizon) / close - 1
    net_return = direction * future_return - 2 * cost_per_side
    eligible = (
        (np.arange(len(df)) >= split_at)
        & (np.arange(len(df)) < len(df) - horizon)
        & (direction.to_numpy() != 0)
        & future_return.notna().to_numpy()
    )
    returns = net_return.to_numpy()[eligible]
    if len(returns) < 10:
        return {
            "status": "insufficient_sample",
            "sample_size": int(len(returns)),
            "holdout_start": str(df.index[split_at]) if split_at < len(df) else None,
            "horizon_bars": horizon,
            "cost_per_side_assumed": cost_per_side,
        }
    wins = returns[returns > 0]
    losses = returns[returns < 0]
    gross_profit = float(wins.sum())
    gross_loss = float(abs(losses.sum()))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else None
    equity = np.cumprod(1 + returns)
    peaks = np.maximum.accumulate(equity)
    drawdown = equity / peaks - 1
    return {
        "status": "evaluated",
        "sample_size": int(len(returns)),
        "holdout_start": str(df.index[split_at]),
        "horizon_bars": horizon,
        "cost_per_side_assumed": cost_per_side,
        "win_rate": round(float((returns > 0).mean()), 4),
        "expectancy_net_pct": round(float(returns.mean() * 100), 4),
        "profit_factor": round(float(profit_factor), 3) if profit_factor is not None else None,
        "max_drawdown_pct": round(float(drawdown.min() * 100), 3),
        "median_net_pct": round(float(np.median(returns) * 100), 4),
        "note": "Holdout cronologico; modello semplificato, costi/slippage ipotizzati, non garanzia di risultati futuri.",
    }
