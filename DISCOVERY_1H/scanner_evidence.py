"""Append-only detector opportunities, independent adjudications and point-in-time context."""
from __future__ import annotations

from collections import defaultdict

from scanner_ledger import (
    LedgerError, SCANNERS, _append, _canonical, _sha, _utc,
    read_verified, scanner_paths,
)

DECISIONS = {"DETECTED", "NOT_DETECTED", "NOT_RUN", "INELIGIBLE"}
ADJUDICATION_STATES = {"PENDING", "ADJUDICATED", "DISPUTED", "UNAVAILABLE"}
REFERENCE_LABELS = {"PRESENT", "ABSENT", "UNAVAILABLE"}


def _scanner_paths(root, scanner_id):
    paths = scanner_paths(root, scanner_id)
    base = paths["events_file"].parent
    paths.update({
        "opportunities_file": base / "opportunities" / "opportunities.jsonl",
        "adjudications_file": base / "opportunities" / "adjudications.jsonl",
        "context_file": base / "context" / "snapshots.jsonl",
    })
    for key in ("opportunities_file", "adjudications_file", "context_file"):
        paths[key].parent.mkdir(parents=True, exist_ok=True)
    return paths


def make_opportunity(scanner_id, *, listing_id, timeframe, window_close_time,
                     scanner_version, config_sha256, data_manifest_sha256,
                     detector_decision, event_id=None, eligibility_reason=None):
    """Freeze one scanner opportunity, including explicit non-detections."""
    scanner = str(scanner_id).strip().upper()
    if scanner not in SCANNERS:
        raise LedgerError(f"unsupported_scanner:{scanner}")
    listing = str(listing_id or "").strip().upper()
    tf = str(timeframe or "").strip().lower()
    decision = str(detector_decision or "").strip().upper()
    if not listing or not tf or decision not in DECISIONS:
        raise LedgerError("invalid_opportunity_identity_or_decision")
    if decision == "DETECTED" and not event_id:
        raise LedgerError("detected_opportunity_requires_event_id")
    if decision != "DETECTED" and event_id:
        raise LedgerError("non_detection_cannot_link_event")
    if decision == "INELIGIBLE" and not eligibility_reason:
        raise LedgerError("ineligible_opportunity_requires_reason")
    for name, value in (("config_sha256", config_sha256), ("data_manifest_sha256", data_manifest_sha256)):
        digest = str(value or "").lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise LedgerError(f"invalid_{name}")
    stamp = _utc(window_close_time)
    identity = {
        "scanner_id": scanner, "listing_id": listing, "timeframe": tf,
        "window_close_time": stamp, "scanner_version": str(scanner_version or "unknown"),
        "config_sha256": str(config_sha256).lower(),
        "data_manifest_sha256": str(data_manifest_sha256).lower(),
    }
    opportunity_id = _sha(_canonical(identity))
    return {"schema_version": 1, **identity, "opportunity_id": opportunity_id,
            "detector_decision": decision, "event_id": event_id,
            "eligibility_reason": str(eligibility_reason or "") or None,
            "recorded_at": stamp}


def append_opportunities(root, scanner_id, opportunities):
    paths = _scanner_paths(root, scanner_id)
    records = list(opportunities)
    if any(str(row.get("scanner_id", "")).upper() != str(scanner_id).upper() for row in records):
        raise LedgerError("scanner_partition_mismatch")
    known_events = {row["event_id"]: row for row in read_verified(paths["events_file"])}
    for row in records:
        if row.get("detector_decision") == "DETECTED":
            event = known_events.get(row.get("event_id"))
            if event is None:
                raise LedgerError("opportunity_event_missing")
            expected = {
                "scanner_id": event["scanner_id"], "listing_id": event["listing_id"],
                "timeframe": event["timeframe"], "window_close_time": event["observed_at"],
                "scanner_version": event["scanner_version"],
                "config_sha256": event["config_sha256"],
                "data_manifest_sha256": event.get("data_manifest_sha256") or "",
            }
            if any(row.get(key) != value for key, value in expected.items()):
                raise LedgerError("opportunity_event_identity_mismatch")
    return _append(paths["opportunities_file"], records, "opportunity_id")


def append_adjudications(root, scanner_id, adjudications):
    """Append independent reference labels; never overwrite the opportunity."""
    paths = _scanner_paths(root, scanner_id)
    opportunities = {row["opportunity_id"] for row in read_verified(paths["opportunities_file"])}
    rows = []
    for source in adjudications:
        row = dict(source)
        if row.get("opportunity_id") not in opportunities:
            raise LedgerError("orphan_adjudication")
        state = str(row.get("adjudication_status") or "").upper()
        label = str(row.get("reference_label") or "").upper()
        if state not in ADJUDICATION_STATES or label not in REFERENCE_LABELS:
            raise LedgerError("invalid_adjudication_fields")
        if state == "ADJUDICATED":
            if label not in {"PRESENT", "ABSENT"}:
                raise LedgerError("adjudicated_reference_requires_present_or_absent")
            if not row.get("reference_protocol_id") or not row.get("reference_protocol_version"):
                raise LedgerError("adjudication_requires_versioned_reference_protocol")
            if not row.get("reference_evidence_id"):
                raise LedgerError("adjudication_requires_evidence_id")
            digest = str(row.get("reference_manifest_sha256") or "").lower()
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise LedgerError("adjudication_requires_reference_manifest")
            row["reference_manifest_sha256"] = digest
        row["adjudication_status"] = state
        row["reference_label"] = label
        row["adjudicated_at"] = _utc(row["adjudicated_at"])
        identity = {k: v for k, v in row.items() if k != "adjudication_id"}
        row["adjudication_id"] = _sha(_canonical(identity))
        rows.append(row)
    return _append(paths["adjudications_file"], rows, "adjudication_id")


def build_detector_statistics(opportunities, adjudications):
    """Confusion matrix only from independently adjudicated PRESENT/ABSENT cases."""
    opportunities = {row["opportunity_id"]: row for row in opportunities}
    latest = {}
    for row in adjudications:
        oid = row.get("opportunity_id")
        if oid not in opportunities:
            raise LedgerError("orphan_adjudication")
        key = (_utc(row["adjudicated_at"]), str(row.get("adjudication_id") or ""))
        if oid not in latest or key > latest[oid][0]:
            latest[oid] = (key, row)
    counts = defaultdict(int)
    excluded = defaultdict(int)
    for oid, opportunity in opportunities.items():
        adjudication = latest.get(oid, (None, {}))[1]
        if adjudication.get("adjudication_status") != "ADJUDICATED":
            excluded[adjudication.get("adjudication_status", "NOT_ADJUDICATED")] += 1
            continue
        label = adjudication.get("reference_label")
        decision = opportunity.get("detector_decision")
        if label not in {"PRESENT", "ABSENT"} or decision not in {"DETECTED", "NOT_DETECTED"}:
            excluded["INELIGIBLE_OR_UNSCORABLE"] += 1
            continue
        cell = {
            ("DETECTED", "PRESENT"): "true_positive",
            ("DETECTED", "ABSENT"): "false_positive",
            ("NOT_DETECTED", "PRESENT"): "false_negative",
            ("NOT_DETECTED", "ABSENT"): "true_negative",
        }[(decision, label)]
        counts[cell] += 1
    tp, fp, fn, tn = (counts[k] for k in ("true_positive", "false_positive", "false_negative", "true_negative"))
    precision_den = tp + fp
    recall_den = tp + fn
    specificity_den = tn + fp
    f1_den = 2 * tp + fp + fn
    return {
        "opportunities_total": len(opportunities),
        "adjudicated_scored_total": tp + fp + fn + tn,
        "true_positive": tp, "false_positive": fp,
        "true_negative": tn, "false_negative": fn,
        "precision_pct": round(tp / precision_den * 100, 2) if precision_den else None,
        "recall_pct": round(tp / recall_den * 100, 2) if recall_den else None,
        "specificity_pct": round(tn / specificity_den * 100, 2) if specificity_den else None,
        "f1_pct": round(2 * tp / f1_den * 100, 2) if f1_den else None,
        "excluded": dict(sorted(excluded.items())),
        "reference_basis": "INDEPENDENT_VERSIONED_ADJUDICATION",
    }


def make_context_snapshot(scanner_id, *, event_id, as_of, features, context_version):
    """Freeze only point-in-time features with explicit provenance and missingness."""
    scanner = str(scanner_id).strip().upper()
    if scanner not in SCANNERS or not event_id or not context_version:
        raise LedgerError("invalid_context_identity")
    cutoff = _utc(as_of)
    normalized = {}
    for name, raw in dict(features).items():
        if not str(name).strip() or not isinstance(raw, dict):
            raise LedgerError("invalid_context_feature")
        item = dict(raw)
        observed = item.get("observed_at")
        if observed is None:
            raise LedgerError(f"context_feature_missing_timestamp:{name}")
        observed = _utc(observed)
        if observed > cutoff:
            raise LedgerError(f"context_lookahead:{name}")
        if not item.get("timeframe") or not item.get("calculation_version") or not item.get("source"):
            raise LedgerError(f"context_feature_missing_provenance:{name}")
        if item.get("value") is None:
            if not item.get("missing_reason"):
                raise LedgerError(f"context_null_requires_reason:{name}")
        elif not item.get("unit"):
            raise LedgerError(f"context_feature_missing_unit:{name}")
        item["observed_at"] = observed
        normalized[str(name)] = item
    identity = {"scanner_id": scanner, "event_id": str(event_id),
                "as_of": cutoff, "context_version": str(context_version)}
    return {"schema_version": 1, **identity, "features": normalized,
            "context_id": _sha(_canonical(identity))}


def append_context_snapshots(root, scanner_id, snapshots):
    paths = _scanner_paths(root, scanner_id)
    events = {row["event_id"]: row for row in read_verified(paths["events_file"])}
    rows = list(snapshots)
    for row in rows:
        if row.get("scanner_id") != str(scanner_id).strip().upper():
            raise LedgerError("scanner_partition_mismatch")
        event = events.get(row.get("event_id"))
        if event is None:
            raise LedgerError("orphan_context_snapshot")
        if _utc(row.get("as_of")) != event["observed_at"]:
            raise LedgerError("context_snapshot_must_match_event_time")
    return _append(paths["context_file"], rows, "context_id")


def read_scanner_evidence(root, scanner_id):
    paths = _scanner_paths(root, scanner_id)
    return {
        "opportunities": read_verified(paths["opportunities_file"]),
        "adjudications": read_verified(paths["adjudications_file"]),
        "context_snapshots": read_verified(paths["context_file"]),
    }
