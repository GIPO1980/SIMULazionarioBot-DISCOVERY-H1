"""PREMIUM archive history + online 1m session data; non-PREMIUM online history.

Online frames are request-scoped and memory-only. PREMIUM historical data comes
from the read-only MSCYF tables; other symbols use provider history (5y Daily,
up to 2y hourly) plus the same fresh 1m interrogation used for every symbol.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd

from online_symbol_interrogator import interrogate_online

_OHLCV = ["Open", "High", "Low", "Close", "Volume"]
_HISTORICAL_INTERVALS = {"1d", "1h", "60m", "1wk"}


def _premium_catalog_symbols():
    path = Path(__file__).resolve().parent / "data" / "premium_underlyings.csv"
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            return {
                str(row.get("master_ticker") or "").strip().upper()
                for row in csv.DictReader(stream)
                if str(row.get("master_ticker") or "").strip()
            }
    except Exception:
        return set()


def _canonical_frame(rows):
    if not rows:
        return pd.DataFrame(columns=_OHLCV)
    frame = pd.DataFrame(rows)
    if "timestamp" not in frame:
        return pd.DataFrame(columns=_OHLCV)
    frame.index = pd.to_datetime(frame.pop("timestamp"), utc=True, errors="coerce")
    frame = frame.loc[~frame.index.isna()].sort_index()
    frame = frame.rename(columns={
        "open": "Open", "high": "High", "low": "Low",
        "close": "Close", "volume": "Volume",
    })
    missing = [column for column in _OHLCV if column not in frame.columns]
    if missing:
        return pd.DataFrame(columns=_OHLCV)
    frame = frame.loc[:, _OHLCV].apply(pd.to_numeric, errors="coerce").dropna()
    frame = frame.loc[~frame.index.duplicated(keep="last")]
    frame.attrs.update({"source": "MSCYF_CANONICAL", "persistence": "READ_ONLY"})
    return frame


def _merge_recent(canonical, online):
    """Online closed bars win timestamp conflicts in the returned memory frame."""
    base = _canonical_frame(canonical)
    if online is None or online.empty:
        base.attrs.update({"freshness": "HISTORICAL_ONLY"})
        return base
    recent = online.loc[:, [c for c in _OHLCV if c in online.columns]].copy()
    merged = pd.concat([base, recent]).sort_index()
    merged = merged.loc[~merged.index.duplicated(keep="last")]
    merged.attrs.update({
        "source": "MSCYF_CANONICAL_PLUS_ONLINE" if not base.empty else "ONLINE_PROVIDER_ONLY",
        "freshness": "ONLINE_UPDATED_IN_MEMORY",
        "online_persistence": "MEMORY_ONLY",
    })
    return merged


def _resample_ohlcv(frame, minutes: int, now=None):
    """Derive closed 5m/1h candles from 1m; never synthesize missing minutes."""
    if frame is None or frame.empty:
        return pd.DataFrame(columns=_OHLCV)
    data = frame.loc[:, _OHLCV].sort_index()
    result = data.resample(
        f"{minutes}min", label="left", closed="left", origin="start_day"
    ).agg({
        "Open": "first", "High": "max", "Low": "min",
        "Close": "last", "Volume": "sum",
    })
    counts = data["Close"].resample(
        f"{minutes}min", label="left", closed="left", origin="start_day"
    ).count()
    # A candle is retained only when all constituent minutes exist and it is closed.
    stamp = pd.Timestamp(now) if now is not None else pd.Timestamp.now(tz="UTC")
    if stamp.tzinfo is None:
        raise ValueError("now_must_be_timezone_aware")
    stamp = stamp.tz_convert("UTC")
    expected = minutes
    complete = counts.eq(expected) & (result.index + pd.Timedelta(minutes=minutes) <= stamp)
    result = result.loc[complete].dropna(subset=["Open", "High", "Low", "Close"])
    result.attrs.update({
        "source": f"DERIVED_FROM_1M_{minutes}M",
        "persistence": "MEMORY_ONLY",
        "missing_minutes_not_filled": True,
    })
    return result


def _weekly_from_daily(daily):
    if daily is None or daily.empty:
        return pd.DataFrame(columns=_OHLCV)
    weekly = daily.loc[:, _OHLCV].resample("W-FRI").agg({
        "Open": "first", "High": "max", "Low": "min",
        "Close": "last", "Volume": "sum",
    }).dropna(subset=["Open", "High", "Low", "Close"])
    # The current, potentially incomplete week is not a closed weekly candle.
    if len(weekly) and weekly.index[-1] + pd.Timedelta(days=2) > pd.Timestamp.now(tz="UTC"):
        weekly = weekly.iloc[:-1]
    weekly.attrs.update({"source": "DERIVED_FROM_DAILY", "persistence": "MEMORY_ONLY"})
    return weekly


class MSCYFHybridOrchestrator:
    def __init__(self, bridge=None):
        self.bridge = bridge
        self.bridge_error = None
        if self.bridge is None:
            try:
                self.bridge = MSCYFScannerBridge()
            except Exception as exc:
                # A non-PREMIUM ticker must remain analyzable without local MSCYF files.
                self.bridge_error = type(exc).__name__

    def load(self, ticker: str, *, intervals=("1m",), start=None, end=None,
             daily_timeframe="1d", now=None):
        """Use MSCYF history only for uniquely resolved PREMIUM listings.

        Every symbol is interrogated online for 1m. Non-PREMIUM symbols also
        receive an online historical snapshot: 5y Daily and up to 2y hourly.
        """
        symbol = str(ticker).strip().upper()
        resolved = (
            self.bridge.resolve(symbol) if self.bridge is not None else
            {"status": "NOT_FOUND", "ticker": symbol, "listing_id": None, "matches": []}
        )
        listing_id = resolved.get("listing_id") if resolved.get("status") == "RESOLVED" else None
        catalogued_premium = symbol in _premium_catalog_symbols()
        # MSCYF tables are the PREMIUM perimeter. Ambiguous table matches are
        # never silently reclassified as online-only symbols.
        is_premium = bool(listing_id) or catalogued_premium or resolved.get("status") == "AMBIGUOUS"
        premium_history_available = bool(listing_id and self.bridge is not None)

        requested = {str(value).strip().lower() for value in intervals if str(value).strip()}
        requested.add("1m")
        if not is_premium:
            requested.update(("1d", "1h"))
        else:
            requested.difference_update(_HISTORICAL_INTERVALS)
            requested.add("1m")

        online = (
            interrogate_online(symbol, tuple(sorted(requested)))
            if now is None else
            interrogate_online(symbol, tuple(sorted(requested)), now=now)
        )
        online_frames = {tf: item.frame for tf, item in online.items()}

        bundle = None
        if premium_history_available:
            bundle = self.bridge.get_bundle(
                listing_id, start, end, daily_timeframe
            )
            daily = _canonical_frame(bundle.get("daily"))
            hourly = _canonical_frame(bundle.get("hourly"))
            history_source = "MSCYF_MEGA"
        elif is_premium:
            # Fail closed: a PREMIUM ticker must not fall back to online history
            # when the certified MEGA archive or unique listing is unavailable.
            daily = pd.DataFrame(columns=_OHLCV)
            hourly = pd.DataFrame(columns=_OHLCV)
            daily.attrs.update({"source": "MSCYF_UNAVAILABLE"})
            hourly.attrs.update({"source": "MSCYF_UNAVAILABLE"})
            history_source = "MSCYF_UNAVAILABLE"
        else:
            daily = online_frames.get("1d", pd.DataFrame(columns=_OHLCV)).copy()
            hourly = online_frames.get("1h", pd.DataFrame(columns=_OHLCV)).copy()
            daily.attrs.update({"source": "ONLINE_PROVIDER", "persistence": "MEMORY_ONLY"})
            hourly.attrs.update({"source": "ONLINE_PROVIDER", "persistence": "MEMORY_ONLY"})
            history_source = "ONLINE_PROVIDER"

        canonical_m1 = bundle.get("m1_canonical", []) if bundle else []
        m1 = _merge_recent(canonical_m1, online_frames.get("1m"))
        weekly = _weekly_from_daily(daily)
        frames = {
            "1d": daily,
            "1h": hourly,
            "1wk": weekly,
            "1m": m1,
            "5m": _resample_ohlcv(m1, 5, now),
            "1h": _resample_ohlcv(m1, 15, now),
        }

        online_status = {tf: item.status for tf, item in online.items()}
        one_minute_status = online_status.get("1m", "ONLINE_NOT_REQUESTED")
        return {
            "ticker": symbol,
            "universe": "PREMIUM" if is_premium else "NON_PREMIUM",
            "resolver_status": resolved.get("status", "NOT_CHECKED"),
            "identity_status": (
                resolved.get("identity_status", "IDENTITY_UNKNOWN")
                if is_premium else "NOT_VERIFIED"
            ),
            "listing_id": listing_id,
            "canonical_bundle": bundle,
            "history_source": history_source,
            "history_status": "AVAILABLE" if not daily.empty else
                              "PREMIUM_ARCHIVE_UNAVAILABLE" if is_premium else "ONLINE_NO_HISTORY",
            "daily": daily,
            "hourly": hourly,
            "weekly": weekly,
            "m1": m1,
            "frames": frames,
            "online": online,
            "online_status": online_status,
            "today_1m_status": one_minute_status,
            "freshness": (
                "ONLINE_1M_UPDATED_IN_MEMORY"
                if one_minute_status == "ONLINE_PROVIDER_ONLY" else
                "ONLINE_NO_DATA" if one_minute_status == "ONLINE_NO_DATA" else
                "ONLINE_ERROR" if one_minute_status == "ONLINE_ERROR" else
                "ONLINE_NOT_CONFIRMED"
            ),
            "persistence": "MEMORY_ONLY",
            "bridge_error": self.bridge_error,
        }

    def close(self):
        if self.bridge is not None:
            self.bridge.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
