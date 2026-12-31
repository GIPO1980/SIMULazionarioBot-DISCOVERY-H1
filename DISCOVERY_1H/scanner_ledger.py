"""Append-only per-scanner JSONL ledgers with verifiable hash chains."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping


SCANNERS = {"CANDLE", "TREND", "LONG", "SHORT", "BANDS", "CLOUD", "GAP", "VOLUME", "FRATTALI", "FAKE", "MA_CROSS"}
POSITIVE = {"TARGET_FIRST", "HORIZON_POSITIVE"}
NEGATIVE = {"STOP_FIRST", "HORIZON_NEGATIVE"}
NEUTRAL = {"HORIZON_NEUTRAL"}
NON_SCORING = {"PENDING", "UNAVAILABLE", "NOT_EVALUABLE", "AMBIGUOUS_SAME_BAR", "ERROR"}
VALID_OUTCOMES = POSITIVE | NEGATIVE | NEUTRAL | NON_SCORING
CERTIFIED_SOURCES = {"FRATTAB_CERTIFIED", "HISTORICAL_ARCHIVE_CERTIFIED", "MRC_CERTIFIED_ARCHIVE"}


class LedgerError(ValueError):
    """Invalid record, provenance or append-only history conflict."""


def _canonical(value):
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise LedgerError("invalid_json_record") from exc


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utc(value):
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise LedgerError("timezone_required")
    return dt.astimezone(timezone.utc).isoformat()


class _Lock:
    def __init__(self, path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            import fcntl
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        except ImportError:
            pass  # On platforms without fcntl, require a single writer.
        return self

    def __exit__(self, *_):
        if self.handle:
            try:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            except ImportError:
                pass
            self.handle.close()


def read_verified(path):
    file = Path(path)
    if not file.exists():
        return []
    rows = []
    previous = "0" * 64
    with file.open(encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, 1):
            if not line.endswith("\n"):
                raise LedgerError(f"incomplete_trailing_record:{line_no}")
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise LedgerError(f"invalid_json_line:{line_no}") from exc
            if not isinstance(item, dict) or item.get("previous_hash") != previous:
                raise LedgerError(f"broken_hash_chain:{line_no}")
            check = dict(item)
            supplied_hash = check.pop("record_hash", None)
            if supplied_hash != _sha(_canonical(check)):
                raise LedgerError(f"invalid_record_hash:{line_no}")
            previous = supplied_hash
            rows.append(item)
    return rows


def _append(path, records, identity_key):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    added = 0
    with _Lock(path.with_suffix(path.suffix + ".lock")):
        existing = read_verified(path)
        known = {row[identity_key]: row for row in existing}
        previous = existing[-1]["record_hash"] if existing else "0" * 64
        with path.open("a", encoding="utf-8", newline="\n") as stream:
            for source in records:
                item = dict(source)
                identity = item.get(identity_key)
                if not identity:
                    raise LedgerError(f"missing_{identity_key}")
                if identity in known:
                    old = {k: v for k, v in known[identity].items() if k not in {"record_hash", "previous_hash"}}
                    new = {k: v for k, v in item.items() if k not in {"record_hash", "previous_hash"}}
                    if _canonical(old) != _canonical(new):
                        raise LedgerError(f"immutable_record_conflict:{identity}")
                    continue
                item["previous_hash"] = previous
                item["record_hash"] = _sha(_canonical(item))
                stream.write(_canonical(item) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
                previous = item["record_hash"]
                known[identity] = item
                added += 1
    return added


def scanner_paths(root, scanner_id):
    scanner = str(scanner_id).strip().upper()
    if scanner not in SCANNERS:
        raise LedgerError(f"unsupported_scanner:{scanner}")
    base = Path(root) / "scanners" / scanner
    paths = {name: base / name for name in ("events", "outcomes", "stats", "manifests")}
    for path in paths.values():
        path.mkdir(parents=True, exist_ok=True)
    paths.update({
        "events_file": paths["events"] / "events.jsonl",
        "outcomes_file": paths["outcomes"] / "outcomes.jsonl",
        "stats_file": paths["stats"] / "history.jsonl",
        "stats_latest": paths["stats"] / "latest.json",
    })
    return paths


def make_event(scanner_id, *, listing, timeframe, bar_close_time, event_code, direction,
               scanner_version, config, details, reference_close=None, data_manifest_sha256=None):
    scanner = str(scanner_id).strip().upper()
    if scanner not in SCANNERS:
        raise LedgerError(f"unsupported_scanner:{scanner}")
    listing_id = str(listing.get("listing_id") or "").strip().upper()
    ticker = str(listing.get("ticker") or listing.get("symbol") or "").strip().upper()
    mic = str(listing.get("mic") or "").strip().upper()
    currency = str(listing.get("currency") or "").strip().upper()
    isin = str(listing.get("isin") or "").strip().upper()
    instrument_class = str(listing.get("instrument_class") or "UNKNOWN").strip().upper()
    market = str(listing.get("market") or mic).strip().upper()
    provider = str(listing.get("provider") or "").strip().upper()
    tradingview_symbol = str(listing.get("tradingview_symbol") or listing.get("tv_symbol") or "").strip().upper()
    instrument_kind = str(listing.get("instrument_kind") or "UNKNOWN").strip().upper()
    if instrument_class in {"EQUITY", "STOCK", "SHARE"}:
        if not (ticker and mic and currency and isin):
            raise LedgerError("equity_listing_requires_ticker_mic_currency_isin")
    elif instrument_class in {"INDEX", "INDICE"}:
        if not (ticker and (market or provider) and tradingview_symbol):
            raise LedgerError("index_listing_requires_ticker_market_provider_and_tv_symbol")
    elif instrument_class in {"COMMODITY", "COMMODITIES", "FUTURE", "FUTURES"}:
        if not (ticker and (market or provider) and tradingview_symbol):
            raise LedgerError("commodity_listing_requires_ticker_market_provider_and_tv_symbol")
        if instrument_kind not in {"CONTINUOUS_FUTURE", "CONTRACT", "CASH", "SPOT"}:
            raise LedgerError("future_cash_kind_must_be_explicit")
    elif not (ticker and mic and currency):
        raise LedgerError("listing_identity_incomplete")
    tf = str(timeframe).strip().lower()
    code = str(event_code).strip().upper()
    side = str(direction).strip().upper()
    if not tf or not code or side not in {"LONG", "SHORT", "NEUTRAL"}:
        raise LedgerError("invalid_event_fields")
    version = str(scanner_version or "unknown")
    stamp = _utc(bar_close_time)
    config_hash = _sha(_canonical(config))
    manifest = str(data_manifest_sha256 or "").lower()
    if manifest and (len(manifest) != 64 or any(c not in "0123456789abcdef" for c in manifest)):
        raise LedgerError("invalid_data_manifest_sha256")
    identity = {
        "scanner_id": scanner, "listing_id": listing_id, "ticker": ticker, "mic": mic,
        "currency": currency, "isin": isin, "instrument_class": instrument_class, "market": market,
        "provider": provider, "tradingview_symbol": tradingview_symbol, "instrument_kind": instrument_kind,
        "data_manifest_sha256": manifest or None,
        "timeframe": tf, "bar_close_time": stamp,
        "event_code": code, "direction": side, "scanner_version": version,
        "config_sha256": config_hash,
    }
    reference = None if reference_close is None else float(reference_close)
    if reference is not None and (not math.isfinite(reference) or reference <= 0):
        raise LedgerError("invalid_reference_close")
    return {
        "schema_version": 1, **identity, "event_id": _sha(_canonical(identity)),
        "observed_at": stamp, "reference_close": reference, "config": dict(config), "details": dict(details),
        "data_manifest_sha256": manifest or None,
        "detection_status": "OBSERVED", "outcome_status": "PENDING",
    }


def append_manifest(root, scanner_id, manifest):
    """Append immutable scanner/data provenance metadata in the scanner manifest area."""
    paths = scanner_paths(root, scanner_id)
    row = dict(manifest)
    row["scanner_id"] = str(scanner_id).strip().upper()
    if row["scanner_id"] not in SCANNERS:
        raise LedgerError("unsupported_scanner")
    row["created_at"] = _utc(row["created_at"]) if row.get("created_at") else None
    digest = str(row.get("manifest_sha256") or "").lower()
    if digest and (len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest)):
        raise LedgerError("invalid_manifest_sha256")
    payload = {k: v for k, v in row.items() if k not in {"created_at", "manifest_id", "manifest_sha256"}}
    row["manifest_sha256"] = digest or _sha(_canonical(payload))
    row["manifest_id"] = str(row.get("manifest_id") or row["manifest_sha256"])
    return _append(paths["manifests"] / "manifests.jsonl", [row], "manifest_id")


def append_events(root, scanner_id, events):
    paths = scanner_paths(root, scanner_id)
    records = list(events)
    if any(str(row.get("scanner_id", "")).upper() != str(scanner_id).upper() for row in records):
        raise LedgerError("scanner_partition_mismatch")
    return _append(paths["events_file"], records, "event_id")


def append_outcomes(root, scanner_id, outcomes):
    paths = scanner_paths(root, scanner_id)
    known = {row["event_id"] for row in read_verified(paths["events_file"])}
    existing = read_verified(paths["outcomes_file"])
    terminal = {}
    def scope(row):
        return (row.get("event_id"), _canonical(row.get("policy") or {}), str(row.get("evaluator_version") or "unknown"))
    final_states = POSITIVE | NEGATIVE | NEUTRAL | {"AMBIGUOUS_SAME_BAR", "NOT_EVALUABLE"}
    for old in existing:
        if str(old.get("status") or "").upper() in final_states:
            terminal[scope(old)] = str(old["status"]).upper()
    records = []
    for source in outcomes:
        row = dict(source)
        if row.get("event_id") not in known:
            raise LedgerError("orphan_outcome")
        row["status"] = str(row.get("status") or "").upper()
        if row["status"] not in VALID_OUTCOMES:
            raise LedgerError(f"invalid_outcome_status:{row['status']}")
        try:
            row = normalize_outcome(row)
        except ValueError as exc:
            raise LedgerError(str(exc)) from exc
        if scope(row) in terminal and row["status"] != terminal[scope(row)]:
            raise LedgerError("terminal_outcome_cannot_be_revised")
        if row["status"] in final_states:
            terminal[scope(row)] = row["status"]
        if row["status"] in POSITIVE | NEGATIVE:
            if str(row.get("source") or "").upper() not in CERTIFIED_SOURCES or not row.get("horizon_end"):
                raise LedgerError("scoring_outcome_requires_certified_source_and_horizon")
            manifest = str(row.get("source_manifest_sha256") or "").lower()
            if len(manifest) != 64 or any(c not in "0123456789abcdef" for c in manifest):
                raise LedgerError("scoring_outcome_requires_manifest_sha256")
        records.append(row)
    return _append(paths["outcomes_file"], records, "outcome_id")


def _wilson(successes, total):
    if total <= 0:
        return None
    z = 1.959963984540054
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return [round(max(0, centre - margin) * 100, 2), round(min(1, centre + margin) * 100, 2)]


def _statistics_for_cohort(events, latest, minimum_sample):
    dimensions = ("scanner_id", "timeframe", "event_code", "listing_id", "scanner_version")
    def empty():
        return {"detected": 0, "confirmed": 0, "contradicted": 0, "neutral": 0,
                "ambiguous": 0, "pending": 0, "unavailable": 0, "not_evaluable": 0, "error": 0}
    groups = {name: defaultdict(empty) for name in ("overall", *dimensions)}
    outcome_classes, outcome_details = defaultdict(empty), defaultdict(empty)
    for event in events:
        outcome = latest.get(event["event_id"], {})
        outcome_class = str(outcome.get("outcome_class") or "PENDING").upper()
        field = ({"CONFIRMATION": "confirmed", "CONTRADICTION": "contradicted",
                  "NEUTRAL": "neutral", "AMBIGUOUS": "ambiguous",
                  "UNAVAILABLE": "unavailable", "NOT_EVALUABLE": "not_evaluable",
                  "ERROR": "error"}.get(outcome_class, "pending"))
        for dimension, group in groups.items():
            key = "ALL" if dimension == "overall" else str(event.get(dimension) or "UNKNOWN")
            group[key]["detected"] += 1
            group[key][field] += 1
        outcome_classes[outcome_class]["detected"] += 1
        outcome_classes[outcome_class][field] += 1
        detail = str(outcome.get("outcome_detail") or "UNSPECIFIED").upper()
        outcome_details[detail]["detected"] += 1
        outcome_details[detail][field] += 1

    def finish(group):
        result = {}
        for key, counts in sorted(group.items()):
            denominator = counts["confirmed"] + counts["contradicted"]
            row = dict(counts)
            row.update({
                "matured_directional_denominator": denominator,
                "confirmation_rate_pct": round(counts["confirmed"] / denominator * 100, 2) if denominator else None,
                "contradiction_rate_pct": round(counts["contradicted"] / denominator * 100, 2) if denominator else None,
                "confirmation_wilson_95_pct": _wilson(counts["confirmed"], denominator),
                "contradiction_wilson_95_pct": _wilson(counts["contradicted"], denominator),
                "statistically_informative": denominator >= minimum_sample,
            })
            result[key] = row
        return result

    return {
        "events_total": len(events),
        "overall": finish(groups["overall"])["ALL"], "by_scanner": finish(groups["scanner_id"]),
        "by_timeframe": finish(groups["timeframe"]), "by_pattern": finish(groups["event_code"]),
        "by_listing": finish(groups["listing_id"]), "by_scanner_version": finish(groups["scanner_version"]),
        "by_outcome_class": finish(outcome_classes), "by_outcome_detail": finish(outcome_details),
    }


def build_statistics(events, outcomes, minimum_sample=30):
    """Build isolated statistical experiments per frozen policy/evaluator cohort."""
    events, outcomes = list(events), list(outcomes)
    if int(minimum_sample) < 1:
        raise LedgerError("minimum_sample_must_be_positive")
    event_map = {row["event_id"]: row for row in events}
    latest = {}
    cohort_definitions = {}
    for raw in outcomes:
        try:
            outcome = normalize_outcome(raw)
        except ValueError as exc:
            raise LedgerError(str(exc)) from exc
        event_id = outcome.get("event_id")
        if event_id not in event_map:
            raise LedgerError(f"orphan_outcome:{event_id}")
        status = str(outcome.get("status") or "").upper()
        if status in POSITIVE | NEGATIVE:
            if str(outcome.get("source") or "").upper() not in CERTIFIED_SOURCES or not outcome.get("horizon_end"):
                raise LedgerError("uncertified_scoring_outcome")
            manifest = str(outcome.get("source_manifest_sha256") or "").lower()
            if len(manifest) != 64 or any(c not in "0123456789abcdef" for c in manifest):
                raise LedgerError("missing_scoring_manifest")
        definition = {"policy": outcome.get("policy") or {},
                      "evaluator_version": outcome.get("evaluator_version") or "unknown"}
        cohort_id = _sha(_canonical(definition))
        cohort_definitions[cohort_id] = definition
        key = (event_id, cohort_id)
        ordering = (_utc(outcome["evaluated_at"]), str(outcome.get("outcome_id") or ""))
        if key not in latest or ordering > latest[key][0]:
            latest[key] = (ordering, outcome)

    cohorts = {}
    for cohort_id, definition in sorted(cohort_definitions.items()):
        cohort_latest = {
            event_id: value[1] for (event_id, cid), value in latest.items() if cid == cohort_id
        }
        # Only events explicitly evaluated under this experiment belong to its
        # denominator. A different policy must never create artificial PENDING rows.
        cohort_events = [event_map[event_id] for event_id in cohort_latest]
        report = _statistics_for_cohort(cohort_events, cohort_latest, int(minimum_sample))
        cohorts[cohort_id] = {"policy_id": cohort_id, **definition, **report}

    single = next(iter(cohorts.values())) if len(cohorts) == 1 else None
    result = {
        "schema_version": 2, "generated_at": datetime.now(timezone.utc).isoformat(),
        "minimum_sample": int(minimum_sample), "events_total": len(events), "outcomes_total": len(outcomes),
        "policy_cohorts": cohorts,
        "policy_cohort_count": len(cohorts), "overall": None,
        "policy_mixing": False,
    }
    # Backward-compatible flat view only when exactly one experiment exists.
    if single is not None:
        result.update({k: v for k, v in single.items()
                       if k not in {"policy_id", "policy", "evaluator_version", "events_total"}})
        result["outcome_policy_id"] = single["policy_id"]
    else:
        result["outcome_policy_id"] = None
    return result


def refresh_statistics(root, scanner_id, minimum_sample=30):
    paths = scanner_paths(root, scanner_id)
    report = build_statistics(read_verified(paths["events_file"]), read_verified(paths["outcomes_file"]), minimum_sample)
    _append(paths["stats_file"], [report], "generated_at")
    fd, temporary = tempfile.mkstemp(dir=str(paths["stats"]), prefix="latest-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(_canonical(report) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, paths["stats_latest"])
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return report
