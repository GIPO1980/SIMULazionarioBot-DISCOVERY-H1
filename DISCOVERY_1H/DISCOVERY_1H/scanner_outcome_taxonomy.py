"""Shared, versioned outcome taxonomy for all specialist scanners.

The taxonomy classifies what happened after an immutable scanner observation.
It does not grade whether the scanner correctly recognized its own pattern.
"""
from __future__ import annotations

VERSION = "1.0.0"

# Market-response classes are mutually exclusive and deliberately broad.
CONFIRMATION = "CONFIRMATION"
CONTRADICTION = "CONTRADICTION"
NEUTRAL = "NEUTRAL"
AMBIGUOUS = "AMBIGUOUS"
PENDING = "PENDING"
UNAVAILABLE = "UNAVAILABLE"
NOT_EVALUABLE = "NOT_EVALUABLE"
ERROR = "ERROR"

_STATUS_TO_CLASS = {
    "TARGET_FIRST": CONFIRMATION,
    "HORIZON_POSITIVE": CONFIRMATION,
    "CONFIRMED": CONFIRMATION,
    "PARTIALLY_CONFIRMED": CONFIRMATION,
    "STOP_FIRST": CONTRADICTION,
    "HORIZON_NEGATIVE": CONTRADICTION,
    "CONTRADICTED": CONTRADICTION,
    "HORIZON_NEUTRAL": NEUTRAL,
    "NEUTRAL": NEUTRAL,
    "AMBIGUOUS_SAME_BAR": AMBIGUOUS,
    "AMBIGUOUS": AMBIGUOUS,
    "PENDING": PENDING,
    "UNAVAILABLE": UNAVAILABLE,
    "NOT_EVALUABLE": NOT_EVALUABLE,
    "ERROR": ERROR,
}

# Optional, scanner-specific diagnostic labels. These are never inferred from
# a generic negative outcome: the scanner's frozen evaluator must supply them.
DIAGNOSTIC_DETAILS = {
    "FALSE_BREAKOUT",
    "FAILED_CONTINUATION",
    "FAILED_REVERSAL",
    "NO_FOLLOW_THROUGH",
    "EXHAUSTION",
    "PARTIAL_CONFIRMATION",
    "GAP_OPEN",
    "GAP_APPROACHING",
    "GAP_PARTIAL_FILL",
    "GAP_FILLED",
    "GAP_INVALIDATED",
    "GAP_EXPIRED",
    "FAKE_MOVE_CONFIRMED",
    "RECLAIM_AFTER_BREAKDOWN",
    "REJECTION_AFTER_BREAKOUT",
    "OTHER",
}


def classify_status(status: str) -> str:
    """Map a raw evaluator status to the shared market-response class."""
    key = str(status or "").strip().upper()
    try:
        return _STATUS_TO_CLASS[key]
    except KeyError as exc:
        raise ValueError(f"unknown_outcome_status:{key}") from exc


def normalize_outcome(record: dict) -> dict:
    """Return a copy with canonical class/version while preserving raw status."""
    row = dict(record)
    expected = classify_status(row.get("status"))
    supplied = row.get("outcome_class")
    if supplied is not None and str(supplied).strip().upper() != expected:
        raise ValueError("outcome_class_status_mismatch")
    row["outcome_class"] = expected
    row["outcome_taxonomy_version"] = str(
        row.get("outcome_taxonomy_version") or VERSION
    )
    detail = row.get("outcome_detail")
    if detail is not None:
        detail = str(detail).strip().upper()
        if detail not in DIAGNOSTIC_DETAILS:
            raise ValueError(f"unknown_outcome_detail:{detail}")
        row["outcome_detail"] = detail
    return row
