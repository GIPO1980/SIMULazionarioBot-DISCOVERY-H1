"""Append-only point-in-time snapshots of on-demand higher-timeframe validation.

Higher-timeframe OHLCV is transient: this module persists only the validation
observation, its provenance and the outcome linked to the originating H1 event.
"""
from __future__ import annotations


VALIDATION_TIMEFRAMES = {"1h", "4h", "1d", "1w"}
AVAILABILITY_STATES = {
    "AVAILABLE", "UNAVAILABLE", "PROVIDER_UNAVAILABLE",
    "IDENTITY_UNRESOLVED", "ERROR",
}


def _validation_file(root, scanner_id):
    path = scanner_paths(root, scanner_id)["events_file"].parent / "validations" / "snapshots.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def make_validation_snapshot(
    event, *, validation_timeframe, requested_at, availability_status,
    source, resolved_symbol=None, last_candle=None, price=None,
    indicators=None, outcome_status=None, outcome_reason=None,
    provider_status=None, source_version=None,
):
    """Freeze one H1/H4/D/W read; no higher-timeframe OHLCV series is retained."""
    event_id = str(event.get("event_id") or "").strip()
    if not event_id:
        raise LedgerError("validation_event_id_required")
    if str(event.get("timeframe") or "").strip().lower() not in {"1h", "H1", "1 hour"}:
        raise LedgerError("validation_source_event_must_be_H1")
    requested = _utc(requested_at)
    if requested < _utc(event.get("bar_close_time")):
        raise LedgerError("validation_requested_before_H1_event")

    tf = str(validation_timeframe or "").strip().lower()
    aliases = {"h1": "1h", "h4": "4h", "daily": "1d", "d": "1d", "weekly": "1w", "w": "1w"}
    tf = aliases.get(tf, tf)
    if tf not in VALIDATION_TIMEFRAMES:
        raise LedgerError("unsupported_validation_timeframe")

    availability = str(availability_status or "").strip().upper()
    if availability not in AVAILABILITY_STATES:
        raise LedgerError("invalid_validation_availability_status")
    src = str(source or "").strip().upper()
    if not src:
        raise LedgerError("validation_source_required")

    candle = None
    if last_candle is not None:
        if not isinstance(last_candle, dict):
            raise LedgerError("invalid_last_candle")
        opened = _utc(last_candle.get("open_time"))
        closed = _utc(last_candle.get("close_time"))
        if closed <= opened:
            raise LedgerError("invalid_last_candle_range")
        is_closed = last_candle.get("closed")
        if not isinstance(is_closed, bool):
            raise LedgerError("last_candle_closed_flag_required")
        if opened > requested:
            raise LedgerError("last_candle_opens_after_request")
        if is_closed and closed > requested:
            raise LedgerError("closed_candle_after_request")
        candle = {
            "open_time": opened,
            "close_time": closed,
            "closed": is_closed,
        }
        for field in ("open", "high", "low", "close", "volume"):
            if last_candle.get(field) is not None:
                candle[field] = last_candle[field]

    if availability == "AVAILABLE" and (not resolved_symbol or candle is None):
        raise LedgerError("available_validation_requires_symbol_and_candle")
    if availability == "AVAILABLE" and price is None:
        raise LedgerError("available_validation_requires_price")
    if availability != "AVAILABLE" and outcome_status is None:
        outcome_status = availability
    if outcome_status is None:
        outcome_status = "PENDING" if candle and not candle["closed"] else "NOT_EVALUATED"

    identity = {
        "event_id": event_id,
        "validation_timeframe": tf,
        "requested_at": requested,
        "availability_status": availability,
        "source": src,
        "resolved_symbol": str(resolved_symbol).strip() if resolved_symbol else None,
        "last_candle": candle,
        "price": price,
        "indicators": dict(indicators or {}),
        "outcome_status": str(outcome_status).strip().upper(),
        "outcome_reason": str(outcome_reason).strip() if outcome_reason else None,
        "provider_status": str(provider_status).strip() if provider_status else None,
        "source_version": str(source_version).strip() if source_version else None,
    }
    snapshot_id = _sha(_canonical(identity))
    return {"schema_version": 1, **identity, "snapshot_id": snapshot_id}


def append_validation_snapshots(root, scanner_id, snapshots):
    """Append immutable validation snapshots, rejecting orphan or cross-scanner events."""
    scanner = str(scanner_id).strip().upper()
    paths = scanner_paths(root, scanner)
    events = {row["event_id"]: row for row in read_verified(paths["events_file"])}
    rows = list(snapshots)
    for row in rows:
        event = events.get(row.get("event_id"))
        if event is None:
            raise LedgerError("orphan_validation_snapshot")
        if str(event.get("scanner_id") or "").upper() != scanner:
            raise LedgerError("validation_scanner_partition_mismatch")
        if row.get("validation_timeframe") not in VALIDATION_TIMEFRAMES:
            raise LedgerError("invalid_validation_timeframe")
        if _utc(row.get("requested_at")) < _utc(event.get("bar_close_time")):
            raise LedgerError("validation_requested_before_H1_event")
        if not row.get("snapshot_id"):
            raise LedgerError("missing_snapshot_id")
        identity = {key: value for key, value in row.items()
                    if key not in {"schema_version", "snapshot_id", "previous_hash", "record_hash"}}
        if _sha(_canonical(identity)) != row["snapshot_id"]:
            raise LedgerError("invalid_snapshot_id")
        if str(event.get("timeframe") or "").lower() not in {"1h", "H1", "1 hour"}:
            raise LedgerError("validation_source_event_must_be_H1")
    return _append(_validation_file(root, scanner), rows, "snapshot_id")


def read_validation_snapshots(root, scanner_id):
    return read_verified(_validation_file(root, scanner_id))
