"""Bridge from pure CANDLE detections to the generic per-scanner ledger."""
from __future__ import annotations
from typing import Mapping
from candle_outcomes import CandleOutcomePolicy, evaluate_candle_outcome

def record_candle_detection(detection: Mapping, *, listing: Mapping, root,
                            data_manifest_sha256: str | None = None) -> int:
    if str(detection.get("status")) not in {"OBSERVED", "NO_PATTERN"}:
        raise ValueError("invalid_candle_detection_status")
    series=detection.get("series") or {}
    timeframe=str(series.get("timeframe") or "")
    close_time=series.get("last_bar_close")
    if not timeframe or not close_time:
        raise ValueError("candle_detection_missing_completed_bar_metadata")
    events=[]
    for match in detection.get("events", []):
        events.append(make_event(
            "CANDLE", listing=listing, timeframe=timeframe,
            bar_close_time=match.get("bar_close_time") or close_time,
            event_code=match["event_code"], direction=match["direction"],
            scanner_version=str(detection.get("engine_version") or "unknown"),
            config=detection.get("config") or {}, details=match.get("details") or {},
            reference_close=match.get("reference_close"),
            data_manifest_sha256=data_manifest_sha256,
        ))
    return append_events(root, "CANDLE", events)


def evaluate_and_record_candle_outcome(event: Mapping, future_bars, *, root,
                                       policy: CandleOutcomePolicy, evaluated_at,
                                       source: str, source_manifest_sha256: str) -> dict:
    """Evaluate one frozen CANDLE event and append its outcome to the CANDLE partition."""
    outcome = evaluate_candle_outcome(
        event, future_bars, policy=policy, evaluated_at=evaluated_at,
        source=source, source_manifest_sha256=source_manifest_sha256,
    )
    append_outcomes(root, "CANDLE", [outcome])
    return outcome
