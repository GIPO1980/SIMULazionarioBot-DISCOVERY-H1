"""Explicitly gated, resumable H1 acquisition and immutable local staging.

Planning is read-only. Provider requests require both the pipeline approval
and H1_ALLOW_PROVIDER_DOWNLOAD=YES. This module never writes Market Fabric
or MEGA.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

DEFAULT_H1_START_UTC = datetime(2026, 8, 16, tzinfo=timezone.utc)

from H1_identity_coverage import inspect_identity_and_coverage
from H1_tradingview_provider import fetch_closed_H1
from H1_provider_contract import validate_provider_payload
from H1_acquisition_staging import stage_new_H1_bars


class AcquisitionGateError(RuntimeError):
    """Invalid acquisition approval, checkpoint, or staged evidence."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_missing_history_plan(
    catalog_path: str | Path,
    identity_report_path: str | Path,
    database_path: str | Path,
    *,
    as_of_utc: datetime | None = None,
    window_start_utc: datetime = DEFAULT_H1_START_UTC,
) -> dict[str, Any]:
    """Build a read-only H1 plan from 2026-08-16; only VERIFIED identities qualify."""
    if window_start_utc.tzinfo is None:
        raise AcquisitionGateError("window_start_must_be_timezone_aware")
    report = inspect_identity_and_coverage(
        catalog_path, identity_report_path, database_path,
        as_of_utc=as_of_utc, window_start_utc=window_start_utc,
    )
    records = json.loads(Path(identity_report_path).read_text(encoding="utf-8"))["records"]
    status_by_id = {x["canonical_listing_id"]: x for x in records}
    coverage_by_id = {x["canonical_listing_id"]: x for x in report["coverage"]}
    plan: list[dict[str, Any]] = []
    excluded: list[dict[str, str]] = []
    coverage_blockers: list[dict[str,str]] = []
    for listing_id, identity in status_by_id.items():
        if str(identity.get("status", "")).upper() != "VERIFIED":
            excluded.append({"listing_id": listing_id, "reason": "IDENTITY_NOT_VERIFIED"})
            continue
        coverage = coverage_by_id.get(listing_id, {})
        if coverage.get("status") != "NO_REGISTERED_H1_PARTITION":
            reason=coverage.get("status", "COVERAGE_NOT_CLASSIFIED")
            excluded.append({"listing_id":listing_id,"reason":reason})
            coverage_blockers.append({
                "listing_id":listing_id,"reason":reason,
                "detail":"registered partition metadata alone does not prove complete H1 bar coverage from 2026-08-16",
            })
            continue
        plan.append({
            "canonical_listing_id": listing_id,
            "ticker": identity["ticker"],
            "market_fabric_instrument_id": identity["market_fabric_instrument_id"],
            "provider_name": identity["provider_name"],
            "provider_symbol": identity["provider_symbol"],
            "tradingview_symbol": identity["tradingview_symbol"],
            "market_fabric_listing_id": identity["market_fabric_listing_id"],
            "status": "ELIGIBLE_NO_REGISTERED_H1_PARTITION",
        })
    return {
        "schema_version": "1.0",
        "catalog_sha256": report["catalog_sha256"],
        "identity_report_sha256": report["identity_report_sha256"],
        "window_start_utc": report["window_start_utc"],
        "window_end_utc": report["window_end_utc"],
        "eligible_missing_partition_count": len(plan),
        "eligible_listing_count": len(plan),
        "verified_identity_count": report["verified_identity_count"],
        "unresolved_identity_count": report["unresolved_identity_count"],
        "pending_identity_count": report["pending_identity_count"],
        "non_verified_identity_count": report["non_verified_identity_count"],
        "excluded_count": len(excluded),
        "coverage_blockers": coverage_blockers,
        "eligible": plan,
        "excluded": excluded,
        "partial_or_existing_partitions_are_not_refetched": True,
        "read_only": True,
    }


def _load_resume_checkpoint(run_dir: Path, eligible: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    manifest = run_dir / "staged_manifest.jsonl"
    if not manifest.exists():
        return {}
    if manifest.is_symlink() or not manifest.is_file():
        raise AcquisitionGateError("staged_manifest_unsafe")
    completed: dict[str, dict[str, Any]] = {}
    for line_no, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AcquisitionGateError("staged_manifest_corrupt_line:" + str(line_no)) from exc
        listing_id = str(row.get("listing_id", ""))
        relative = Path(str(row.get("object_name", "")))
        if (
            listing_id not in eligible
            or listing_id in completed
            or row.get("market_fabric_listing_id") != eligible[listing_id]["market_fabric_listing_id"]
            or relative.is_absolute()
            or ".." in relative.parts
            or not relative.parts
        ):
            raise AcquisitionGateError("staged_manifest_duplicate_or_unsafe_entry:" + str(line_no))
        object_path = (run_dir / relative).resolve()
        if run_dir.resolve() not in object_path.parents or not object_path.is_file():
            raise AcquisitionGateError("resumed_staged_object_missing:" + listing_id)
        if _sha(object_path.read_bytes()) != row.get("content_sha256"):
            raise AcquisitionGateError("resumed_staged_object_sha256_mismatch:" + listing_id)
        manifest_sha = str(row.get("manifest_sha256", "")).lower()
        if len(manifest_sha) != 64 or any(ch not in "0123456789abcdef" for ch in manifest_sha):
            raise AcquisitionGateError("resumed_object_manifest_sha256_invalid:" + listing_id)
        completed[listing_id] = row
    return completed


def execute_missing_history_plan(
    plan: dict[str, Any],
    stage_root: str | Path,
    *,
    confirm_downloads: bool,
    fetcher: Callable[..., dict[str, Any]] = fetch_closed_H1,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Fetch only eligible identities, append immutable objects and resume by plan fingerprint."""
    if confirm_downloads is not True:
        raise AcquisitionGateError("explicit_download_confirmation_required")
    if os.environ.get("H1_ALLOW_PROVIDER_DOWNLOAD") != "YES":
        raise AcquisitionGateError("H1_ALLOW_PROVIDER_DOWNLOAD_must_be_YES")
    if plan.get("schema_version") != "1.0" or not isinstance(plan.get("eligible"), list):
        raise AcquisitionGateError("invalid_acquisition_plan")
    if not plan["eligible"]:
        return {"status":"STAGED","completed_count":0,"resumed_count":0,
                "failed_count":0,"completed":[],"failures":[],
                "run_directory":None,"manifest_path":None,
                "market_fabric_written":False,"mega_written":False}

    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise AcquisitionGateError("staging_timestamp_must_be_timezone_aware")
    start = datetime.fromisoformat(plan["window_start_utc"])
    end = datetime.fromisoformat(plan["window_end_utc"])
    if start.tzinfo is None or end.tzinfo is None or start >= end:
        raise AcquisitionGateError("acquisition_window_invalid")

    eligible = {str(x["canonical_listing_id"]): x for x in plan["eligible"]}
    if len(eligible) != len(plan["eligible"]):
        raise AcquisitionGateError("duplicate_eligible_canonical_listing_id")
    original_root=Path(stage_root).expanduser()
    if original_root.is_symlink():
        raise AcquisitionGateError("staging_root_must_not_be_symlink")
    root = original_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    run_identity = {
        "catalog_sha256": plan.get("catalog_sha256"),
        "identity_report_sha256": plan.get("identity_report_sha256"),
        "window_start_utc": plan.get("window_start_utc"),
        "window_end_utc": plan.get("window_end_utc"),
        "eligible_listing_ids": sorted(eligible),
    }
    run_key = _sha(json.dumps(run_identity, sort_keys=True, separators=(",", ":")).encode())[:20]
    run_dir = root / ("H1-" + run_key)
    if run_dir.is_symlink():
        raise AcquisitionGateError("staging_run_directory_must_not_be_symlink")
    run_dir.mkdir(exist_ok=True)
    completed_by_id = _load_resume_checkpoint(run_dir, eligible)
    resumed_count = len(completed_by_id)
    failures: list[dict[str, str]] = []
    manifest_path = run_dir / "staged_manifest.jsonl"

    for listing_id, identity in eligible.items():
        if listing_id in completed_by_id:
            continue
        try:
            request_identity = {
                "canonical_listing_id": listing_id,
                "status": "VERIFIED",
                "provider_name": identity["provider_name"],
                "provider_symbol": identity["provider_symbol"],
                "tradingview_symbol": identity["tradingview_symbol"],
                "ticker": identity["ticker"],
                "provider_name": identity["provider_name"],
                "market_fabric_instrument_id": identity["market_fabric_instrument_id"],
            }
            result = fetcher(request_identity, start_utc=start, end_utc=end)
            if (
                result.get("timeframe") != "1h"
                or result.get("all_bars_closed") is not True
                or result.get("provider_version") != "0.5.0"
                or result.get("provider_symbol") != identity["provider_symbol"]
                or result.get("tradingview_symbol") != identity["tradingview_symbol"]
            ):
                raise AcquisitionGateError("provider_result_not_certified_closed_H1")
            contract_payload = {
                "provider_id": "tradingview_sdk_0_5_0",
                "provider_symbol": result["provider_symbol"],
                "timeframe": result["timeframe"],
                "bars": [{
                    "timestamp_utc": bar["bar_open_time_utc"],
                    "is_closed": bar["closed"],
                    "open": bar["open"],
                    "high": bar["high"],
                    "low": bar["low"],
                    "close": bar["close"],
                    "volume": bar["volume"],
                    "session_id": bar.get("session_id"),
                } for bar in result["bars"]],
            }
            validated = validate_provider_payload(
                contract_payload,
                listing={"provider_symbol": identity["provider_symbol"]},
                since_utc=start,
                until_utc=end,
            )
            if validated["bar_count"] != len(result["bars"]):
                raise AcquisitionGateError("provider_contract_bar_count_mismatch")
            staged = stage_new_H1_bars(
                listing_id=identity["market_fabric_listing_id"],
                provider_symbol=identity["provider_symbol"],
                bars=validated["bars"],
                staging_root=run_dir,
                run_id=run_dir.name,
            )
            if staged.get("status") not in {"STAGED", "ALREADY_STAGED"} or not staged.get("object_path"):
                raise AcquisitionGateError("provider_returned_no_new_staged_bars")
            object_path = Path(staged["object_path"]).resolve()
            object_name = object_path.relative_to(run_dir).as_posix()
            row = {
                "catalog_sha256": plan["catalog_sha256"],
                "identity_report_sha256": plan["identity_report_sha256"],
                "listing_id": listing_id,
                "market_fabric_listing_id": identity["market_fabric_listing_id"],
                "ticker": identity["ticker"],
                "market_fabric_instrument_id": identity["market_fabric_instrument_id"],
                "object_name": object_name,
                "local_object_path": str(object_path),
                "content_sha256": staged["content_sha256"],
                "manifest_sha256": staged["manifest_sha256"],
                "byte_size": object_path.stat().st_size,
                "row_count": staged["new_bar_count"],
                "timeframe": "1h",
                "provider": "tradingview-sdk",
                "provider_name": identity["provider_name"],
                "provider_symbol": identity["provider_symbol"],
                "provider_version": "0.5.0",
                "tradingview_symbol": identity["tradingview_symbol"],
                "interval_start_utc": staged["interval_start_utc"],
                "interval_end_utc": staged["interval_end_utc"],
                "staged_at_utc": current.astimezone(timezone.utc).isoformat(),
                "append_only": True,
            }
            payload = (json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
            flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            fd = os.open(manifest_path, flags, 0o600)
            try:
                view = memoryview(payload)
                while view:
                    written = os.write(fd, view)
                    if written <= 0:
                        raise AcquisitionGateError("staged_manifest_append_failed")
                    view = view[written:]
                os.fsync(fd)
            finally:
                os.close(fd)
            completed_by_id[listing_id] = row
        except Exception as exc:
            failures.append({
                "listing_id": listing_id,
                "error_type": type(exc).__name__,
                "detail": str(exc),
            })

    completed = list(completed_by_id.values())
    return {
        "status": "STAGED" if not failures else "PARTIAL",
        "run_directory": str(run_dir),
        "manifest_path": str(manifest_path),
        "completed_count": len(completed),
        "resumed_count": resumed_count,
        "failed_count": len(failures),
        "completed": completed,
        "failures": failures,
        "market_fabric_written": False,
        "mega_written": False,
    }
