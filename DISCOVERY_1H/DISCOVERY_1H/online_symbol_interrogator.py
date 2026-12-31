"""Fresh, memory-only online interrogation through the project's Yahoo provider."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime
import math
import re
from typing import Iterable
import pandas as pd
import market_data_hub

_ALLOWED_INTERVALS = {
    "1m": ("7d", pd.Timedelta(minutes=1)),
    "5m": ("60d", pd.Timedelta(minutes=5)),
    "1h": ("60d", pd.Timedelta(minutes=15)),
    "1h": ("2y", pd.Timedelta(hours=1)),
    "60m": ("2y", pd.Timedelta(hours=1)),
    "1d": ("5y", pd.Timedelta(days=1)),
    "1wk": ("5y", pd.Timedelta(days=7)),
}
_SYMBOL_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.^=_-]{0,31}$")
_REQUIRED = ("Open", "High", "Low", "Close", "Volume")

class OnlineInterrogationError(ValueError):
    pass

@dataclass(frozen=True)
class OnlineFrame:
    symbol: str
    timeframe: str
    status: str
    frame: pd.DataFrame
    provider: str
    queried_at_utc: str
    first_bar_utc: str | None
    last_bar_open_utc: str | None
    last_bar_close_utc: str | None
    bars_received: int
    bars_closed: int
    duplicates_removed: int
    note: str

def normalize_symbol(symbol: str) -> str:
    value = str(symbol or "").strip().upper()
    if not value or not _SYMBOL_RE.fullmatch(value):
        raise OnlineInterrogationError("invalid_symbol")
    return value

def _validate_frame(raw, timeframe: str, now: pd.Timestamp):
    if not isinstance(raw, pd.DataFrame) or raw.empty:
        return pd.DataFrame(columns=_REQUIRED), 0
    if not isinstance(raw.index, pd.DatetimeIndex) or raw.index.tz is None:
        raise OnlineInterrogationError("provider_timezone_aware_datetime_index_required")
    frame = raw.copy(deep=True)
    frame.columns = [str(c).strip().title() for c in frame.columns]
    missing = [c for c in _REQUIRED if c not in frame.columns]
    if missing:
        raise OnlineInterrogationError("provider_missing_ohlcv:" + ",".join(missing))
    frame.index = frame.index.tz_convert("UTC")
    frame = frame.sort_index()
    duplicates = int(frame.index.duplicated(keep="last").sum())
    frame = frame.loc[~frame.index.duplicated(keep="last")]
    for col in _REQUIRED:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if frame[list(_REQUIRED)].isna().any().any():
        raise OnlineInterrogationError("provider_missing_or_non_numeric_ohlcv")
    values = frame.loc[:, _REQUIRED].to_numpy(dtype=float)
    if not all(math.isfinite(float(x)) for x in values.ravel()):
        raise OnlineInterrogationError("provider_non_finite_ohlcv")
    prices = frame[["Open", "High", "Low", "Close"]]
    if (prices <= 0).any().any() or (frame["Volume"] < 0).any():
        raise OnlineInterrogationError("provider_invalid_price_or_volume")
    if (frame["High"] < prices[["Open", "Close"]].max(axis=1)).any():
        raise OnlineInterrogationError("provider_high_below_body")
    if (frame["Low"] > prices[["Open", "Close"]].min(axis=1)).any():
        raise OnlineInterrogationError("provider_low_above_body")
    if (frame["High"] < frame["Low"]).any():
        raise OnlineInterrogationError("provider_invalid_range")
    delta = _ALLOWED_INTERVALS[timeframe][1]
    frame = frame.loc[frame.index + delta <= now].copy()
    return frame, duplicates

def interrogate_online(symbol: str, intervals: Iterable[str] = ("1d", "1h", "1m"),
                       *, now=None, auto_adjust: bool = False) -> dict[str, OnlineFrame]:
    """Always invoke the existing provider path, including for catalogued listings.

    Calls the same underlying provider adapter used by market_data_hub but
    bypasses its short-lived result cache so each scanner request attempts a
    fresh provider interrogation. Nothing is persisted.
    """
    ticker = normalize_symbol(symbol)
    stamp = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    if stamp.tzinfo is None:
        raise OnlineInterrogationError("now_must_be_timezone_aware")
    stamp = stamp.tz_convert("UTC")
    requested = tuple(dict.fromkeys(str(x).strip().lower() for x in intervals))
    if not requested:
        raise OnlineInterrogationError("at_least_one_interval_required")
    unknown = [x for x in requested if x not in _ALLOWED_INTERVALS]
    if unknown:
        raise OnlineInterrogationError("unsupported_intervals:" + ",".join(unknown))
    results = {}
    for timeframe in requested:
        period, delta = _ALLOWED_INTERVALS[timeframe]
        try:
            raw = market_data_hub._provider_history(
                ticker, period, timeframe,
                {"auto_adjust": auto_adjust, "prepost": False, "repair": False},
            )
            frame, duplicates = _validate_frame(raw, timeframe, stamp)
            status = "ONLINE_PROVIDER_ONLY" if not frame.empty else "ONLINE_NO_DATA"
            first = frame.index[0].isoformat() if not frame.empty else None
            last = frame.index[-1].isoformat() if not frame.empty else None
            close = (frame.index[-1] + delta).isoformat() if not frame.empty else None
            frame.attrs.update({
                "source": "Yahoo Finance via market_data_hub provider adapter",
                "provider": "yfinance", "data_status": status,
                "identity_status": "NOT_VERIFIED", "persistence": "MEMORY_ONLY",
                "timeframe": timeframe, "symbol": ticker,
                "queried_at_utc": stamp.isoformat(), "duplicates_removed": duplicates,
            })
            note = ("Feed online indicativo; identità listing non verificata; barre chiuse; "
                    "risultato volatile in memoria; nessuna persistenza."
                    if not frame.empty else "Provider senza barre chiuse utilizzabili.")
            results[timeframe] = OnlineFrame(
                ticker, timeframe, status, frame, "yfinance", stamp.isoformat(),
                first, last, close, len(raw) if isinstance(raw, pd.DataFrame) else 0,
                len(frame), duplicates, note,
            )
        except Exception as exc:
            results[timeframe] = OnlineFrame(
                ticker, timeframe, "ONLINE_ERROR", pd.DataFrame(columns=_REQUIRED),
                "yfinance", stamp.isoformat(), None, None, None, 0, 0, 0,
                "Interrogazione non riuscita: " + type(exc).__name__,
            )
    return results
