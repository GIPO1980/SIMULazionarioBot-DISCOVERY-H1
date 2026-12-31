"""Strict adapter contract for the primary TradingView SDK 0.5.0 source.

This module validates the installed SDK distribution and a project-owned adapter
without invoking network requests. Actual provider calls are a separate,
explicitly authorized operation.
"""
from __future__ import annotations
import importlib.metadata
import importlib.util
import math
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType
from typing import Any

EXPECTED_DISTRIBUTION="tradingview-sdk"
EXPECTED_VERSION="0.5.0"
EXPECTED_PROVIDER_ID="tradingview_sdk_0_5_0"

class ProviderContractError(ValueError): pass

def load_provider_adapter(path: str | Path, *, version_lookup=None) -> tuple[ModuleType,dict[str,Any]]:
    adapter_path=Path(path).expanduser().resolve()
    if not adapter_path.is_file(): raise ProviderContractError("provider_adapter_file_missing")
    lookup=version_lookup or importlib.metadata.version
    try: installed=lookup(EXPECTED_DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError as exc:
        raise ProviderContractError("tradingview_sdk_distribution_not_installed") from exc
    if installed!=EXPECTED_VERSION:
        raise ProviderContractError("tradingview_sdk_version_mismatch:"+str(installed))
    spec=importlib.util.spec_from_file_location("simulazionario_H1_provider_adapter",adapter_path)
    if spec is None or spec.loader is None: raise ProviderContractError("provider_adapter_import_spec_invalid")
    module=importlib.util.module_from_spec(spec)
    try: spec.loader.exec_module(module)
    except Exception as exc: raise ProviderContractError("provider_adapter_import_failed:"+type(exc).__name__) from exc
    if getattr(module,"PROVIDER_ID",None)!=EXPECTED_PROVIDER_ID:
        raise ProviderContractError("provider_id_must_be_"+EXPECTED_PROVIDER_ID)
    if getattr(module,"SDK_DISTRIBUTION",None)!=EXPECTED_DISTRIBUTION:
        raise ProviderContractError("provider_sdk_distribution_mismatch")
    if getattr(module,"SDK_VERSION",None)!=EXPECTED_VERSION:
        raise ProviderContractError("provider_sdk_declared_version_mismatch")
    fetch=getattr(module,"fetch_closed_H1",None)
    if not callable(fetch): raise ProviderContractError("fetch_closed_H1_callable_missing")
    return module,{"provider_id":EXPECTED_PROVIDER_ID,"sdk_distribution":EXPECTED_DISTRIBUTION,
                   "sdk_version_installed":installed,"adapter_path":str(adapter_path),
                   "network_called":False,"adapter_contract":"fetch_closed_H1(listing, since_utc, until_utc)"}

def validate_provider_payload(payload: Any, *, listing: dict[str,Any],
                              since_utc: datetime, until_utc: datetime) -> dict[str,Any]:
    if not isinstance(payload,dict): raise ProviderContractError("provider_payload_must_be_mapping")
    if payload.get("provider_id")!=EXPECTED_PROVIDER_ID: raise ProviderContractError("provider_payload_source_mismatch")
    if payload.get("timeframe") not in {"1h","H1"}: raise ProviderContractError("provider_payload_timeframe_not_H1")
    if payload.get("provider_symbol")!=listing.get("provider_symbol"):
        raise ProviderContractError("provider_payload_symbol_mismatch")
    if not isinstance(payload.get("bars"),list): raise ProviderContractError("provider_payload_bars_must_be_list")
    if since_utc.tzinfo is None or until_utc.tzinfo is None or since_utc>=until_utc:
        raise ProviderContractError("provider_window_invalid")
    since=since_utc.astimezone(timezone.utc); until=until_utc.astimezone(timezone.utc)
    previous=None; normalized=[]
    for index,bar in enumerate(payload["bars"]):
        if not isinstance(bar,dict): raise ProviderContractError("bar_not_mapping:"+str(index))
        if bar.get("is_closed") is not True: raise ProviderContractError("forming_or_unconfirmed_bar:"+str(index))
        try:
            stamp=datetime.fromisoformat(str(bar["timestamp_utc"]).replace("Z","+00:00"))
            if stamp.tzinfo is None: raise ValueError("naive")
            stamp=stamp.astimezone(timezone.utc)
            o,h,l,c=(float(bar[k]) for k in ("open","high","low","close"))
            v=float(bar["volume"])
        except Exception as exc: raise ProviderContractError("invalid_ohlcv_bar:"+str(index)) from exc
        if not all(math.isfinite(x) for x in (o,h,l,c,v)) or v<0:
            raise ProviderContractError("nonfinite_or_negative_ohlcv:"+str(index))
        if h<max(o,c,l) or l>min(o,c,h): raise ProviderContractError("ohlc_bounds_invalid:"+str(index))
        if not since<=stamp<=until: raise ProviderContractError("bar_outside_requested_window:"+str(index))
        if previous is not None and stamp<=previous: raise ProviderContractError("bar_timestamps_not_strictly_increasing")
        previous=stamp
        normalized.append({"timestamp_utc":stamp.isoformat(),"open":o,"high":h,"low":l,"close":c,"volume":v})
    return {"provider_id":EXPECTED_PROVIDER_ID,"provider_symbol":listing["provider_symbol"],
            "timeframe":"1h","bar_count":len(normalized),"bars":normalized,
            "all_bars_closed":True,"chronological_unique_timestamps":True,
            "network_payload_validated":True}
