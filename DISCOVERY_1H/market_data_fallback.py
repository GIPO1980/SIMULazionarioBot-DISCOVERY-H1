"""Fallback EOD market history for Yahoo outages.

Stooq is used only for daily OHLCV. We never relabel end-of-day bars as
intraday or use Google Finance page scraping as if it were a supported API.
"""
from __future__ import annotations
import io
import logging
import threading
import time
from urllib.parse import quote

import pandas as pd
import requests

_CACHE = {}
_LOCK = threading.Lock()
_TTL = 15 * 60


def stooq_symbol(symbol: str) -> str | None:
    raw = str(symbol or "").strip().upper()
    if not raw or "=" in raw or raw.endswith("=X") or raw.endswith("=F"):
        return None
    if raw.startswith("^"):
        return raw.lower()
    if raw.endswith(".MI"):
        raw = raw[:-3] + ".IT"
    elif raw.endswith(".PA"):
        raw = raw[:-3] + ".FR"
    elif raw.endswith(".AS"):
        raw = raw[:-3] + ".NL"
    elif raw.endswith(".L"):
        raw = raw[:-2] + ".UK"
    elif raw.endswith(".NS"):
        raw = raw[:-3] + ".IN"
    elif raw.endswith(".SS") or raw.endswith(".SZ"):
        return None
    elif "." not in raw:
        raw += ".US"
    elif not raw.endswith((".US", ".UK", ".DE", ".FR", ".JP", ".CA", ".AU", ".IT", ".NL", ".IN")):
        # Yahoo class-share notation BRK.B -> Stooq BRK-B.US.
        base, klass = raw.rsplit(".", 1)
        if len(klass) == 1 and klass.isalpha():
            raw = f"{base}-{klass}.US"
    return raw.lower()


def stooq_daily(symbol: str, min_rows: int = 35):
    """Return normalized daily OHLCV or None. Successful and failed lookups are briefly cached."""
    ticker = stooq_symbol(symbol)
    if not ticker:
        return None
    key = ticker
    now = time.monotonic()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < _TTL:
            frame = cached[1]
            if frame is None:
                return None
            if len(frame) >= min_rows:
                return frame.copy()
    frame = None
    try:
        url = "https://stooq.com/q/d/l/?s=" + quote(ticker, safe=".-^") + "&i=d"
        response = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        data = pd.read_csv(io.StringIO(response.text))
        if not data.empty and "Date" in data:
            data["Date"] = pd.to_datetime(data["Date"], errors="coerce")
            data = data.dropna(subset=["Date"]).set_index("Date").sort_index()
            data.columns = [str(c).title() for c in data.columns]
            required = ["Open", "High", "Low", "Close", "Volume"]
            if all(c in data.columns for c in required):
                frame = data[required].apply(pd.to_numeric, errors="coerce")
                frame = frame.dropna(subset=["Open", "High", "Low", "Close"])
                if len(frame) >= min_rows:
                    last_date=pd.Timestamp(frame.index[-1]).normalize()
                    today=pd.Timestamp.now(tz="UTC").normalize().tz_localize(None)
                    age_days=(today-last_date).days
                    if age_days > 14 or age_days < 0:
                        frame=None
                    else:
                        frame.attrs["source"] = "Stooq EOD (fallback)"
                        frame.attrs["provider"] = "Stooq"
                else:
                    frame = None
    except Exception as exc:
        logging.debug("Stooq fallback %s unavailable (%s)", symbol, type(exc).__name__)
    with _LOCK:
        _CACHE[key] = (now, frame.copy() if frame is not None else None)
    return frame


def daily_fallback(symbol: str, min_rows: int = 35):
    """Safe wrapper used by scanners: daily backup only, no fabricated intraday."""
    return stooq_daily(symbol, min_rows=min_rows)
