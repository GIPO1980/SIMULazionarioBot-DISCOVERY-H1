"""Deterministic, point-in-time candlestick recognition engine.

The detector only consumes completed OHLCV bars. It emits every matching pattern
rather than forcing one exclusive label. Forward outcome evaluation is deliberately
outside this module so future bars cannot leak into detection features.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd

ENGINE_VERSION = "1.0.0"
REQUIRED = ("Open", "High", "Low", "Close")
OPTIONAL = ("Volume",)


class CandleDataError(ValueError):
    """Raised when a bar series cannot safely be used for pattern detection."""


@dataclass(frozen=True)
class CandleConfig:
    min_history: int = 20
    doji_body_max: float = 0.08
    spinning_body_max: float = 0.28
    long_wick_body_ratio: float = 2.0
    small_wick_range_ratio: float = 0.10
    engulf_body_ratio_min: float = 1.0
    harami_body_ratio_max: float = 0.55
    tweezer_tolerance_atr: float = 0.10
    trend_lookback: int = 5
    atr_lookback: int = 14
    trend_min_move_pct: float = 0.002
    require_volume: bool = False


def _utc(value: Any) -> pd.Timestamp:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        raise CandleDataError("naive_as_of_timestamp")
    return stamp.tz_convert("UTC")


def _normalise(frame: pd.DataFrame, interval: str, as_of: Any,
               config: CandleConfig) -> tuple[pd.DataFrame, dict]:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise CandleDataError("empty_or_invalid_frame")
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise CandleDataError("datetime_index_required")
    data = frame.copy()
    data.columns = [str(c).strip().title() for c in data.columns]
    missing = [c for c in REQUIRED if c not in data.columns]
    if missing:
        raise CandleDataError("missing_columns:" + ",".join(missing))
    if data.index.tz is None:
        raise CandleDataError("timezone_aware_index_required")
    data.index = data.index.tz_convert("UTC")
    if data.index.has_duplicates:
        raise CandleDataError("duplicate_bar_timestamps")
    if not data.index.is_monotonic_increasing:
        raise CandleDataError("unordered_bar_timestamps")
    for col in REQUIRED:
        data[col] = pd.to_numeric(data[col], errors="coerce")
    if "Volume" in data.columns:
        data["Volume"] = pd.to_numeric(data["Volume"], errors="coerce")
    prices = data.loc[:, REQUIRED].to_numpy(dtype=float)
    if not np.isfinite(prices).all():
        raise CandleDataError("non_finite_ohlc")
    if (prices <= 0).any():
        raise CandleDataError("non_positive_price")
    # Check each bound against the candle body independently so a malformed
    # low is not misreported as a high violation (and vice versa).
    if (data["High"] < data[["Open", "Close"]].max(axis=1)).any():
        raise CandleDataError("high_below_ohlc")
    if (data["Low"] > data[["Open", "Close"]].min(axis=1)).any():
        raise CandleDataError("low_above_ohlc")
    if (data["High"] < data["Low"]).any():
        raise CandleDataError("invalid_ohlc_range")
    if "Volume" in data.columns:
        volume = data["Volume"].dropna().to_numpy(dtype=float)
        if not np.isfinite(volume).all() or (volume < 0).any():
            raise CandleDataError("invalid_volume")
    elif config.require_volume:
        raise CandleDataError("volume_required")

    delta = pd.Timedelta(interval)
    if delta <= pd.Timedelta(0):
        raise CandleDataError("invalid_interval")
    cutoff = _utc(as_of)
    closed = data.loc[data.index + delta <= cutoff].copy()
    forming_count = len(data) - len(closed)
    if closed.empty:
        raise CandleDataError("no_completed_bars")
    if len(closed) < 3:
        raise CandleDataError("insufficient_bars")
    meta = {
        "timeframe": str(interval),
        "as_of": cutoff.isoformat(),
        "bars_received": int(len(data)),
        "bars_closed": int(len(closed)),
        "forming_bars_excluded": int(forming_count),
        "first_bar_open": closed.index[0].isoformat(),
        "last_bar_open": closed.index[-1].isoformat(),
        "last_bar_close": (closed.index[-1] + delta).isoformat(),
        "volume_available": bool("Volume" in closed.columns and closed["Volume"].notna().any()),
    }
    return closed, meta


def _shape(row: pd.Series) -> dict[str, float]:
    o, h, low, c = (float(row[k]) for k in REQUIRED)
    span = h - low
    if span <= 0:
        span = max(abs(c) * 1e-12, 1e-12)
    body = abs(c - o)
    return {
        "range": span, "body": body, "body_pct": body / span,
        "upper": h - max(o, c), "lower": min(o, c) - low,
        "close_location": (c - low) / span,
        "bull": float(c > o), "bear": float(c < o),
    }


def _atr(data: pd.DataFrame, end: int, lookback: int) -> float:
    """ATR from bars strictly preceding the current pattern bar."""
    start = max(1, end - lookback)
    highs = data["High"].iloc[start:end].to_numpy(dtype=float)
    lows = data["Low"].iloc[start:end].to_numpy(dtype=float)
    previous = data["Close"].iloc[start - 1:end - 1].to_numpy(dtype=float)
    if len(highs) == 0:
        return 0.0
    true_ranges = np.maximum(highs - lows, np.maximum(np.abs(highs - previous), np.abs(lows - previous)))
    return float(np.mean(true_ranges))

def _trend(data: pd.DataFrame, end: int, config: CandleConfig) -> str:
    start = end - config.trend_lookback
    if start < 0:
        return "UNKNOWN"
    old = float(data["Close"].iloc[start])
    new = float(data["Close"].iloc[end - 1])
    if old <= 0:
        return "UNKNOWN"
    move = new / old - 1.0
    if move >= config.trend_min_move_pct:
        return "UP"
    if move <= -config.trend_min_move_pct:
        return "DOWN"
    return "SIDEWAYS"


def _event(code: str, label: str, direction: str, category: str,
           data: pd.DataFrame, end: int, count: int, details: dict,
           timeframe: str) -> dict:
    start = end - count
    return {
        "event_code": code,
        "name": label,
        "direction": direction,
        "category": category,
        "timeframe": timeframe,
        "bar_start": data.index[start].isoformat(),
        "bar_end": data.index[end - 1].isoformat(),
        "candle_count": count,
        "bar_close_time": (data.index[end - 1] + pd.Timedelta(timeframe)).isoformat(),
        "reference_close": float(data["Close"].iloc[end - 1]),
        "observed_at": (data.index[end - 1] + pd.Timedelta(timeframe)).isoformat(),
        "status": "OBSERVED",
        "confirmation_status": "PENDING",
        "details": details,
    }


def _detect_latest_candles(frame: pd.DataFrame, *, timeframe: str,
                   as_of: Any, config: CandleConfig | None = None) -> dict:
    """Return all pattern matches on the last completed bar, point-in-time.

    Bar timestamps denote bar OPEN. A bar is eligible only when open + interval
    <= as_of. No later bar is read for confirmation or outcome.
    """
    cfg = config or CandleConfig()
    if cfg.min_history < 3 or cfg.trend_lookback < 2 or cfg.atr_lookback < 2:
        raise CandleDataError("invalid_config_history")
    data, meta = _normalise(frame, timeframe, as_of, cfg)
    if len(data) < max(3, int(cfg.min_history)):
        raise CandleDataError("insufficient_history_for_config")
    n = len(data)
    i = n - 1
    current = _shape(data.iloc[i])
    prev = _shape(data.iloc[i - 1])
    two = _shape(data.iloc[i - 2])
    o, h, low, c = (float(data[k].iloc[i]) for k in REQUIRED)
    po, ph, pl, pc = (float(data[k].iloc[i - 1]) for k in REQUIRED)
    p2o, p2h, p2l, p2c = (float(data[k].iloc[i - 2]) for k in REQUIRED)
    trend = _trend(data, i, cfg)       # one-candle context
    trend2 = _trend(data, i - 1, cfg)  # context before a two-candle formation
    trend3 = _trend(data, i - 2, cfg)  # context before a three-candle formation
    events: list[dict] = []
    tf = str(timeframe)

    def add(code, label, direction, category, count, **details):
        events.append(_event(code, label, direction, category, data, n, count,
                             {"preceding_trend": _trend(data, n - count, cfg), **details}, tf))

    # One-candle geometry. Trend context classifies the same shape differently.
    if current["body_pct"] <= cfg.doji_body_max:
        add("DOJI", "Doji", "NEUTRAL", "INDECISION", 1,
            body_pct=current["body_pct"], close_location=current["close_location"])
    if (current["body_pct"] <= cfg.spinning_body_max
            and current["upper"] > current["range"] * .20
            and current["lower"] > current["range"] * .20):
        add("SPINNING_TOP", "Spinning Top", "NEUTRAL", "INDECISION", 1,
            body_pct=current["body_pct"])
    if (current["body_pct"] >= .90
            and current["upper"] <= current["range"] * cfg.small_wick_range_ratio
            and current["lower"] <= current["range"] * cfg.small_wick_range_ratio):
        add("MARUBOZU_BULL" if c > o else "MARUBOZU_BEAR",
            "Marubozu rialzista" if c > o else "Marubozu ribassista",
            "LONG" if c > o else "SHORT", "CONTINUATION", 1,
            body_pct=current["body_pct"])

    long_lower = current["lower"] >= cfg.long_wick_body_ratio * max(current["body"], current["range"] * .03)
    long_upper = current["upper"] >= cfg.long_wick_body_ratio * max(current["body"], current["range"] * .03)
    if long_lower and current["upper"] <= current["range"] * .30 and current["close_location"] >= .60:
        if trend == "DOWN":
            add("HAMMER", "Hammer", "LONG", "REVERSAL", 1, lower_wick_ratio=current["lower"] / max(current["body"], 1e-12))
        elif trend == "UP":
            add("HANGING_MAN", "Hanging Man", "SHORT", "REVERSAL", 1, lower_wick_ratio=current["lower"] / max(current["body"], 1e-12))
    if long_upper and current["lower"] <= current["range"] * .30 and current["close_location"] <= .40:
        if trend == "UP":
            add("SHOOTING_STAR", "Shooting Star", "SHORT", "REVERSAL", 1, upper_wick_ratio=current["upper"] / max(current["body"], 1e-12))
        elif trend == "DOWN":
            add("INVERTED_HAMMER", "Inverted Hammer", "LONG", "REVERSAL", 1, upper_wick_ratio=current["upper"] / max(current["body"], 1e-12))

    # Two-candle formations.
    prev_bull, prev_bear = pc > po, pc < po
    curr_bull, curr_bear = c > o, c < o
    prev_top, prev_bottom = max(po, pc), min(po, pc)
    curr_top, curr_bottom = max(o, c), min(o, c)
    prev_body = abs(pc - po)
    curr_body = abs(c - o)
    if prev_bear and curr_bull and curr_bottom <= prev_bottom and curr_top >= prev_top and curr_body >= prev_body * cfg.engulf_body_ratio_min:
        add("BULL_ENGULFING", "Bullish Engulfing", "LONG", "REVERSAL", 2)
    if prev_bull and curr_bear and curr_top >= prev_top and curr_bottom <= prev_bottom and curr_body >= prev_body * cfg.engulf_body_ratio_min:
        add("BEAR_ENGULFING", "Bearish Engulfing", "SHORT", "REVERSAL", 2)
    if prev_bear and curr_bull and curr_top < prev_top and curr_bottom > prev_bottom and curr_body <= prev_body * cfg.harami_body_ratio_max * max(prev_body, 1e-12):
        add("BULL_HARAMI", "Bullish Harami", "LONG", "REVERSAL", 2)
    if prev_bull and curr_bear and curr_top < prev_top and curr_bottom > prev_bottom and curr_body <= cfg.harami_body_ratio_max * max(prev_body, 1e-12):
        add("BEAR_HARAMI", "Bearish Harami", "SHORT", "REVERSAL", 2)
    midpoint_prev = (po + pc) / 2
    if trend2 == "DOWN" and prev_bear and curr_bull and o < pc and c > midpoint_prev and c < po:
        add("PIERCING_LINE", "Piercing Line", "LONG", "REVERSAL", 2)
    if trend2 == "UP" and prev_bull and curr_bear and o > pc and c < midpoint_prev and c > po:
        add("DARK_CLOUD_COVER", "Dark Cloud Cover", "SHORT", "REVERSAL", 2)
    prior_atr = _atr(data, i, cfg.atr_lookback)
    tolerance = prior_atr * cfg.tweezer_tolerance_atr
    if trend2 == "DOWN" and abs(low - pl) <= tolerance and curr_bull:
        add("TWEEZER_BOTTOM", "Tweezer Bottom", "LONG", "REVERSAL", 2, price_tolerance=tolerance)
    if trend2 == "UP" and abs(h - ph) <= tolerance and curr_bear:
        add("TWEEZER_TOP", "Tweezer Top", "SHORT", "REVERSAL", 2, price_tolerance=tolerance)

    # Three-candle formations. The first candle must establish direction.
    if trend3 == "DOWN" and p2c < p2o and two["body_pct"] >= .45 and prev["body_pct"] <= .35 and curr_bull and c >= (p2o + p2c) / 2:
        add("MORNING_STAR", "Morning Star", "LONG", "REVERSAL", 3)
    if trend3 == "UP" and p2c > p2o and two["body_pct"] >= .45 and prev["body_pct"] <= .35 and curr_bear and c <= (p2o + p2c) / 2:
        add("EVENING_STAR", "Evening Star", "SHORT", "REVERSAL", 3)
    if trend3 == "DOWN" and all(float(data["Close"].iloc[j]) > float(data["Open"].iloc[j]) for j in (i-2, i-1, i)) and all(float(data["Close"].iloc[j]) > float(data["Close"].iloc[j-1]) for j in (i-1, i)):
        add("THREE_WHITE_SOLDIERS", "Three White Soldiers", "LONG", "REVERSAL", 3)
    if trend3 == "UP" and all(float(data["Close"].iloc[j]) < float(data["Open"].iloc[j]) for j in (i-2, i-1, i)) and all(float(data["Close"].iloc[j]) < float(data["Close"].iloc[j-1]) for j in (i-1, i)):
        add("THREE_BLACK_CROWS", "Three Black Crows", "SHORT", "REVERSAL", 3)

    # Volume is context only; it never suppresses a geometrically valid pattern.
    if "Volume" in data.columns and data["Volume"].notna().sum() >= 5:
        baseline = float(data["Volume"].iloc[max(0, i-20):i].median())
        latest_volume = float(data["Volume"].iloc[i]) if pd.notna(data["Volume"].iloc[i]) else None
        volume_ratio = latest_volume / baseline if latest_volume is not None and baseline > 0 else None
    else:
        volume_ratio = None
    for event in events:
        event["details"]["volume_ratio"] = volume_ratio
        event["details"]["volume_context"] = "AVAILABLE" if volume_ratio is not None else "UNAVAILABLE"

    return {
        "engine_version": ENGINE_VERSION,
        "config": asdict(cfg),
        "series": meta,
        "events": events,
        "event_count": len(events),
        "status": "OBSERVED" if events else "NO_PATTERN",
        "lookahead_used": False,
    }



def detect_candles(frame: pd.DataFrame, *, timeframe: str,
                   as_of: Any, config: CandleConfig | None = None) -> dict:
    """Scan every eligible completed bar in the supplied history for patterns.

    The detector evaluates a rolling context window ending at each completed
    bar. This preserves point-in-time semantics while allowing CANDLE to find
    patterns from prior sessions, not only the latest bar. The caller supplies
    the historical M1 series (canonical M1WEEK for PREMIUM, or the provider's
    available 1m history for other listings) merged with today's online M1.
    """
    cfg = config or CandleConfig()
    closed, meta = _normalise(frame, timeframe, as_of, cfg)
    if len(closed) < max(3, int(cfg.min_history)):
        raise CandleDataError("insufficient_history_for_config")

    events = []
    window_size = max(3, int(cfg.min_history))
    for end in range(window_size, len(closed) + 1):
        window = closed.iloc[end - window_size:end]
        result = _detect_latest_candles(
            window, timeframe=timeframe, as_of=as_of, config=cfg
        )
        for event in result["events"]:
            event["history_scan_position"] = int(end - 1)
            events.append(event)

    # Stable chronological ordering, with all matches retained per bar.
    events.sort(key=lambda item: (item["bar_end"], item["event_code"]))
    meta["bars_scanned_for_patterns"] = max(0, len(closed) - window_size + 1)
    meta["pattern_scan_start"] = (
        closed.index[window_size - 1].isoformat() if len(closed) >= window_size else None
    )
    meta["pattern_scan_end"] = closed.index[-1].isoformat()
    return {
        "engine_version": ENGINE_VERSION,
        "config": asdict(cfg),
        "series": meta,
        "events": events,
        "event_count": len(events),
        "status": "OBSERVED" if events else "NO_PATTERN",
        "lookahead_used": False,
    }
