"""Shared H1-event validation against strictly subsequent higher timeframes.

This module evaluates market response, not detector correctness. H1 and H4
results remain separate; the H1-to-H4 comparison is conditional and never
replaces the unconditional H4 result.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Mapping, Sequence


VERSION = "1.0.0"
OUTCOME_TAXONOMY_VERSION = "1.0.0"
CERTIFIED_SOURCES = {
    "FRATTAB_CERTIFIED",
    "HISTORICAL_ARCHIVE_CERTIFIED",
    "MRC_CERTIFIED_ARCHIVE",
}
SUPPORTED_VALIDATION_TIMEFRAMES = {"1h", "4h", "1d", "1w"}
DIRECTIONAL_POSITIVE = {"TARGET_FIRST", "HORIZON_POSITIVE"}
DIRECTIONAL_NEGATIVE = {"STOP_FIRST", "HORIZON_NEGATIVE"}
DIRECTIONAL_MATURE = DIRECTIONAL_POSITIVE | DIRECTIONAL_NEGATIVE


class MultiTimeframeError(ValueError):
    """Invalid event, policy, bar sequence or statistical cohort."""


def _utc(value) -> datetime:
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except (TypeError, ValueError) as exc:
        raise MultiTimeframeError("invalid_timestamp") from exc
    if dt.tzinfo is None:
        raise MultiTimeframeError("timezone_required")
    return dt.astimezone(timezone.utc)


def _canonical(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise MultiTimeframeError("invalid_json_value") from exc


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _number(value, name: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise MultiTimeframeError("invalid_" + name) from exc
    if not math.isfinite(number):
        raise MultiTimeframeError("invalid_" + name)
    return number


def _validate_mature_outcome_provenance(row: Mapping) -> None:
    if str(row.get("source") or "").upper() not in CERTIFIED_SOURCES:
        raise MultiTimeframeError("mature_outcome_source_not_certified")
    manifest = str(row.get("source_manifest_sha256") or "").lower()
    if len(manifest) != 64 or any(c not in "0123456789abcdef" for c in manifest):
        raise MultiTimeframeError("mature_outcome_manifest_invalid")
    if not row.get("horizon_end") or row.get("terminal_close") is None:
        raise MultiTimeframeError("mature_outcome_horizon_or_close_missing")


def _timeframe(value: str) -> str:
    aliases = {
        "H1": "1h", "60M": "1h", "1H": "1h",
        "H4": "4h", "240M": "4h", "4H": "4h",
        "D": "1d", "1D": "1d", "DAILY": "1d",
        "W": "1w", "1W": "1w", "WEEKLY": "1w",
    }
    raw = str(value or "").strip()
    return aliases.get(raw.upper(), raw.lower())


def _is_H1(value: str) -> bool:
    return str(value or "").strip().lower() in {"1h", "H1", "1 hour"}


@dataclass(frozen=True)
class MultiTimeframePolicy:
    validation_timeframe: str
    horizon_bars: int
    target_pct: float
    stop_pct: float
    neutral_band_pct: float = 0.0
    anchor_mode: str = "H1_EVENT"
    condition_on_status: str | None = None

    def validate(self) -> None:
        tf = _timeframe(self.validation_timeframe)
        if tf not in SUPPORTED_VALIDATION_TIMEFRAMES:
            raise MultiTimeframeError("unsupported_validation_timeframe")
        anchor_mode = str(self.anchor_mode or "").strip().upper()
        condition = str(self.condition_on_status or "").strip().upper() or None
        if anchor_mode not in {"H1_EVENT", "PRIOR_TIMEFRAME_CLOSE"}:
            raise MultiTimeframeError("invalid_anchor_mode")
        if anchor_mode == "H1_EVENT" and condition is not None:
            raise MultiTimeframeError("condition_status_requires_prior_timeframe_anchor")
        if anchor_mode == "PRIOR_TIMEFRAME_CLOSE":
            if tf != "4h" or condition not in {
                "TARGET_FIRST", "HORIZON_POSITIVE", "STOP_FIRST", "HORIZON_NEGATIVE",
                "ANY_MATURED",
            }:
                raise MultiTimeframeError("invalid_h1_to_h4_condition_policy")
        if not isinstance(self.horizon_bars, int) or isinstance(self.horizon_bars, bool) or self.horizon_bars < 1:
            raise MultiTimeframeError("invalid_policy_horizon")
        try:
            target, stop, neutral = (
                float(self.target_pct), float(self.stop_pct), float(self.neutral_band_pct)
            )
        except (TypeError, ValueError) as exc:
            raise MultiTimeframeError("invalid_policy_threshold") from exc
        if not all(math.isfinite(value) for value in (target, stop, neutral)):
            raise MultiTimeframeError("non_finite_policy_threshold")
        if target <= 0 or stop <= 0 or neutral < 0:
            raise MultiTimeframeError("invalid_policy_threshold")

    def frozen(self) -> dict:
        self.validate()
        return {
            **asdict(self),
            "validation_timeframe": _timeframe(self.validation_timeframe),
            "target_pct": float(self.target_pct),
            "stop_pct": float(self.stop_pct),
            "neutral_band_pct": float(self.neutral_band_pct),
            "anchor_mode": str(self.anchor_mode).strip().upper(),
            "condition_on_status": str(self.condition_on_status).strip().upper()
                if self.condition_on_status else None,
        }


def policy_cohort_id(policy: MultiTimeframePolicy) -> str:
    """Stable identifier for a timeframe + threshold + horizon experiment."""
    return _sha(_canonical({"policy": policy.frozen(), "evaluator_version": VERSION}))


def evaluate_timeframe_outcome(
    event: Mapping,
    future_bars: Sequence[Mapping],
    *,
    policy: MultiTimeframePolicy,
    evaluated_at,
    source: str,
    source_manifest_sha256: str,
    conditioning_outcome: Mapping | None = None,
) -> dict:
    """Evaluate an H1 event using closed bars wholly after its anchor.

    Each bar must carry bar_open_time, bar_close_time, timeframe, OHLC and
    closed=True. Requiring bar_open_time >= the active anchor prevents a
    higher-TF candle from leaking prices before the H1 event or H1 close.
    """
    frozen_policy = policy.frozen()
    tf = frozen_policy["validation_timeframe"]
    evaluated = _utc(evaluated_at)
    source = str(source or "").strip().upper()
    manifest = str(source_manifest_sha256 or "").strip().lower()
    if source not in CERTIFIED_SOURCES:
        raise MultiTimeframeError("certified_source_required")
    if len(manifest) != 64 or any(c not in "0123456789abcdef" for c in manifest):
        raise MultiTimeframeError("source_manifest_sha256_required")

    event_id = str(event.get("event_id") or "").strip()
    if not event_id:
        raise MultiTimeframeError("event_id_required")
    if not _is_H1(event.get("timeframe")):
        raise MultiTimeframeError("source_event_must_be_H1")
    event_close = _utc(event.get("bar_close_time"))
    if evaluated < event_close:
        raise MultiTimeframeError("evaluated_at_before_event")
    anchor_time = event_close
    conditioning_outcome_id = None
    if frozen_policy["anchor_mode"] == "PRIOR_TIMEFRAME_CLOSE":
        if conditioning_outcome is None:
            raise MultiTimeframeError("conditioning_outcome_required")
        if str(conditioning_outcome.get("event_id") or "") != event_id:
            raise MultiTimeframeError("conditioning_event_mismatch")
        if _timeframe(conditioning_outcome.get("validation_timeframe")) != "1h":
            raise MultiTimeframeError("conditioning_outcome_must_be_h1")
        conditioned_status = str(conditioning_outcome.get("status") or "").upper()
        if frozen_policy["condition_on_status"] == "ANY_MATURED":
            if conditioned_status not in DIRECTIONAL_MATURE:
                raise MultiTimeframeError("conditioning_status_not_mature")
        elif conditioned_status != frozen_policy["condition_on_status"]:
            raise MultiTimeframeError("conditioning_status_mismatch")
        if str(conditioning_outcome.get("direction") or "").upper() != str(event.get("direction") or "NEUTRAL").strip().upper():
            raise MultiTimeframeError("conditioning_direction_mismatch")
        if str(conditioning_outcome.get("source") or "").upper() not in CERTIFIED_SOURCES:
            raise MultiTimeframeError("conditioning_source_not_certified")
        conditioning_manifest = str(conditioning_outcome.get("source_manifest_sha256") or "").lower()
        if len(conditioning_manifest) != 64 or any(c not in "0123456789abcdef" for c in conditioning_manifest):
            raise MultiTimeframeError("conditioning_manifest_invalid")
        if not conditioning_outcome.get("outcome_id"):
            raise MultiTimeframeError("conditioning_outcome_id_required")
        if not conditioning_outcome.get("horizon_end"):
            raise MultiTimeframeError("conditioning_outcome_missing_horizon_end")
        if conditioning_outcome.get("terminal_close") is None:
            raise MultiTimeframeError("conditioning_outcome_missing_terminal_close")
        anchor_time = _utc(conditioning_outcome["horizon_end"])
        if anchor_time <= event_close:
            raise MultiTimeframeError("conditioning_anchor_not_after_H1_event")
        conditioning_outcome_id = str(conditioning_outcome["outcome_id"])
    elif conditioning_outcome is not None:
        raise MultiTimeframeError("unexpected_conditioning_outcome")
    if evaluated < anchor_time:
        raise MultiTimeframeError("evaluated_at_before_validation_anchor")
    side = str(event.get("direction") or "NEUTRAL").strip().upper()
    if side not in {"LONG", "SHORT", "NEUTRAL"}:
        raise MultiTimeframeError("invalid_event_direction")

    entry = None
    terminal_close = None
    bars_used = 0
    horizon_end = None
    last_bar_open = None
    status = "PENDING"
    reason = "horizon_not_mature"

    if side == "NEUTRAL":
        status, reason = "NOT_EVALUABLE", "non_directional_event"
    elif (
        (conditioning_outcome is not None and conditioning_outcome.get("terminal_close") is None)
        or (conditioning_outcome is None and event.get("reference_close") is None)
    ):
        status, reason = "NOT_EVALUABLE", "missing_event_reference_close"
    else:
        entry_value = (
            conditioning_outcome.get("terminal_close")
            if conditioning_outcome is not None else event.get("reference_close")
        )
        entry = _number(entry_value, "reference_close")
        if entry <= 0:
            raise MultiTimeframeError("reference_close_must_be_positive")
        target = entry * (1 + frozen_policy["target_pct"] / 100) if side == "LONG" else entry * (1 - frozen_policy["target_pct"] / 100)
        stop = entry * (1 - frozen_policy["stop_pct"] / 100) if side == "LONG" else entry * (1 + frozen_policy["stop_pct"] / 100)

        previous_open = None
        previous_close = anchor_time
        for bar in future_bars:
            if bars_used >= frozen_policy["horizon_bars"]:
                break
            bar_tf = _timeframe(bar.get("timeframe"))
            if bar_tf != tf:
                raise MultiTimeframeError("future_bar_timeframe_mismatch")
            opened = _utc(bar.get("bar_open_time"))
            closed_at = _utc(bar.get("bar_close_time"))
            if opened < anchor_time:
                raise MultiTimeframeError("higher_timeframe_bar_overlaps_anchor")
            if closed_at <= opened:
                raise MultiTimeframeError("invalid_bar_time_range")
            if opened < previous_close or (previous_open is not None and opened <= previous_open):
                raise MultiTimeframeError("future_bars_overlap_or_unordered")
            if closed_at > evaluated:
                raise MultiTimeframeError("future_bar_after_evaluated_at")
            if bar.get("closed") is not True:
                raise MultiTimeframeError("forming_bar_not_allowed")
            o, h, l, c = (_number(bar.get(k), k) for k in ("open", "high", "low", "close"))
            if min(o, h, l, c) <= 0 or h < max(o, c, l) or l > min(o, c, h):
                raise MultiTimeframeError("invalid_future_ohlc")

            bars_used += 1
            previous_open, previous_close = opened, closed_at
            last_bar_open = opened.isoformat()
            horizon_end = closed_at.isoformat()
            terminal_close = c
            target_hit = h >= target if side == "LONG" else l <= target
            stop_hit = l <= stop if side == "LONG" else h >= stop
            if target_hit and stop_hit:
                status, reason = "AMBIGUOUS_SAME_BAR", "target_and_stop_same_bar"
                break
            if target_hit:
                status, reason = "TARGET_FIRST", "target_first"
                break
            if stop_hit:
                status, reason = "STOP_FIRST", "stop_first"
                break

        if status == "PENDING" and bars_used == 0:
            status, reason = "UNAVAILABLE", "no_future_closed_bars"
        if status == "PENDING" and bars_used == frozen_policy["horizon_bars"]:
            signed_return = (terminal_close / entry - 1) * (1 if side == "LONG" else -1) * 100
            if signed_return > frozen_policy["neutral_band_pct"]:
                status, reason = "HORIZON_POSITIVE", "above_neutral_band"
            elif signed_return < -frozen_policy["neutral_band_pct"]:
                status, reason = "HORIZON_NEGATIVE", "below_neutral_band"
            else:
                status, reason = "HORIZON_NEUTRAL", "inside_neutral_band"

    cohort_id = policy_cohort_id(policy)
    identity = {
        "event_id": event_id,
        "policy_id": cohort_id,
        "status": status,
        "horizon_end": horizon_end,
        "bars_used": bars_used,
        "evaluated_at": evaluated.isoformat(),
        "source": source,
        "source_manifest_sha256": manifest,
        "evaluator_version": VERSION,
        "anchor_time": anchor_time.isoformat(),
        "conditioning_outcome_id": conditioning_outcome_id,
    }
    outcome_id = _sha(_canonical(identity))
    positive = status in DIRECTIONAL_POSITIVE
    negative = status in DIRECTIONAL_NEGATIVE
    return {
        "schema_version": 1,
        "outcome_id": outcome_id,
        "event_id": event_id,
        "validation_timeframe": tf,
        "anchor_mode": frozen_policy["anchor_mode"],
        "anchor_time": anchor_time.isoformat(),
        "condition_on_status": frozen_policy["condition_on_status"],
        "conditioned_on_status": (
            str(conditioning_outcome.get("status") or "").upper()
            if conditioning_outcome is not None else None
        ),
        "conditioning_outcome_id": conditioning_outcome_id,
        "status": status,
        "outcome_class": (
            "CONFIRMATION" if status in DIRECTIONAL_POSITIVE else
            "CONTRADICTION" if status in DIRECTIONAL_NEGATIVE else
            "NEUTRAL" if status == "HORIZON_NEUTRAL" else
            "AMBIGUOUS" if status == "AMBIGUOUS_SAME_BAR" else
            "NOT_EVALUABLE" if status == "NOT_EVALUABLE" else
            "UNAVAILABLE" if status == "UNAVAILABLE" else
            "ERROR" if status == "ERROR" else
            "PENDING"
        ),
        "outcome_taxonomy_version": OUTCOME_TAXONOMY_VERSION,
        "outcome_detail": None,
        "direction": side,
        "entry_reference": entry,
        "terminal_close": terminal_close,
        "bars_used": bars_used,
        "last_bar_open": last_bar_open,
        "horizon_end": horizon_end,
        "evaluated_at": evaluated.isoformat(),
        "policy": frozen_policy,
        "policy_id": cohort_id,
        "evaluator_version": VERSION,
        "source": source,
        "source_manifest_sha256": manifest,
        "reason": reason,
        "scoring_eligible": positive or negative,
    }


def _wilson(successes: int, total: int):
    if total <= 0:
        return None
    z = 1.959963984540054
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    margin = z * math.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / denominator
    return [round(max(0, centre - margin) * 100, 2),
            round(min(1, centre + margin) * 100, 2)]


def _rate(rows, minimum_sample: int) -> dict:
    target_successes = sum(row.get("status") == "TARGET_FIRST" for row in rows)
    target_failures = sum(row.get("status") == "STOP_FIRST" for row in rows)
    target_denominator = target_successes + target_failures
    horizon_successes = sum(row.get("status") == "HORIZON_POSITIVE" for row in rows)
    horizon_failures = sum(row.get("status") == "HORIZON_NEGATIVE" for row in rows)
    horizon_denominator = horizon_successes + horizon_failures
    return {
        "target_first_successes": target_successes,
        "stop_first_failures": target_failures,
        "target_stop_denominator": target_denominator,
        "target_first_success_rate_pct": (
            round(target_successes / target_denominator * 100, 2) if target_denominator else None
        ),
        "target_stop_wilson_95_pct": _wilson(target_successes, target_denominator),
        "target_stop_statistically_informative": target_denominator >= minimum_sample,
        "horizon_positive": horizon_successes,
        "horizon_negative": horizon_failures,
        "horizon_directional_denominator": horizon_denominator,
        "horizon_directional_success_rate_pct": (
            round(horizon_successes / horizon_denominator * 100, 2) if horizon_denominator else None
        ),
        "horizon_directional_wilson_95_pct": _wilson(horizon_successes, horizon_denominator),
        "horizon_directional_statistically_informative": horizon_denominator >= minimum_sample,
        "matured_directional_denominator": target_denominator + horizon_denominator,
        "minimum_sample": minimum_sample,
    }

def build_h1_h4_comparison(
    events: Sequence[Mapping],
    outcomes: Sequence[Mapping],
    *,
    h1_policy: MultiTimeframePolicy,
    h4_policy: MultiTimeframePolicy,
    h4_sequential_policy: MultiTimeframePolicy,
    minimum_sample: int = 30,
) -> dict:
    """Compare direct H4 results with H4 results begun only after H1 matures.

    The sequential H4 cohort is anchored at the H1 outcome close and uses that
    close as its entry reference. It is never allowed to reuse H4 bars that
    overlap the H1 observation window.
    """
    if minimum_sample < 1:
        raise MultiTimeframeError("minimum_sample_must_be_positive")
    h1_frozen = h1_policy.frozen()
    h4_frozen = h4_policy.frozen()
    seq_frozen = h4_sequential_policy.frozen()
    if h1_frozen["validation_timeframe"] != "1h" or h1_frozen["anchor_mode"] != "H1_EVENT":
        raise MultiTimeframeError("h1_policy_must_be_H1_anchored")
    if h4_frozen["validation_timeframe"] != "4h" or h4_frozen["anchor_mode"] != "H1_EVENT":
        raise MultiTimeframeError("h4_baseline_policy_must_be_H1_anchored")
    if (seq_frozen["validation_timeframe"] != "4h"
            or seq_frozen["anchor_mode"] != "PRIOR_TIMEFRAME_CLOSE"
            or seq_frozen["condition_on_status"] != "ANY_MATURED"):
        raise MultiTimeframeError("h4_sequential_policy_must_follow_any_mature_h1")
    for field in ("horizon_bars", "target_pct", "stop_pct", "neutral_band_pct"):
        if h4_frozen[field] != seq_frozen[field]:
            raise MultiTimeframeError("h4_baseline_and_sequential_policy_mismatch")

    h1_policy_id = policy_cohort_id(h1_policy)
    h4_policy_id = policy_cohort_id(h4_policy)
    h4_sequential_policy_id = policy_cohort_id(h4_sequential_policy)
    event_map = {}
    for event in events:
        event_id = str(event.get("event_id") or "")
        if not event_id or event_id in event_map:
            raise MultiTimeframeError("missing_or_duplicate_event_id")
        if not _is_H1(event.get("timeframe")):
            raise MultiTimeframeError("comparison_requires_H1_source_events")
        event_map[event_id] = event

    latest = {"1h": {}, "4h_H1": {}, "4h_after_h1": {}}
    expected = {
        ("1h", h1_policy_id): "1h",
        ("4h", h4_policy_id): "4h_H1",
        ("4h", h4_sequential_policy_id): "4h_after_h1",
    }
    for raw in outcomes:
        row = dict(raw)
        event_id = str(row.get("event_id") or "")
        if event_id not in event_map:
            raise MultiTimeframeError("orphan_outcome")
        tf = _timeframe(row.get("validation_timeframe"))
        group = expected.get((tf, row.get("policy_id")))
        if group is None:
            continue
        policy = row.get("policy") or {}
        if _timeframe(policy.get("validation_timeframe")) != tf:
            raise MultiTimeframeError("outcome_policy_timeframe_mismatch")
        calculated_policy_id = _sha(_canonical({
            "policy": policy,
            "evaluator_version": row.get("evaluator_version") or VERSION,
        }))
        if calculated_policy_id != row.get("policy_id"):
            raise MultiTimeframeError("outcome_policy_id_mismatch")
        expected_anchor = "PRIOR_TIMEFRAME_CLOSE" if group == "4h_after_h1" else "H1_EVENT"
        if str(policy.get("anchor_mode") or "H1_EVENT").upper() != expected_anchor:
            raise MultiTimeframeError("outcome_anchor_mode_mismatch")
        if group == "4h_after_h1" and str(policy.get("condition_on_status") or "").upper() != "ANY_MATURED":
            raise MultiTimeframeError("outcome_h1_condition_policy_mismatch")
        if row.get("status") not in DIRECTIONAL_MATURE:
            continue
        _validate_mature_outcome_provenance(row)
        if str(row.get("direction") or "").upper() != str(event_map[event_id].get("direction") or "").upper():
            raise MultiTimeframeError("outcome_direction_event_mismatch")
        ordering = (_utc(row.get("evaluated_at")), str(row.get("outcome_id") or ""))
        if event_id not in latest[group] or ordering > latest[group][event_id][0]:
            latest[group][event_id] = (ordering, row)

    h1 = {key: value[1] for key, value in latest["1h"].items()}
    h4_H1 = {key: value[1] for key, value in latest["4h_H1"].items()}
    h4_seq = {key: value[1] for key, value in latest["4h_after_h1"].items()}

    # Every sequential H4 outcome must point to the exact mature H1 outcome
    # and start at its close/reference price.
    for event_id, outcome in h4_seq.items():
        prior = h1.get(event_id)
        if prior is None:
            raise MultiTimeframeError("sequential_h4_missing_mature_h1")
        if outcome.get("conditioning_outcome_id") != prior.get("outcome_id"):
            raise MultiTimeframeError("sequential_h4_conditioning_link_mismatch")
        if outcome.get("conditioned_on_status") != prior.get("status"):
            raise MultiTimeframeError("sequential_h4_conditioning_status_mismatch")
        if _utc(outcome.get("anchor_time")) != _utc(prior.get("horizon_end")):
            raise MultiTimeframeError("sequential_h4_anchor_time_mismatch")
        try:
            if not math.isclose(
                float(outcome.get("entry_reference")),
                float(prior.get("terminal_close")),
                rel_tol=1e-12,
                abs_tol=1e-12,
            ):
                raise MultiTimeframeError("sequential_h4_entry_reference_mismatch")
        except (TypeError, ValueError) as exc:
            raise MultiTimeframeError("sequential_h4_entry_reference_missing") from exc

    h1_rate = _rate(list(h1.values()), minimum_sample)
    h4_H1_rate = _rate(list(h4_H1.values()), minimum_sample)
    h4_seq_all_rate = _rate(list(h4_seq.values()), minimum_sample)

    def by_h1_status(status):
        return [
            row for event_id, row in h4_seq.items()
            if h1[event_id]["status"] == status
        ]

    h4_after_target = _rate(by_h1_status("TARGET_FIRST"), minimum_sample)
    h4_after_horizon_positive = _rate(by_h1_status("HORIZON_POSITIVE"), minimum_sample)
    h4_after_stop = _rate(by_h1_status("STOP_FIRST"), minimum_sample)
    h4_after_horizon_negative = _rate(by_h1_status("HORIZON_NEGATIVE"), minimum_sample)
    h4_after_positive = _rate(
        by_h1_status("TARGET_FIRST") + by_h1_status("HORIZON_POSITIVE"),
        minimum_sample,
    )
    h4_after_negative = _rate(
        by_h1_status("STOP_FIRST") + by_h1_status("HORIZON_NEGATIVE"),
        minimum_sample,
    )

    def delta(field, left, right):
        a, b = left.get(field), right.get(field)
        return round(a - b, 2) if a is not None and b is not None else None

    return {
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "h1_policy_id": h1_policy_id,
        "h4_H1_policy_id": h4_policy_id,
        "h4_sequential_policy_id": h4_sequential_policy_id,
        "minimum_sample": minimum_sample,
        "h1_matured_events": len(h1),
        "h1_status_counts": dict(sorted(Counter(
            row["status"] for row in h1.values()
        ).items())),
        "h4_H1_matured_events": len(h4_H1),
        "h4_after_h1_matured_events": len(h4_seq),
        "h4_after_h1_condition_counts": dict(sorted(Counter(
            row.get("conditioned_on_status", "UNKNOWN") for row in h4_seq.values()
        ).items())),
        "h1_h4_sequential_linked_events": len(set(h1) & set(h4_seq)),
        "h1_all_matured": h1_rate,
        "h4_H1_baseline": h4_H1_rate,
        "h4_after_any_mature_h1": h4_seq_all_rate,
        "h4_after_h1_target_first": h4_after_target,
        "h4_after_h1_horizon_positive": h4_after_horizon_positive,
        "h4_after_h1_stop_first": h4_after_stop,
        "h4_after_h1_horizon_negative": h4_after_horizon_negative,
        "h4_after_h1_directional_positive": h4_after_positive,
        "h4_after_h1_directional_negative": h4_after_negative,
        "h4_target_first_delta_vs_sequential_baseline_pp": delta(
            "target_first_success_rate_pct", h4_after_target, h4_seq_all_rate
        ),
        "h4_target_first_delta_vs_H1_baseline_pp": delta(
            "target_first_success_rate_pct", h4_after_target, h4_H1_rate
        ),
        "h4_horizon_directional_delta_vs_sequential_baseline_pp": delta(
            "horizon_directional_success_rate_pct", h4_after_positive, h4_seq_all_rate
        ),
        "interpretation": "SEQUENTIAL_DESCRIPTIVE_ONLY_NO_MRC_ROUTING",
    }


def evaluate_and_record_timeframe_outcome(
    event: Mapping,
    future_bars: Sequence[Mapping],
    *,
    root,
    scanner_id: str,
    policy: MultiTimeframePolicy,
    evaluated_at,
    source: str,
    source_manifest_sha256: str,
    conditioning_outcome: Mapping | None = None,
) -> dict:
    """Evaluate one higher-timeframe cohort and append it to the scanner ledger."""
    scanner = str(scanner_id or "").strip().upper()
    if str(event.get("scanner_id") or "").strip().upper() != scanner:
        raise MultiTimeframeError("event_scanner_partition_mismatch")
    if conditioning_outcome is not None:
        paths = scanner_paths(root, scanner)
        saved = read_verified(paths["outcomes_file"])
        matching = [
            row for row in saved
            if row.get("outcome_id") == conditioning_outcome.get("outcome_id")
            and row.get("event_id") == event.get("event_id")
        ]
        stored_conditioning = (
            {key: value for key, value in matching[0].items()
             if key not in {"previous_hash", "record_hash"}}
            if len(matching) == 1 else None
        )
        if stored_conditioning != dict(conditioning_outcome):
            raise MultiTimeframeError("conditioning_outcome_not_verified_in_scanner_ledger")
    outcome = evaluate_timeframe_outcome(
        event, future_bars, policy=policy, evaluated_at=evaluated_at,
        source=source, source_manifest_sha256=source_manifest_sha256,
        conditioning_outcome=conditioning_outcome,
    )
    append_outcomes(root, scanner, [outcome])
    return outcome


def build_scanner_h1_h4_report(
    root,
    scanner_id: str,
    *,
    h1_policy: MultiTimeframePolicy,
    h4_policy: MultiTimeframePolicy,
    h4_sequential_policy: MultiTimeframePolicy,
    minimum_sample: int = 30,
) -> dict:
    """Read verified scanner ledgers and build the sequential H1-to-H4 report."""
    scanner = str(scanner_id or "").strip().upper()
    paths = scanner_paths(root, scanner)
    events = read_verified(paths["events_file"])
    outcomes = read_verified(paths["outcomes_file"])
    return build_h1_h4_comparison(
        events,
        outcomes,
        h1_policy=h1_policy,
        h4_policy=h4_policy,
        h4_sequential_policy=h4_sequential_policy,
        minimum_sample=minimum_sample,
    )

def build_timeframe_statistics(
    events: Sequence[Mapping],
    outcomes: Sequence[Mapping],
    *,
    policies: Mapping[str, MultiTimeframePolicy],
    minimum_sample: int = 30,
) -> dict:
    """Build separate, non-mixed mature outcome statistics for H1/H4/D/W."""
    if minimum_sample < 1:
        raise MultiTimeframeError("minimum_sample_must_be_positive")
    normalized_policies = {}
    for key, policy in policies.items():
        tf = _timeframe(key)
        frozen = policy.frozen()
        if (tf not in SUPPORTED_VALIDATION_TIMEFRAMES
                or frozen["validation_timeframe"] != tf
                or frozen["anchor_mode"] != "H1_EVENT"):
            raise MultiTimeframeError("policy_mapping_timeframe_mismatch")
        if tf in normalized_policies:
            raise MultiTimeframeError("duplicate_timeframe_policy")
        normalized_policies[tf] = policy
    if not normalized_policies:
        raise MultiTimeframeError("at_least_one_timeframe_policy_required")

    event_map = {}
    for event in events:
        event_id = str(event.get("event_id") or "")
        if not event_id or event_id in event_map:
            raise MultiTimeframeError("missing_or_duplicate_event_id")
        if not _is_H1(event.get("timeframe")):
            raise MultiTimeframeError("comparison_requires_H1_source_events")
        event_map[event_id] = event

    policy_ids = {tf: policy_cohort_id(policy) for tf, policy in normalized_policies.items()}
    latest = {}
    for raw in outcomes:
        row = dict(raw)
        event_id = str(row.get("event_id") or "")
        if event_id not in event_map:
            raise MultiTimeframeError("orphan_outcome")
        tf = _timeframe(row.get("validation_timeframe"))
        if tf not in policy_ids or row.get("policy_id") != policy_ids[tf]:
            continue
        policy = row.get("policy") or {}
        if _timeframe(policy.get("validation_timeframe")) != tf:
            raise MultiTimeframeError("outcome_policy_timeframe_mismatch")
        calculated = _sha(_canonical({
            "policy": policy,
            "evaluator_version": row.get("evaluator_version") or VERSION,
        }))
        if calculated != policy_ids[tf]:
            raise MultiTimeframeError("outcome_policy_id_mismatch")
        status = str(row.get("status") or "").upper()
        if status not in {
            *DIRECTIONAL_MATURE, "HORIZON_NEUTRAL", "AMBIGUOUS_SAME_BAR",
            "PENDING", "UNAVAILABLE", "NOT_EVALUABLE", "ERROR",
        }:
            raise MultiTimeframeError("unknown_outcome_status")
        if status in DIRECTIONAL_MATURE:
            _validate_mature_outcome_provenance(row)
            if str(row.get("direction") or "").upper() != str(event_map[event_id].get("direction") or "").upper():
                raise MultiTimeframeError("outcome_direction_event_mismatch")
        key = (event_id, tf)
        ordering = (_utc(row.get("evaluated_at")), str(row.get("outcome_id") or ""))
        if key not in latest or ordering > latest[key][0]:
            latest[key] = (ordering, row)

    results = {}
    for tf in sorted(normalized_policies):
        rows = [value[1] for (event_id, row_tf), value in latest.items() if row_tf == tf]
        mature = [row for row in rows if row.get("status") in DIRECTIONAL_MATURE]
        rate = _rate(mature, minimum_sample)
        counts = Counter(str(row.get("status") or "UNKNOWN").upper() for row in rows)
        results[tf] = {
            **rate,
            "policy_id": policy_ids[tf],
            "evaluated_events": len(rows),
            "status_counts": dict(sorted(counts.items())),
            "coverage_pct": round(len(rows) / len(event_map) * 100, 2) if event_map else None,
        }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_event_count": len(event_map),
        "minimum_sample": minimum_sample,
        "timeframes": results,
        "interpretation": "DESCRIPTIVE_OUTCOME_STATISTICS",
    }


def build_scanner_multitimeframe_report(
    root,
    scanner_id: str,
    *,
    policies: Mapping[str, MultiTimeframePolicy],
    h4_sequential_policy: MultiTimeframePolicy | None = None,
    minimum_sample: int = 30,
) -> dict:
    """Read one scanner's verified ledger and report every configured TF."""
    scanner = str(scanner_id or "").strip().upper()
    paths = scanner_paths(root, scanner)
    events = read_verified(paths["events_file"])
    outcomes = read_verified(paths["outcomes_file"])
    report = build_timeframe_statistics(
        events, outcomes, policies=policies, minimum_sample=minimum_sample,
    )
    normalized = {_timeframe(key): value for key, value in policies.items()}
    if "1h" in normalized and "4h" in normalized and h4_sequential_policy is not None:
        report["h1_h4_conditional"] = build_h1_h4_comparison(
            events, outcomes,
            h1_policy=normalized["1h"],
            h4_policy=normalized["4h"],
            h4_sequential_policy=h4_sequential_policy,
            minimum_sample=minimum_sample,
        )
    else:
        report["h1_h4_conditional"] = None
    report["scanner_id"] = scanner
    return report


def build_all_scanner_multitimeframe_reports(
    root,
    *,
    policies: Mapping[str, MultiTimeframePolicy],
    scanner_ids: Sequence[str] | None = None,
    h4_sequential_policy: MultiTimeframePolicy | None = None,
    minimum_sample: int = 30,
) -> dict:
    """Build isolated reports for all specialist scanner partitions."""
    selected = sorted({str(value).strip().upper() for value in (scanner_ids or SCANNERS)})
    invalid = set(selected) - SCANNERS
    if invalid:
        raise MultiTimeframeError("unsupported_scanner:" + ",".join(sorted(invalid)))
    return {
        scanner: build_scanner_multitimeframe_report(
            root, scanner, policies=policies,
            h4_sequential_policy=h4_sequential_policy,
            minimum_sample=minimum_sample,
        )
        for scanner in selected
    }

