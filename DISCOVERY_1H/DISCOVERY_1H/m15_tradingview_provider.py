"""Strict TradingView SDK 0.5.0 historical H1 adapter.

This module performs a provider request only when fetch_closed_H1 is called.
Importing it, inspecting version, or constructing a request plan is network-free.
It never writes Market Fabric or MEGA.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from importlib.metadata import PackageNotFoundError, version
import math
from typing import Any, Callable
from zoneinfo import ZoneInfo
import re

PROVIDER_ID = "tradingview_sdk_0_5_0"
SDK_DISTRIBUTION = "tradingview-sdk"
SDK_VERSION = "0.5.0"
H1_RESOLUTION = "15"
H1_DURATION = timedelta(minutes=15)
DEFAULT_H1_START_UTC = datetime(2026, 8, 16, tzinfo=timezone.utc)

class ProviderContractError(RuntimeError): pass

@dataclass(frozen=True)
class ProviderRequest:
    listing_id: str
    provider_symbol: str
    tradingview_symbol: str
    start_utc: datetime
    end_utc: datetime
    resolution: str = H1_RESOLUTION

    def validate(self) -> None:
        if not self.listing_id.strip() or not self.provider_symbol.strip():
            raise ProviderContractError("explicit_listing_and_provider_symbol_required")
        if not self.tradingview_symbol.strip():
            raise ProviderContractError("certified_tradingview_symbol_required")
        if self.start_utc.tzinfo is None or self.end_utc.tzinfo is None:
            raise ProviderContractError("timezone_aware_range_required")
        if self.start_utc >= self.end_utc:
            raise ProviderContractError("invalid_requested_range")
        if self.resolution != H1_RESOLUTION:
            raise ProviderContractError("only_H1_resolution_is_archived")

def installed_sdk_version() -> str:
    try:
        return version(SDK_DISTRIBUTION)
    except PackageNotFoundError as exc:
        raise ProviderContractError("tradingview_sdk_not_installed") from exc

def build_historical_request(
    identity: dict[str, Any], *,
    window_start_utc: datetime = DEFAULT_H1_START_UTC,
    as_of_utc: datetime | None = None,
) -> ProviderRequest:
    """Create the canonical historical H1 request from 2026-08-16 UTC."""
    if str(identity.get("status", "")).upper() != "VERIFIED":
        raise ProviderContractError("unverified_identity_is_not_acquisition_eligible")
    symbol = str(identity.get("tradingview_symbol") or "").strip()
    if not symbol:
        raise ProviderContractError("certified_tradingview_symbol_required")
    now = as_of_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or window_start_utc.tzinfo is None:
        raise ProviderContractError("timezone_aware_range_required")
    now = now.astimezone(timezone.utc)
    start = window_start_utc.astimezone(timezone.utc)
    request = ProviderRequest(
        listing_id=str(identity.get("canonical_listing_id") or "").strip(),
        provider_symbol=str(identity.get("provider_symbol") or "").strip(),
        tradingview_symbol=symbol,
        start_utc=start,
        end_utc=now,
    )
    request.validate()
    return request

def _bar_field(bar: Any, name: str):
    value = getattr(bar, name, None)
    if value is None:
        raise ProviderContractError("sdk_bar_missing_" + name)
    return value

def normalize_barset(barset: Any, request: ProviderRequest, *, as_of_utc: datetime) -> dict[str, Any]:
    """Normalize and validate complete, closed OHLCV bars from the SDK BarSet."""
    request.validate()
    if getattr(barset, "symbol", None) not in {request.tradingview_symbol, request.provider_symbol}:
        raise ProviderContractError("provider_returned_unexpected_symbol")
    raw = getattr(barset, "raw", {}) or {}
    if raw.get("truncated") is True:
        raise ProviderContractError("provider_returned_truncated_history")
    bars = []
    previous = None
    cutoff = as_of_utc.astimezone(timezone.utc)
    session_timezone = str(getattr(barset, "timezone", "") or "")
    session_hours = str(getattr(barset, "session", "") or "")
    session_match = re.fullmatch(r"(\d{4})-(\d{4})", session_hours)
    session_zone = None
    if session_match:
        try: session_zone = ZoneInfo(session_timezone)
        except Exception: session_zone = None
    def _session_id(opened):
        if session_zone is None or session_match is None: return None
        local=opened.astimezone(session_zone)
        start_h,start_m=int(session_match.group(1)[:2]),int(session_match.group(1)[2:])
        end_h,end_m=int(session_match.group(2)[:2]),int(session_match.group(2)[2:])
        start_min=start_h*60+start_m; end_min=end_h*60+end_m
        local_min=local.hour*60+local.minute
        if start_min==end_min: return None
        if start_min>end_min and local_min<=end_min:
            return (local.date()-timedelta(days=1)).isoformat()
        return local.date().isoformat()
    for bar in barset:
        stamp = _bar_field(bar, "datetime")
        if not isinstance(stamp, datetime):
            raise ProviderContractError("sdk_bar_datetime_not_datetime")
        if stamp.tzinfo is None:
            raise ProviderContractError("sdk_bar_datetime_naive")
        opened = stamp.astimezone(timezone.utc)
        closed = opened + H1_DURATION
        if opened < request.start_utc or opened >= request.end_utc:
            continue
        if closed > cutoff:
            continue
        if previous is not None and opened <= previous:
            raise ProviderContractError("provider_bars_duplicate_or_unordered")
        previous = opened
        values = {key: float(_bar_field(bar, key)) for key in ("open", "high", "low", "close", "volume")}
        o,h,l,c,v = (values[k] for k in ("open","high","low","close","volume"))
        if not all(math.isfinite(value) for value in (o,h,l,c,v)) or v < 0 or h < max(o,c,l) or l > min(o,c,h):
            raise ProviderContractError("provider_bar_invalid_ohlcv")
        bars.append({
            "timestamp_utc": opened.isoformat(),
            "bar_open_time_utc": opened.isoformat(),
            "bar_close_time_utc": closed.isoformat(),
            "open": o, "high": h, "low": l, "close": c, "volume": v,
            "session_id": _session_id(opened),
            "is_closed": True,
            "closed": True,
        })
    if not bars:
        raise ProviderContractError("provider_returned_no_closed_H1_bars")
    return {
        "listing_id": request.listing_id,
        "provider": "tradingview-sdk",
        "provider_id": PROVIDER_ID,
        "provider_version": SDK_VERSION,
        "provider_symbol": request.provider_symbol,
        "tradingview_symbol": request.tradingview_symbol,
        "session_timezone": session_timezone or None,
        "session_hours": session_hours or None,
        "timeframe": "1h",
        "requested_start_utc": request.start_utc.isoformat(),
        "requested_end_utc": request.end_utc.isoformat(),
        "first_bar_open_utc": bars[0]["bar_open_time_utc"],
        "last_bar_close_utc": bars[-1]["bar_close_time_utc"],
        "bar_count": len(bars),
        "bars": bars,
        "provider_raw_truncated": False,
        "all_bars_closed": True,
    }

def fetch_closed_H1(identity: dict[str, Any], since_utc: datetime | None = None,
                     until_utc: datetime | None = None, *, start_utc: datetime | None = None,
                     end_utc: datetime | None = None,
                     client_factory: Callable[[], Any] | None = None) -> dict[str, Any]:
    """Fetch one verified listing's H1 history; no persistence side effects.

    Accepts the project provider-contract positional names and the acquisition
    staging keyword aliases. No persistence or MEGA side effects occur here.
    """
    start_utc = since_utc or start_utc
    end_utc = until_utc or end_utc
    if start_utc is None or end_utc is None:
        raise ProviderContractError("explicit_since_and_until_utc_required")
    if installed_sdk_version() != SDK_VERSION:
        raise ProviderContractError("tradingview_sdk_version_must_be_0_5_0")
    request = ProviderRequest(
        listing_id=str(identity.get("canonical_listing_id") or "").strip(),
        provider_symbol=str(identity.get("provider_symbol") or "").strip(),
        tradingview_symbol=str(identity.get("tradingview_symbol") or "").strip(),
        start_utc=start_utc, end_utc=end_utc,
    )
    if str(identity.get("status", "")).upper() != "VERIFIED":
        raise ProviderContractError("unverified_identity_is_not_acquisition_eligible")
    request.validate()
    if client_factory is None:
        from tradingview_sdk import TradingView
        client_factory = TradingView
    with client_factory() as client:
        barset = client.get_bars(
            request.tradingview_symbol, request.resolution,
            start=request.start_utc, end=request.end_utc, strict=True,
        )
    return normalize_barset(barset, request, as_of_utc=end_utc)
