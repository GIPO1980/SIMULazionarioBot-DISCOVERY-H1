"""Legacy MRC shadow prototype retained for compatibility and regression tests.

Canonical per-scanner event/outcome persistence is now implemented in
scanner_ledger.py; CANDLE forward evaluation lives in candle_outcomes.py.
New scanner integrations must write to those per-scanner ledgers. MRC is a
later consumer/aggregator and this prototype must not become a parallel source
of truth or be wired into live commands.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

SCHEMA_VERSION = 1
MODE = "SHADOW"
CANDLE_PRIORITY = ("CANDLE", "FRATTALI", "LONG", "SHORT", "TREND", "BANDS_CLOUD", "GAP_FAKE")
SCANNERS = frozenset(CANDLE_PRIORITY)
CERTIFIED_SOURCES = frozenset({"FRATTAB_CERTIFIED", "HISTORICAL_ARCHIVE_CERTIFIED", "MRC_CERTIFIED_ARCHIVE"})
POSITIVE = frozenset({"TARGET_FIRST", "HORIZON_POSITIVE"})
NEGATIVE = frozenset({"STOP_FIRST", "HORIZON_NEGATIVE"})
NON_SCORING = frozenset({"PENDING", "UNAVAILABLE", "NOT_EVALUABLE", "AMBIGUOUS_SAME_BAR"})
VALID_OUTCOMES = POSITIVE | NEGATIVE | NON_SCORING


def _utc(value: str | datetime | None = None) -> str:
    if value is None:
        return datetime.now(timezone.utc).isoformat()
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("timestamp must include timezone")
    return dt.astimezone(timezone.utc).isoformat()


def _canonical(value: Mapping) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _is_sha256(value) -> bool:
    text = str(value or "").lower()
    return len(text) == 64 and all(char in "0123456789abcdef" for char in text)


def _finite(value, field: str, *, optional: bool = False):
    if value is None and optional:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field} must be a finite number")
    return number


def _event_identity(row: Mapping) -> dict:
    scanner = str(row.get("scanner_id") or "").strip().upper()
    if scanner not in SCANNERS:
        raise ValueError(f"unsupported scanner_id: {scanner or 'missing'}")
    ticker = str(row.get("ticker") or row.get("symbol") or "").strip().upper()
    listing_id = str(row.get("listing_id") or "").strip().upper()
    mic = str(row.get("mic") or row.get("market") or "").strip().upper()
    timeframe = str(row.get("timeframe") or "").strip().lower()
    bar_timestamp = _utc(row.get("bar_timestamp"))
    pattern = str(row.get("pattern_id") or row.get("event_code") or row.get("setup") or "").strip().upper()
    direction = str(row.get("direction") or row.get("side") or "NEUTRAL").strip().upper()
    command_id = str(row.get("command_id") or "").strip().lower()
    if not ticker and not listing_id:
        raise ValueError("ticker or listing_id is required")
    if not timeframe or not pattern:
        raise ValueError("timeframe and pattern_id/event_code are required")
    if timeframe in {"1m", "5m", "m1", "m5"} and row.get("is_signal", False):
        raise ValueError("M1/M5 observations cannot be registered as independent signals")
    return {
        "scanner_id": scanner,
        "ticker": ticker,
        "listing_id": listing_id,
        "mic": mic,
        "timeframe": timeframe,
        "bar_timestamp": bar_timestamp,
        "pattern_id": pattern,
        "direction": direction,
        "command_id": command_id,
    }


def make_observation(row: Mapping, *, observed_at: str | datetime | None = None) -> dict:
    identity = _event_identity(row)
    frozen = {
        "entry_reference": _finite(row.get("entry_reference"), "entry_reference", optional=True),
        "stop_reference": _finite(row.get("stop_reference"), "stop_reference", optional=True),
        "target_reference": _finite(row.get("target_reference"), "target_reference", optional=True),
        "horizon_bars": int(row.get("horizon_bars") or 0),
        "horizon_timeframe": str(row.get("horizon_timeframe") or row.get("timeframe") or "").lower(),
    }
    if frozen["horizon_bars"] < 0:
        raise ValueError("horizon_bars cannot be negative")
    if frozen["entry_reference"] is not None and frozen["entry_reference"] <= 0:
        raise ValueError("entry_reference must be positive")
    return {
        "schema_version": SCHEMA_VERSION,
        **identity,
        **frozen,
        "event_id": hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest(),
        "first_observed_at": _utc(observed_at),
        "scanner_version": str(row.get("scanner_version") or "unknown")[:80],
        "data_manifest_sha256": str(row.get("data_manifest_sha256") or "")[:64],
        "feature_snapshot": dict(row.get("feature_snapshot") or {}),
        "initial_status": "PENDING",
        "mrc_mode": MODE,
    }


class _Lock:
    def __init__(self, path: Path):
        self.path, self.handle = path, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass
        return self

    def __exit__(self, *_):
        if self.handle:
            try:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            except ImportError:
                pass
            self.handle.close()


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"corrupt {path} line {number}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"invalid {path} line {number}: expected object")
            rows.append(value)
    return rows


def _append(path: Path, rows: Iterable[Mapping], key: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with _Lock(path.with_suffix(path.suffix + ".lock")):
        known = {item.get(key) for item in _read(path)}
        with path.open("a", encoding="utf-8") as stream:
            for source in rows:
                item = dict(source)
                if not item.get(key):
                    raise ValueError(f"missing {key}")
                if item[key] in known:
                    continue
                stream.write(_canonical(item) + "\n")
                known.add(item[key])
                added += 1
            stream.flush()
            os.fsync(stream.fileno())
    return added


def append_observations(rows: Iterable[Mapping], path: str | Path) -> int:
    """Append the first detection only; repeated scans do not rewrite it."""
    observations = [make_observation(row) for row in rows]
    return _append(Path(path), observations, "event_id")


def evaluate_mature_outcome(observation: Mapping, bars: Sequence[Mapping], *,
                            evaluated_at: str | datetime, source: str,
                            source_manifest_sha256: str,
                            horizon_end: str | datetime | None = None) -> dict:
    """Evaluate frozen levels against completed bars from a certified archive.

    Bars must be strictly after first observation and already closed. No live,
    Yahoo, interpolated, or synthetic data is accepted by this pure function;
    provenance is supplied explicitly and checked by the calling archive adapter.
    """
    evaluated = _utc(evaluated_at)
    maturity = _utc(horizon_end or evaluated_at)
    if datetime.fromisoformat(evaluated) < datetime.fromisoformat(maturity):
        raise ValueError("outcome cannot mature before horizon_end")
    source = str(source or "").strip().upper()
    if source not in CERTIFIED_SOURCES or not _is_sha256(source_manifest_sha256):
        raise ValueError("an allowlisted certified archive source and valid SHA-256 manifest are required")
    event_id = str(observation.get("event_id") or "")
    if not event_id:
        raise ValueError("observation event_id is required")
    entry = observation.get("entry_reference")
    side = str(observation.get("direction") or "NEUTRAL").upper()
    stop, target = observation.get("stop_reference"), observation.get("target_reference")
    if entry is None or side not in {"LONG", "SHORT"}:
        status, reason = "NOT_EVALUABLE", "entry or directional side missing"
        terminal_price = None
        used_bars = 0
    elif not bars:
        status, reason = "UNAVAILABLE", "no certified completed bars supplied"
        terminal_price = None
        used_bars = 0
    else:
        start = datetime.fromisoformat(_utc(observation["bar_timestamp"]))
        normalized = []
        for bar in bars:
            stamp = datetime.fromisoformat(_utc(bar.get("timestamp")))
            if stamp <= start or not bar.get("closed", True):
                continue
            high, low, close = (_finite(bar.get(k), k) for k in ("high", "low", "close"))
            if high < low or close > high or close < low:
                raise ValueError("invalid OHLC bar")
            normalized.append((stamp, high, low, close))
        normalized.sort(key=lambda x: x[0])
        if len({x[0] for x in normalized}) != len(normalized):
            raise ValueError("duplicate bar timestamps")
        required = int(observation.get("horizon_bars") or 0)
        if not normalized:
            status, reason = "UNAVAILABLE", "no eligible completed bars after observation"
            terminal_price, used_bars = None, 0
        else:
            segment = normalized[:required] if required else normalized
            status, reason = "PENDING", "target/stop not reached; frozen horizon not yet mature"
            terminal_price, used_bars = segment[-1][3], len(segment)
            for _, high, low, close in segment:
                hit_target = target is not None and (high >= target if side == "LONG" else low <= target)
                hit_stop = stop is not None and (low <= stop if side == "LONG" else high >= stop)
                if hit_target and hit_stop:
                    status, reason = "AMBIGUOUS_SAME_BAR", "target and stop touched in the same OHLC bar"
                    break
                if hit_target:
                    status, reason = "TARGET_FIRST", "target reached before stop"
                    break
                if hit_stop:
                    status, reason = "STOP_FIRST", "stop reached before target"
                    break
            if status == "PENDING" and (not required or len(normalized) >= required):
                entry_f = float(entry)
                if terminal_price is None or terminal_price <= 0:
                    raise ValueError("terminal close must be positive")
                directional = ((terminal_price / entry_f) - 1) * 100 if side == "LONG" else ((entry_f / terminal_price) - 1) * 100
                status = "HORIZON_POSITIVE" if directional > 0 else "HORIZON_NEGATIVE"
                reason = "positive directional close at frozen horizon" if directional > 0 else "non-positive directional close at frozen horizon"
    outcome_identity = {"event_id": event_id, "status": status, "horizon_end": maturity}
    return {
        "schema_version": SCHEMA_VERSION,
        "outcome_id": hashlib.sha256(_canonical(outcome_identity).encode()).hexdigest(),
        "event_id": event_id,
        "status": status,
        "reason": reason,
        "evaluated_at": evaluated,
        "horizon_end": maturity,
        "bars_used": used_bars,
        "terminal_close": terminal_price,
        "source": source,
        "source_manifest_sha256": source_manifest_sha256,
        "mrc_mode": MODE,
    }


def append_outcomes(rows: Iterable[Mapping], path: str | Path) -> int:
    """Append immutable outcome assessments; never edits first observations."""
    items = []
    for row in rows:
        status = str(row.get("status") or "").upper()
        if status not in VALID_OUTCOMES:
            raise ValueError(f"unsupported outcome status: {status}")
        if status in POSITIVE | NEGATIVE:
            if not row.get("horizon_end"):
                raise ValueError("scoring outcome requires horizon_end")
            if str(row.get("source") or "").upper() not in CERTIFIED_SOURCES:
                raise ValueError("scoring outcome requires an allowlisted certified source")
            if not _is_sha256(row.get("source_manifest_sha256")):
                raise ValueError("scoring outcome requires a valid source manifest SHA-256")
        items.append(dict(row))
    return _append(Path(path), items, "outcome_id")


def build_shadow_report(observations: Sequence[Mapping], outcomes: Sequence[Mapping]) -> dict:
    """Report all scanner failure rates; candle is prioritized only in ordering."""
    latest = {}
    known = {str(row.get("event_id")) for row in observations}
    for outcome in outcomes:
        event_id = str(outcome.get("event_id") or "")
        if event_id not in known:
            raise ValueError(f"orphan outcome: {event_id}")
        latest[event_id] = outcome
    groups = defaultdict(lambda: {"detected": 0, "positive": 0, "negative": 0,
                                  "ambiguous": 0, "pending": 0, "unavailable": 0,
                                  "not_evaluable": 0})
    for observation in observations:
        scanner = str(observation.get("scanner_id") or "UNKNOWN").upper()
        group = groups[scanner]
        group["detected"] += 1
        status = str(latest.get(observation.get("event_id"), {}).get("status") or "PENDING").upper()
        if status in POSITIVE:
            group["positive"] += 1
        elif status in NEGATIVE:
            group["negative"] += 1
        elif status == "AMBIGUOUS_SAME_BAR":
            group["ambiguous"] += 1
        elif status == "UNAVAILABLE":
            group["unavailable"] += 1
        elif status == "NOT_EVALUABLE":
            group["not_evaluable"] += 1
        else:
            group["pending"] += 1
    result = {}
    for scanner in CANDLE_PRIORITY:
        row = groups.get(scanner, {"detected": 0, "positive": 0, "negative": 0,
                                   "ambiguous": 0, "pending": 0, "unavailable": 0,
                                   "not_evaluable": 0}).copy()
        denominator = row["positive"] + row["negative"]
        row["matured_denominator"] = denominator
        row["success_rate_pct"] = round(row["positive"] / denominator * 100, 2) if denominator else None
        row["failure_rate_pct"] = round(row["negative"] / denominator * 100, 2) if denominator else None
        row["priority_rank"] = CANDLE_PRIORITY.index(scanner) + 1
        result[scanner] = row
    for scanner, values in groups.items():
        if scanner not in result:
            values = values.copy()
            denominator = values["positive"] + values["negative"]
            values["matured_denominator"] = denominator
            values["success_rate_pct"] = round(values["positive"] / denominator * 100, 2) if denominator else None
            values["failure_rate_pct"] = round(values["negative"] / denominator * 100, 2) if denominator else None
            values["priority_rank"] = None
            result[scanner] = values
    command_groups = defaultdict(lambda: {"detected": 0, "positive": 0, "negative": 0,
                                          "ambiguous": 0, "pending": 0, "unavailable": 0,
                                          "not_evaluable": 0})
    for observation in observations:
        command = str(observation.get("command_id") or "").strip().lower()
        if not command:
            continue
        group = command_groups[command]
        group["detected"] += 1
        status = str(latest.get(observation.get("event_id"), {}).get("status") or "PENDING").upper()
        if status in POSITIVE:
            group["positive"] += 1
        elif status in NEGATIVE:
            group["negative"] += 1
        elif status == "AMBIGUOUS_SAME_BAR":
            group["ambiguous"] += 1
        elif status == "UNAVAILABLE":
            group["unavailable"] += 1
        elif status == "NOT_EVALUABLE":
            group["not_evaluable"] += 1
        else:
            group["pending"] += 1
    by_command = {}
    for command, values in sorted(command_groups.items()):
        denominator = values["positive"] + values["negative"]
        by_command[command] = {
            **values,
            "matured_denominator": denominator,
            "success_rate_pct": round(values["positive"] / denominator * 100, 2) if denominator else None,
            "failure_rate_pct": round(values["negative"] / denominator * 100, 2) if denominator else None,
        }
    return {"mode": MODE, "operational_effect": False, "observations": len(observations),
            "matured_observations": sum(v["matured_denominator"] for v in result.values()),
            "by_scanner": result, "by_command": by_command}


def training_eligible(observation: Mapping, outcome: Mapping) -> bool:
    """Only mature, directional outcomes qualify; unresolved cases remain archived."""
    return (observation.get("event_id") == outcome.get("event_id")
            and str(outcome.get("status", "")).upper() in POSITIVE | NEGATIVE
            and str(outcome.get("source", "")).upper() in CERTIFIED_SOURCES
            and _is_sha256(outcome.get("source_manifest_sha256"))
            and _is_sha256(observation.get("data_manifest_sha256")))
