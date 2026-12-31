"""Foundational Olistic MRC tensor, append-only observation fabric and WAE.

This module is deliberately SHADOW-only. It does not call providers, scanners,
TOP, Telegram, MEGA or Render; it never changes scanner outputs. Sparse cells
preserve missingness instead of filling absent observations with zero.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

import numpy as np

SCHEMA_VERSION = 1
MRC_MODE = "SHADOW"
SCANNER_FAMILIES = (
    "CANDLE", "TREND", "LONG", "SHORT", "BANDS", "CLOUD",
    "GAP", "VOLUME", "FRATTALI", "FAKE", "MA_CROSS",
)
WAE_ARCHETYPES = (
    "SINUSOID", "SQUARE", "TRIANGLE", "SAWTOOTH",
    "FULL_WAVE_RECTIFIED", "HALF_WAVE_RECTIFIED",
    "VARIABLE_DUTY_PULSE", "TRAPEZOIDAL", "DAMPED_OSCILLATION",
)


class MRCError(ValueError):
    """Invalid MRC observation, timestamp, tensor coordinate or provenance."""


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise MRCError("invalid_json_record") from exc


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utc(value: Any) -> str:
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise MRCError("invalid_timestamp") from exc
    if stamp.tzinfo is None:
        raise MRCError("timezone_required")
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class _FileLock:
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass  # Single-writer requirement on platforms without fcntl.
        return self

    def __exit__(self, *_):
        if self.handle:
            try:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            except ImportError:
                pass
            self.handle.close()


def read_verified(path: str | Path) -> list[dict]:
    file = Path(path)
    if not file.exists():
        return []
    rows, previous = [], "0" * 64
    with file.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.endswith("\n"):
                raise MRCError(f"incomplete_trailing_record:{line_no}")
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise MRCError(f"invalid_json_line:{line_no}") from exc
            if not isinstance(row, dict) or row.get("previous_hash") != previous:
                raise MRCError(f"broken_hash_chain:{line_no}")
            check = dict(row)
            supplied = check.pop("record_hash", None)
            if supplied != _sha(_canonical(check)):
                raise MRCError(f"invalid_record_hash:{line_no}")
            previous = supplied
            rows.append(row)
    return rows


def _append(path: str | Path, records: Iterable[Mapping], identity_key: str) -> int:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with _FileLock(file.with_suffix(file.suffix + ".lock")):
        existing = read_verified(file)
        known = {row[identity_key]: row for row in existing}
        previous = existing[-1]["record_hash"] if existing else "0" * 64
        with file.open("a", encoding="utf-8", newline="\n") as stream:
            for source in records:
                row = dict(source)
                identity = row.get(identity_key)
                if not identity:
                    raise MRCError(f"missing_{identity_key}")
                if identity in known:
                    old = {k: v for k, v in known[identity].items()
                           if k not in {"record_hash", "previous_hash"}}
                    new = {k: v for k, v in row.items()
                           if k not in {"record_hash", "previous_hash"}}
                    if _canonical(old) != _canonical(new):
                        raise MRCError(f"immutable_record_conflict:{identity}")
                    continue
                row["previous_hash"] = previous
                row["record_hash"] = _sha(_canonical(row))
                stream.write(_canonical(row) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                previous = row["record_hash"]
                known[identity] = row
                added += 1
    return added


def make_scanner_observation(scanner_id: str, event: Mapping, *,
                             recorded_at: Any | None = None) -> dict:
    """Adapt one already-produced scanner event; no scanner is executed here."""
    scanner = str(scanner_id or "").strip().upper()
    if scanner not in SCANNER_FAMILIES:
        raise MRCError(f"unsupported_scanner:{scanner}")
    if str(event.get("scanner_id") or "").strip().upper() != scanner:
        raise MRCError("scanner_partition_mismatch")
    listing_id = str(event.get("listing_id") or "").strip().upper()
    if not listing_id:
        raise MRCError("listing_id_required")
    timeframe = str(event.get("timeframe") or "").strip().lower()
    if not timeframe:
        raise MRCError("timeframe_required")
    valid_time = _utc(event.get("bar_close_time") or event.get("observed_at"))
    known_at = _utc(event.get("known_at") or event.get("observed_at") or valid_time)
    recorded = _utc(recorded_at) if recorded_at is not None else None
    known_dt = datetime.fromisoformat(_utc(known_at).replace("Z", "+00:00"))
    valid_dt = datetime.fromisoformat(_utc(valid_time).replace("Z", "+00:00"))
    if known_dt < valid_dt:
        raise MRCError("known_at_precedes_valid_time")
    source_id = str(event.get("event_id") or "").strip()
    if not source_id:
        raise MRCError("source_event_id_required")
    payload = {
        "event_code": event.get("event_code"),
        "direction": event.get("direction"),
        "reference_close": event.get("reference_close"),
        "details": dict(event.get("details") or {}),
        "detection_status": event.get("detection_status", "OBSERVED"),
        "scanner_version": event.get("scanner_version"),
        "config_sha256": event.get("config_sha256"),
    }
    identity = {
        "record_type": "OBSERVATION", "schema_version": SCHEMA_VERSION,
        "scanner_id": scanner, "listing_id": listing_id,
        "instrument_id": event.get("instrument_id"),
        "timeframe": timeframe, "valid_time": valid_time,
        "known_at": known_at, "source_event_id": source_id,
    }
    return {
        **identity,
        "record_id": _sha(_canonical(identity)),
        **({"recorded_at": recorded} if recorded is not None else {}),
        "source_record_id": source_id,
        "source_manifest_sha256": event.get("data_manifest_sha256"),
        "payload": payload,
        "quality_status": event.get("quality_status", "UNASSESSED"),
        "limitations": list(event.get("limitations") or []),
    }


def mrc_paths(root: str | Path) -> dict[str, Path]:
    base = Path(root) / "mrc_shadow"
    return {
        "observations": base / "observations" / "observations.jsonl",
        "graph_edges": base / "graph" / "edges.jsonl",
        "wae": base / "features" / "wae.jsonl",
        "learning": base / "learning" / "snapshots.jsonl",
    }


def append_observations(root: str | Path, observations: Iterable[Mapping]) -> int:
    rows = list(observations)
    for row in rows:
        if row.get("record_type") != "OBSERVATION":
            raise MRCError("observation_record_type_required")
        if row.get("schema_version") != SCHEMA_VERSION:
            raise MRCError("unsupported_schema_version")
    return _append(mrc_paths(root)["observations"], rows, "record_id")


def ingest_scanner_events(root: str | Path, scanner_id: str,
                          events: Iterable[Mapping], *,
                          recorded_at: Any | None = None) -> int:
    """Connect an existing scanner ledger stream to MRC without changing it."""
    observations = [
        make_scanner_observation(scanner_id, event, recorded_at=recorded_at)
        for event in events
    ]
    return append_observations(root, observations)


def append_graph_edges(root: str | Path, edges: Iterable[Mapping]) -> int:
    """Append explicit, sourced relations; never infer links from ticker/name."""
    rows = []
    for source in edges:
        row = dict(source)
        relation = str(row.get("relation_type") or "").strip().upper()
        left = str(row.get("from_id") or "").strip()
        right = str(row.get("to_id") or "").strip()
        if not relation or not left or not right or left == right:
            raise MRCError("invalid_graph_edge")
        if not row.get("source_record_id") or not row.get("known_at"):
            raise MRCError("graph_edge_requires_source_and_known_at")
        identity = {
            "from_id": left, "to_id": right, "relation_type": relation,
            "valid_from": _utc(row.get("valid_from") or row["known_at"]),
            "known_at": _utc(row["known_at"]),
            "source_record_id": str(row["source_record_id"]),
            "source_sha256": row.get("source_sha256"),
        }
        rows.append({
            "schema_version": SCHEMA_VERSION, "record_type": "GRAPH_EDGE",
            **identity, "edge_id": _sha(_canonical(identity)),
            **({"recorded_at": _utc(row["recorded_at"])} if row.get("recorded_at") else {}),
            "attributes": dict(row.get("attributes") or {}),
        })
    return _append(mrc_paths(root)["graph_edges"], rows, "edge_id")


def build_sparse_tensor(observations: Iterable[Mapping]) -> dict:
    """Build a sparse tensor view; absent cells remain absent, never zero-filled."""
    rows = list(observations)
    listings = sorted({str(x["listing_id"]) for x in rows})
    times = sorted({str(x["valid_time"]) for x in rows})
    frames = sorted({str(x["timeframe"]) for x in rows})
    scanners = sorted({str(x["scanner_id"]) for x in rows})
    cells = []
    for row in rows:
        details = row.get("payload", {}).get("details") or {}
        if not details:
            cells.append({
                "listing_id": row["listing_id"], "valid_time": row["valid_time"],
                "timeframe": row["timeframe"], "scanner_id": row["scanner_id"],
                "feature": "EVENT", "value": row.get("payload", {}).get("event_code"),
                "state": row.get("quality_status", "UNASSESSED"),
                "record_id": row["record_id"],
            })
        for feature, value in sorted(details.items()):
            cells.append({
                "listing_id": row["listing_id"], "valid_time": row["valid_time"],
                "timeframe": row["timeframe"], "scanner_id": row["scanner_id"],
                "feature": str(feature), "value": value,
                "state": row.get("quality_status", "UNASSESSED"),
                "record_id": row["record_id"],
            })
    return {
        "mode": MRC_MODE, "schema_version": SCHEMA_VERSION,
        "axis_order": ["listing_id", "valid_time", "timeframe", "scanner_id", "feature"],
        "shape": [len(listings), len(times), len(frames), len(scanners),
                  len({cell["feature"] for cell in cells})],
        "axes": {"listing_id": listings, "valid_time": times,
                 "timeframe": frames, "scanner_id": scanners,
                 "feature": sorted({cell["feature"] for cell in cells})},
        "observed_cells": len(cells), "cells": cells,
        "missingness": "SPARSE_EXPLICIT; ABSENCE_IS_NOT_ZERO",
    }


def replay_point_in_time(observations: Iterable[Mapping], *, as_of: Any):
    """Yield observations in knowledge-time order, excluding anything not yet known."""
    cutoff = _utc(as_of)
    cutoff_dt = datetime.fromisoformat(cutoff.replace("Z", "+00:00"))
    eligible = [row for row in observations if datetime.fromisoformat(
        _utc(row["known_at"]).replace("Z", "+00:00")) <= cutoff_dt]
    eligible.sort(key=lambda row: (
        datetime.fromisoformat(_utc(row["known_at"]).replace("Z", "+00:00")), str(row.get("listing_id") or ""),
        str(row.get("scanner_id") or ""), str(row.get("record_id") or ""),
    ))
    for row in eligible:
        yield row


def wae_analyze_ohlcv(bars: Iterable[Mapping], *, window: int = 128,
                      series_id: str, timeframe: str,
                      method_version: str = "wae-fft-0.1.0") -> dict:
    """Compute bounded FFT descriptors from supplied CLOSED bars only.

    The function does not fetch prices and does not infer a future cycle.
    Input bars must be strictly ordered, uniformly sampled and explicitly closed.
    """
    rows = list(bars)
    if not str(series_id or "").strip() or not str(timeframe or "").strip():
        raise MRCError("wae_series_and_timeframe_required")
    if window < 32 or len(rows) < window:
        raise MRCError("wae_insufficient_window")
    selected = rows[-window:]
    stamps, closes = [], []
    for row in selected:
        if row.get("closed") is not True:
            raise MRCError("wae_requires_closed_bars")
        stamp = _utc(row.get("bar_close_time"))
        close = float(row.get("close"))
        if not math.isfinite(close) or close <= 0:
            raise MRCError("wae_invalid_close")
        stamps.append(stamp)
        closes.append(close)
    parsed = [datetime.fromisoformat(x.replace("Z", "+00:00")) for x in stamps]
    if parsed != sorted(parsed) or len(set(parsed)) != len(parsed):
        raise MRCError("wae_timestamps_not_strictly_increasing")
    deltas = [(parsed[i] - parsed[i - 1]).total_seconds()
              for i in range(1, len(parsed))]
    if not deltas or min(deltas) <= 0:
        raise MRCError("wae_invalid_sampling_interval")
    median = float(np.median(deltas))
    if any(abs(x - median) > max(1e-6, median * 1e-6) for x in deltas):
        raise MRCError("wae_irregular_sampling")
    returns = np.diff(np.log(np.asarray(closes, dtype=float)))
    returns = returns - float(np.mean(returns))
    tapered = returns * np.hanning(len(returns))
    spectrum = np.fft.rfft(tapered)
    power = (np.abs(spectrum) ** 2).astype(float)
    if len(power) > 0:
        power[0] = 0.0
    total_power = float(np.sum(power))
    ranked = np.argsort(power[1:])[::-1][:5] + 1 if len(power) > 1 else np.array([], dtype=int)
    frequencies = np.fft.rfftfreq(len(tapered), d=1.0)
    peaks = [{
        "cycles_per_bar": float(frequencies[i]),
        "period_bars": float(1.0 / frequencies[i]),
        "power": float(power[i]),
        "phase_radians": float(np.angle(spectrum[i])),
        "power_share": float(power[i] / total_power) if total_power else None,
    } for i in ranked if frequencies[i] > 0]
    record = {
        "record_type": "FEATURE", "feature_family": "WAE",
        "schema_version": SCHEMA_VERSION, "mode": MRC_MODE,
        "feature_id": _sha(_canonical({
            "series_id": series_id, "timeframe": timeframe,
            "start": stamps[0], "end": stamps[-1],
            "window": window, "method_version": method_version,
        })),
        "series_id": str(series_id), "timeframe": str(timeframe),
        "start_time": stamps[0], "end_time": stamps[-1],
        "known_at": stamps[-1], "sampling_seconds": median,
        "input_series_type": "LOG_RETURN", "window_length": window,
        "method_id": "DFT_RFFT_HANN", "method_version": method_version,
        "mean_log_return": float(np.mean(np.diff(np.log(closes)))),
        "return_volatility": float(np.std(np.diff(np.log(closes)), ddof=1)),
        "spectral_power": total_power, "dominant_frequencies": peaks,
        "archetype_matches": [], "archetype_library": list(WAE_ARCHETYPES),
        "status": "OBSERVED", "interpretation": "DESCRIPTIVE_ONLY",
        "limitations": [
            "FFT peaks are descriptive, not guaranteed future cycles.",
            "No archetype classifier or predictive threshold is calibrated.",
            "Only supplied closed bars were used.",
        ],
    }
    return record



def replay_wae_universe(series_by_listing: Mapping[str, Mapping], *,
                        window: int = 128) -> dict:
    """Run the same bounded WAE replay independently for each supplied listing.

    This is a deterministic local replay over caller-supplied OHLCV only. It
    does not fetch missing data, combine listings, or fabricate empty bars.
    """
    results = {}
    for listing_id in sorted(series_by_listing):
        item = series_by_listing[listing_id]
        try:
            feature = wae_analyze_ohlcv(
                item.get("bars") or (), window=window,
                series_id=str(item.get("series_id") or listing_id),
                timeframe=str(item.get("timeframe") or ""),
            )
            results[listing_id] = {"status": "AVAILABLE", "feature": feature}
        except MRCError as exc:
            results[listing_id] = {
                "status": "NOT_EVALUABLE", "reason": str(exc), "feature": None,
            }
        except (TypeError, ValueError, OverflowError) as exc:
            results[listing_id] = {
                "status": "ERROR", "reason": type(exc).__name__, "feature": None,
            }
    counts = defaultdict(int)
    for result in results.values():
        counts[result["status"]] += 1
    return {
        "mode": MRC_MODE, "window": int(window),
        "instruments_total": len(results), "by_status": dict(sorted(counts.items())),
        "results": results,
        "limitations": [
            "Only caller-supplied closed bars are replayed.",
            "Coverage is measured per listing; missing series are not imputed.",
            "This WAE replay does not execute scanner detectors or alter their outputs.",
        ],
    }

def append_wae_features(root: str | Path, features: Iterable[Mapping]) -> int:
    rows = list(features)
    for row in rows:
        if row.get("feature_family") != "WAE" or row.get("record_type") != "FEATURE":
            raise MRCError("wae_feature_required")
    return _append(mrc_paths(root)["wae"], rows, "feature_id")


def build_learning_snapshot(directional_outcomes: Iterable[Mapping], *,
                            known_before: Any, model_version: str = "mrc-shadow-descriptive-0.1"):
    """Descriptive SHADOW cohort only; refuses trade-simulation outcomes.

    No model weights are fitted. A later learning/calibration stage must use
    a frozen training cutoff and a separate chronological holdout.
    """
    cutoff = _utc(known_before)
    groups = defaultdict(lambda: {"matured": 0, "correct": 0, "wrong": 0, "flat": 0})
    for row in directional_outcomes:
        if row.get("record_type") != "DIRECTIONAL_OUTCOME":
            raise MRCError("directional_outcome_only_trade_simulation_forbidden")
        if _utc(row.get("known_at") or row.get("evaluation_time")) > cutoff:
            continue
        if str(row.get("status") or "").upper() != "MATURED":
            continue
        family = str(row.get("scanner_id") or "").upper()
        if family not in SCANNER_FAMILIES:
            raise MRCError("unsupported_scanner_in_directional_outcome")
        outcome = str(row.get("outcome_class") or "").upper()
        if outcome not in {"CORRECT", "WRONG", "FLAT"}:
            continue
        groups[family]["matured"] += 1
        groups[family][outcome.lower()] += 1
    payload = {key: dict(value) for key, value in sorted(groups.items())}
    return {
        "record_type": "LEARNING_SNAPSHOT", "mode": MRC_MODE,
        "schema_version": SCHEMA_VERSION, "model_version": model_version,
        "training_known_before": cutoff, "created_at": _utc(datetime.now(timezone.utc)),
        "calibration_status": "NOT_CALIBRATED",
        "learning_policy": "DESCRIPTIVE_COUNTS_ONLY",
        "by_scanner": payload,
        "trade_simulation_outcomes_used": False,
        "holdout_status": "NOT_RUN",
        "limitations": [
            "No model weights or scanner weights are learned.",
            "Chronological holdout and sufficient mature samples are required.",
        ],
    }


def append_learning_snapshot(root: str | Path, snapshot: Mapping) -> int:
    if snapshot.get("mode") != MRC_MODE:
        raise MRCError("shadow_mode_required")
    row = dict(snapshot)
    row["recorded_at"] = _utc(row.get("created_at") or row.get("training_known_before"))
    row["snapshot_id"] = _sha(_canonical(row))
    return _append(mrc_paths(root)["learning"], [row], "snapshot_id")
