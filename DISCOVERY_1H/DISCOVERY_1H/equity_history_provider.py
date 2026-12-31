"""Read the append-only USA intraday ledger and build complete OHLCV bars.

Render's build filter intentionally ignores data/** to avoid redeploying on every
collector commit. The provider can read the private USA ledger through the
authenticated GitHub Contents API once per minute when EQUITY_US_HISTORY_TOKEN
is configured; the deployed local snapshot is a fail-safe fallback. Explicit
custom history_path values are always local for deterministic tests/offline use.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parent
HISTORY = Path(os.getenv("EQUITY_US_RECENT_HISTORY_PATH", ROOT / "data/equity_price_history_us_recent.jsonl"))
REMOTE_URL = os.getenv(
    "EQUITY_US_HISTORY_URL",
    "https://api.github.com/repos/GIPO1980/simulazionario-bot/contents/data/equity_price_history_us_recent.jsonl?ref=main",
)
REMOTE_TOKEN = os.getenv("EQUITY_US_HISTORY_TOKEN", "")
_CACHE_LOCK = threading.RLock()
_CACHE_KEY = None
_CACHE_FRAMES = {}
_REMOTE_ETAG = None
_REMOTE_BODY = None
_BASE_MINUTES = {"5m": 5, "1h": 15, "1h": 60}
_MAX_AGE_MINUTES = {"5m": 30, "1h": 45, "1h": 90}


def _utc_now(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _read_ledger(path, now_utc, use_remote):
    global _CACHE_KEY, _CACHE_FRAMES, _REMOTE_ETAG, _REMOTE_BODY
    minute = now_utc.strftime("%Y%m%d%H%M")
    if use_remote and REMOTE_URL and REMOTE_TOKEN:
        key = ("remote", REMOTE_URL, minute)
        with _CACHE_LOCK:
            if key == _CACHE_KEY:
                return _CACHE_FRAMES, "GitHub authenticated USA append-only ledger"
        try:
            headers = {
                "Authorization": "Bearer " + REMOTE_TOKEN,
                "Accept": "application/vnd.github.raw",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            if _REMOTE_ETAG:
                headers["If-None-Match"] = _REMOTE_ETAG
            response = requests.get(REMOTE_URL, headers=headers, timeout=10)
            if response.status_code == 304 and _REMOTE_BODY is not None:
                content = _REMOTE_BODY
            else:
                response.raise_for_status()
                content = response.text
                _REMOTE_ETAG = response.headers.get("ETag")
                _REMOTE_BODY = content
            source = "GitHub authenticated USA append-only ledger"
        except Exception as exc:
            logging.warning("USA ledger remote read failed; local snapshot fallback: %s", type(exc).__name__)
            content = None
            source = "GitHub authenticated USA append-only ledger (failed)"
    else:
        content = None
        source = "local USA append-only ledger"

    if content is None:
        if not path.exists():
            return {}, source + " (unavailable)"
        stat = path.stat()
        key = ("local", str(path.resolve()), stat.st_mtime_ns, stat.st_size, minute)
        with _CACHE_LOCK:
            if key == _CACHE_KEY:
                return _CACHE_FRAMES, "local USA append-only ledger (fallback)"
        content = path.read_text(encoding="utf-8")
        source = "local USA append-only ledger (fallback)" if use_remote else "local USA append-only ledger"

    cutoff = pd.Timestamp(now_utc) - pd.Timedelta(days=14)
    grouped = {}
    for raw in content.splitlines():
        try:
            item = json.loads(raw)
            ticker = str(item.get("ticker", "")).upper()
            if not ticker or item.get("interval") != "5m" or item.get("baseline") == "YEAR_ZERO":
                continue
            if item.get("source") != "Yahoo Finance (yfinance)":
                continue
            if not all(item.get(k) is not None for k in ("open", "high", "low", "price", "quote_time")):
                continue
            stamp = pd.Timestamp(item["quote_time"])
            stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
            if stamp + pd.Timedelta(minutes=5) > pd.Timestamp(now_utc) or stamp < cutoff:
                continue
            row = {
                "Open": float(item["open"]), "High": float(item["high"]),
                "Low": float(item["low"]), "Close": float(item["price"]),
                "Volume": float(item["volume"]) if item.get("volume") is not None else float("nan"),
            }
            if min(row["Open"], row["High"], row["Low"], row["Close"]) <= 0:
                continue
            if row["High"] < max(row["Open"], row["Close"]) or row["Low"] > min(row["Open"], row["Close"]):
                continue
            grouped.setdefault(ticker, []).append((stamp, row))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            continue

    frames = {}
    for ticker, rows in grouped.items():
        frame = pd.DataFrame([row for _, row in rows], index=pd.DatetimeIndex([stamp for stamp, _ in rows]))
        frame = frame[~frame.index.duplicated(keep="last")].sort_index()
        frame.attrs.update(source=source, base_interval="5m")
        frames[ticker] = frame
    with _CACHE_LOCK:
        _CACHE_KEY = key
        _CACHE_FRAMES = frames
    return frames, source


def load_5m(symbol: str, history_path=HISTORY, now=None) -> pd.DataFrame:
    """Load complete, closed OHLCV 5m observations; never synthesize missing OHLC."""
    ticker = str(symbol or "").strip().upper()
    if not ticker:
        return pd.DataFrame()
    path = Path(history_path)
    use_remote = bool(REMOTE_URL and REMOTE_TOKEN) and path.resolve() == HISTORY.resolve()
    frames, _ = _read_ledger(path, _utc_now(now), use_remote)
    frame = frames.get(ticker)
    return frame.copy(deep=True) if frame is not None else pd.DataFrame()


def history(symbol: str, interval="5m", min_rows=8, history_path=HISTORY, now=None):
    """Return ledger-native 5m or fully populated 1h/1h bars; otherwise None."""
    if interval not in _BASE_MINUTES:
        return None
    base = load_5m(symbol, history_path=history_path, now=now)
    if base.empty:
        return None
    if interval == "5m":
        result = base
    else:
        minutes = _BASE_MINUTES[interval]
        expected = minutes // 5
        rule = "1 hour" if interval == "1h" else "1h"
        # US equities start at 09:30 New York; align buckets to :30 UTC in both DST regimes.
        grouped = base.resample(rule, label="left", closed="left", origin="start_day", offset="30min")
        counts = grouped["Close"].count()
        result = grouped.agg({
            "Open": "first", "High": "max", "Low": "min", "Close": "last",
            "Volume": lambda values: values.sum(min_count=expected),
        })
        result = result.loc[counts == expected].dropna(subset=["Open", "High", "Low", "Close"])
        result = result.loc[result.index + pd.Timedelta(minutes=minutes) <= pd.Timestamp(_utc_now(now))]
        base_source = base.attrs.get("source", "USA append-only ledger")
        result.attrs.update(source=f"{base_source} (aggregated {interval} from complete 5m bars)", base_interval="5m")
    if len(result) < int(min_rows):
        return None
    result = result.copy()
    result.attrs.update(source=result.attrs.get("source", base.attrs.get("source", "USA append-only ledger")), base_interval="5m")
    age = (pd.Timestamp(_utc_now(now)) - (pd.Timestamp(result.index[-1]) + pd.Timedelta(minutes=_BASE_MINUTES[interval]))).total_seconds() / 60
    if age < 0 or age > _MAX_AGE_MINUTES[interval]:
        return None
    return result
