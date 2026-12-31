"""Lightweight, deterministic MRC shadow reconciliation for TOP."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from instrument_identity import canonical_series_id


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _history_summary(value: Any) -> dict[str, Any]:
    """Reduce a returned frame to scalar metadata; never retain its rows."""
    if value is None:
        return {"status": "UNAVAILABLE", "rows": 0}
    try:
        if bool(getattr(value, "empty", False)):
            return {"status": "UNAVAILABLE", "rows": 0}
    except Exception:
        pass
    try:
        count = len(value)
    except Exception:
        count = 0
    if count <= 0:
        return {"status": "UNAVAILABLE", "rows": 0}
    index = getattr(value, "index", None)
    first = last = None
    try:
        if index is not None:
            first, last = str(index[0]), str(index[-1])
    except Exception:
        pass
    attrs = getattr(value, "attrs", {}) or {}
    return {
        "status": "AVAILABLE",
        "rows": int(count),
        "first": first,
        "last": last,
        "source": str(attrs.get("source", "unspecified"))[:100],
        "partitions": int(attrs.get("partition_count", 0) or 0),
        "archive_version": str(attrs.get("archive_version", ""))[:40],
    }


def reconcile(
    candidates: Iterable[dict[str, Any]],
    *,
    limit: int = 10,
    history_loader: Callable[[str, str, datetime, datetime], Any] | None = None,
    history_limit: int = 3,
    history_frames: tuple[str, ...] = ("5m", "1h", "1h", "4h", "1d", "1wk"),
    history_windows_days: dict[str, int] | None = None,
    history_end: datetime | None = None,
    lineage_reader: Callable[..., dict[str, Any]] | None = None,
    lineage_valid_at: datetime | None = None,
    lineage_known_at: datetime | None = None,
) -> dict[str, Any]:
    """Create an MRC shadow shortlist from already merged TOP candidates.

    Historical access is on-demand, bounded by candidate count, timeframe and
    explicit date range. Returned frames are reduced to scalar diagnostics and
    released immediately. No scanner or market-data fetch is started here.
    """
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for candidate in candidates or ():
        if not isinstance(candidate, dict):
            continue
        symbol = str(candidate.get("symbol") or candidate.get("ticker") or "").strip().upper()
        side = str(candidate.get("side") or "").strip().upper()
        if not symbol or side not in {"LONG", "SHORT"}:
            continue
        try:
            series_id = str(candidate.get("series_id") or candidate.get("instrument_id") or "").strip().upper()
            if not series_id:
                series_id = canonical_series_id(
                    symbol, venue=candidate.get("venue"), listing_id=candidate.get("listing_id")
                )
        except ValueError:
            continue
        if series_id in seen:
            continue
        seen.add(series_id)
        families = candidate.get("families") or ()
        try:
            family_count = len(set(families))
        except TypeError:
            family_count = 0
        conflicts = candidate.get("conflicts") or ()
        conflict_count = len(conflicts) if hasattr(conflicts, "__len__") else 0
        confirmations = int(_number(candidate.get("independent_confirmations"), family_count))
        score = max(0.0, min(100.0, _number(candidate.get("score"))))
        rows.append({
            "symbol": symbol,
            "series_id": series_id,
            "side": side,
            "score": score,
            "independent_confirmations": confirmations,
            "conflicts": conflict_count,
            "has_1h": bool(candidate.get("1h_confirmation")),
            "historical_status": "NOT_QUERIED",
            "history": {},
        })

    rows.sort(key=lambda item: (
        -item["score"],
        -item["independent_confirmations"],
        item["conflicts"],
        item["symbol"],
    ))
    shortlist = rows[:max(0, int(limit))]
    windows = history_windows_days or {
        "5m": 60,
        "1h": 60,
        "1h": 730,
        "4h": 1825,
        "1d": 3650,
        "1wk": 3650,
    }
    end = history_end or datetime.now(timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    else:
        end = end.astimezone(timezone.utc)

    if history_loader is not None:
        for item in shortlist[:max(0, int(history_limit))]:
            summaries = {}
            for timeframe in history_frames:
                days = int(windows.get(timeframe, 0) or 0)
                if days <= 0:
                    summaries[timeframe] = {"status": "NOT_CONFIGURED", "rows": 0}
                    continue
                start = end - timedelta(days=days)
                try:
                    value = history_loader(item["symbol"], timeframe, start, end)
                    summaries[timeframe] = _history_summary(value)
                    del value
                except Exception as exc:
                    summaries[timeframe] = {
                        "status": "UNAVAILABLE",
                        "error": type(exc).__name__,
                        "rows": 0,
                    }
            item["history"] = summaries
            available = any(x.get("status") == "AVAILABLE" for x in summaries.values())
            item["historical_status"] = "AVAILABLE" if available else "UNAVAILABLE"

    lineage_queries = 0
    if lineage_reader is not None and shortlist:
        valid_at = lineage_valid_at or end
        known_at = lineage_known_at or datetime.now(timezone.utc)
        try:
            all_series = [item["series_id"] for item in shortlist]
            context = lineage_reader(
                all_series, valid_at=valid_at, known_at=known_at,
                view="LINEAGE_CONTEXT",
            )
            for item in shortlist:
                matching = [
                    event for event in context.get("events", [])
                    if item["series_id"] in (event.get("affected_series_ids") or [])
                ]
                item["lineage_shadow"] = {
                    **context, "series_ids": [item["series_id"]], "events": matching,
                }
            lineage_queries = 1
        except Exception as exc:
            for item in shortlist:
                item["lineage_shadow"] = {
                    "status": "UNAVAILABLE", "error": type(exc).__name__,
                }

    return {
        "mode": "SHADOW",
        "input_count": len(rows),
        "shortlist": shortlist,
        "history_queries": sum(len(x["history"]) for x in shortlist),
        "historical_candidates": sum(x["historical_status"] == "AVAILABLE" for x in shortlist),
        "lineage_queries": lineage_queries,
    }
