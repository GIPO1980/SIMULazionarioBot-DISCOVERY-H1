"""Shared, in-process market-data request cache for concurrent scanners.

All analysis modules call history() instead of opening independent Yahoo sessions.
Concurrent identical requests are coalesced; compatible requests share one wider
fetch and receive a period-sliced copy. This cache is disposable and never writes
to or edits the collector's immutable historical ledger.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from collections import OrderedDict

import pandas as pd

try:
    import yfinance as yf
except Exception:
    yf = None

_LOCK = threading.RLock()
_CACHE = OrderedDict()
_INFLIGHT = {}
# Keep this process-local cache small enough for the 512 MiB Render instance.
_CACHE_MAX_BYTES = 48 * 1024 * 1024
_CACHE_BYTES = 0
_TTL_SECONDS = {"1m": 20, "2m": 20, "5m": 30, "1h": 45, "30m": 60,
                "60m": 90, "1h": 90, "1d": 180, "1wk": 300, "1mo": 300}
_NEWS_CACHE = {}
_NEWS_INFLIGHT = {}
# Negative cache prevents repeated Yahoo requests for the same failed/empty
# symbol+interval across scanners even when their adjustment options differ.
_FAILURE_CACHE = {}
_FAILURE_TTL_SECONDS = 75
_PROVIDER_COOLDOWN_UNTIL = 0.0
_PROVIDER_COOLDOWN_SECONDS = 120


def _fetch_period(period, interval):
    p = str(period or "1mo").lower()
    if interval in {"1m", "2m"}:
        return "7d"
    if interval in {"5m", "1h", "30m"}:
        return "60d"
    if interval in {"60m", "1h"}:
        return "2y"
    if interval == "1wk":
        return "5y"
    if interval == "1mo":
        return "10y"
    if p in {"max", "10y", "5y"}:
        return p
    if interval == "1d":
        return "2y"
    if p in {"2y", "1y", "6mo", "3mo", "1mo", "5d", "1d", "ytd"}:
        return "2y" if interval == "1d" and p in {"1y", "6mo", "3mo", "1mo", "5d", "1d"} else p
    if p.endswith("d"):
        try:
            days = int(p[:-1])
            return "2y" if interval == "1d" and days <= 730 else ("60d" if interval in {"5m", "1h", "30m"} and days <= 60 else p)
        except ValueError:
            pass
    if p.endswith("mo"):
        try:
            months = int(p[:-2])
            return ("1y" if months <= 12 else "2y") if interval == "1d" else p
        except ValueError:
            pass
    if p.endswith("y"):
        return "2y" if interval == "1d" and p == "9mo" else p
    return p


def _period_delta(period):
    p = str(period or "1mo").lower()
    if p == "ytd":
        now = datetime.now(timezone.utc)
        return now - datetime(now.year, 1, 1, tzinfo=timezone.utc)
    if p == "max":
        return None
    try:
        if p.endswith("d"):
            return timedelta(days=int(p[:-1]))
        if p.endswith("wk"):
            return timedelta(weeks=int(p[:-2]))
        if p.endswith("mo"):
            return timedelta(days=30 * int(p[:-2]))
        if p.endswith("y"):
            return timedelta(days=365 * int(p[:-1]))
    except ValueError:
        pass
    return timedelta(days=30)


def _provider_history(symbol, period, interval, kwargs):
    if yf is None:
        return pd.DataFrame()
    return yf.Ticker(symbol).history(period=period, interval=interval, **kwargs)


def _freeze(value):
    try:
        hash(value)
        return value
    except TypeError:
        return repr(value)


def _frame_bytes(frame):
    """Estimate resident DataFrame payload, including deep object columns and index."""
    try:
        return int(frame.memory_usage(index=True, deep=True).sum())
    except Exception:
        return 0


def _cache_evict(now=None):
    """Expire stale entries and enforce a strict byte budget (LRU order)."""
    global _CACHE_BYTES
    now = time.monotonic() if now is None else now
    for key in list(_CACHE):
        created, frame, size = _CACHE[key]
        ttl = _TTL_SECONDS.get(key[1], 60)
        if now - created > ttl:
            _CACHE_BYTES -= size
            del _CACHE[key]
    while _CACHE and _CACHE_BYTES > _CACHE_MAX_BYTES:
        _, (_, _, size) = _CACHE.popitem(last=False)
        _CACHE_BYTES -= size
    _CACHE_BYTES = max(0, _CACHE_BYTES)


def history(symbol, period="1mo", interval="1d", **kwargs):
    """Fetch once per symbol/interval/options and return a defensive sliced copy."""
    global _PROVIDER_COOLDOWN_UNTIL
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return pd.DataFrame()
    fetch_period = _fetch_period(period, interval)
    # Timeout and action-column flags do not change OHLCV; normalize them so
    # scanner-specific timeout settings still share the same market request.
    semantic = {"auto_adjust": kwargs.get("auto_adjust", True),
                "prepost": kwargs.get("prepost", False),
                "repair": kwargs.get("repair", False)}
    options = tuple(sorted((str(k), _freeze(v)) for k, v in semantic.items()))
    key = (symbol, interval, fetch_period, options)
    failure_key = (symbol, interval, fetch_period)
    now = time.monotonic()

    while True:
        with _LOCK:
            now = time.monotonic()
            _cache_evict(now)
            cached = _CACHE.get(key)
            if cached:
                _CACHE.move_to_end(key)
                frame = cached[1].copy(deep=True)
                break
            failure_until = _FAILURE_CACHE.get(failure_key, 0.0)
            if now < _PROVIDER_COOLDOWN_UNTIL or now < failure_until:
                logging.debug("Yahoo cooldown/negative cache suppresses %s/%s", symbol, interval)
                return pd.DataFrame()
            if failure_until:
                _FAILURE_CACHE.pop(failure_key, None)
            event = _INFLIGHT.get(key)
            if event is None:
                event = threading.Event()
                _INFLIGHT[key] = event
                owner = True
            else:
                owner = False
        if owner:
            try:
                frame = _provider_history(symbol, fetch_period, interval, kwargs)
                if frame is None:
                    frame = pd.DataFrame()
                with _LOCK:
                    global _CACHE_BYTES
                    if frame.empty:
                        _FAILURE_CACHE[failure_key] = time.monotonic() + _FAILURE_TTL_SECONDS
                    else:
                        _FAILURE_CACHE.pop(failure_key, None)
                    size = _frame_bytes(frame)
                    # Oversized single frames are returned but never retained.
                    if 0 < size <= _CACHE_MAX_BYTES:
                        previous = _CACHE.pop(key, None)
                        if previous:
                            _CACHE_BYTES -= previous[2]
                        _CACHE[key] = (time.monotonic(), frame, size)
                        _CACHE_BYTES += size
                        _cache_evict()
            except Exception as exc:
                with _LOCK:
                    now_failed = time.monotonic()
                    _FAILURE_CACHE[failure_key] = now_failed + _FAILURE_TTL_SECONDS
                    message = (type(exc).__name__ + " " + str(exc)).lower()
                    if any(token in message for token in ("429", "too many requests", "rate limit",
                                                          "crumb", "unauthorized")):
                        _PROVIDER_COOLDOWN_UNTIL = max(
                            _PROVIDER_COOLDOWN_UNTIL,
                            now_failed + _PROVIDER_COOLDOWN_SECONDS,
                        )
                        logging.warning("Yahoo throttle/auth failure; provider cooldown activated for %ss",
                                        _PROVIDER_COOLDOWN_SECONDS)
                    _INFLIGHT.pop(key, None)
                    event.set()
                raise
            with _LOCK:
                _INFLIGHT.pop(key, None)
                event.set()
            frame = frame.copy(deep=True)
            break
        event.wait(timeout=45)
        now = time.monotonic()

    delta = _period_delta(period)
    if delta is not None and not frame.empty:
        try:
            index = pd.DatetimeIndex(frame.index)
            end = index.max()
            start = end - delta
            frame = frame.loc[index >= start].copy()
        except Exception as exc:
            logging.debug("Market cache period slice skipped for %s: %s", symbol, type(exc).__name__)
    return frame


def clear_cache():
    """Test/diagnostic helper; does not touch any persistent market history."""
    global _CACHE_BYTES, _PROVIDER_COOLDOWN_UNTIL
    with _LOCK:
        _CACHE.clear()
        _CACHE_BYTES = 0
        _NEWS_CACHE.clear()
        _FAILURE_CACHE.clear()
        _PROVIDER_COOLDOWN_UNTIL = 0.0


def cache_info():
    with _LOCK:
        _cache_evict()
        return {"entries": len(_CACHE), "inflight": len(_INFLIGHT),
                "symbols": len({key[0] for key in _CACHE}),
                "bytes": _CACHE_BYTES, "max_bytes": _CACHE_MAX_BYTES}


def _provider_news(symbol):
    if yf is None:
        return []
    return yf.Ticker(symbol).news or []


def news(symbol):
    """Share raw news retrieval between LONG/SHORT and other concurrent scans."""
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return []
    now = time.monotonic()
    while True:
        with _LOCK:
            cached = _NEWS_CACHE.get(symbol)
            if cached and now - cached[0] <= 300:
                return list(cached[1])
            event = _NEWS_INFLIGHT.get(symbol)
            if event is None:
                event = threading.Event()
                _NEWS_INFLIGHT[symbol] = event
                owner = True
            else:
                owner = False
        if owner:
            try:
                items = _provider_news(symbol)
            except Exception:
                with _LOCK:
                    _NEWS_INFLIGHT.pop(symbol, None)
                    event.set()
                raise
            with _LOCK:
                _NEWS_CACHE[symbol] = (time.monotonic(), list(items or []))
                _NEWS_INFLIGHT.pop(symbol, None)
                event.set()
            return list(items or [])
        event.wait(timeout=45)
        now = time.monotonic()
