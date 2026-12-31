"""Concrete, fail-closed adapters for the six-stage H1 campaign.

Adapters call repository components and inspect real local/remote resources.
A missing provider, source artifact, remote read-back proof, or scanner engine
is a BLOCKED gate, never a synthetic PASS.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from H1_pipeline import STAGES, StageResult


REPO_ROOT = Path(__file__).resolve().parent
EXPECTED_LISTINGS = 212
MEGA_ROOT = "mega:DATA/SIMULAZIONARIO_EVIDENZE_CERTIFICATE"
SCANNER_MODULES = {name: "H1_scanner_replay" for name in
    ("CANDLE","VOLUME","CLOUD","BANDS","GAP","FAKE","LONG","SHORT","TREND")}


def _blocked(reason: str, **evidence: Any) -> StageResult:
    return StageResult("BLOCKED", evidence=evidence, reason=reason)


def _json_file(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def catalog_reconciliation() -> StageResult:
    """Reconcile the canonical 212-listing file without mutating source data."""
    catalog_path = REPO_ROOT / "data" / "canonical_listing_universe_212.csv"
    try:
        from H1_catalog_reconciliation import reconcile_catalog
        report = reconcile_catalog(catalog_path)
    except Exception as exc:
        return _blocked(
            "canonical_212_catalog_reconciliation_failed",
            catalog_path=str(catalog_path),
            exception_type=type(exc).__name__,
            detail=str(exc),
        )
    return StageResult(
        "PASS",
        evidence={
            "catalog": report,
            "four_logical_views": ["INDICES", "COMMODITIES", "ISSUERS_UNDERLYINGS", "LISTINGS"],
            "reconciliation_scope": "canonical rows, lot counts, unique listing and identity keys, source fingerprint",
            "identity_and_H1_gates_remain_separate": True,
        },
    )


def identity_and_H1_gate() -> StageResult:
    """Classify 212 identities and inspect registered H1 coverage without writes."""
    report_value = os.environ.get("H1_IDENTITY_REPORT")
    database_value = os.environ.get("H1_DATABASE")
    if not report_value or not database_value:
        return _blocked("identity_report_and_database_paths_must_be_explicit",
            identity_report_configured=bool(report_value), database_configured=bool(database_value),
            expected_report_schema="1.0; catalog_sha256; 212 explicit records")
    report_path = Path(report_value).expanduser().resolve()
    database_path = Path(database_value).expanduser().resolve()
    if not report_path.is_file() or not database_path.is_file():
        return _blocked("identity_report_or_database_missing",
            identity_report_exists=report_path.is_file(), database_exists=database_path.is_file())
    try:
        from market_fabric_v2.storage_schema import verify_database
        schema = verify_database(database_path)
        if not schema.get("valid"):
            return _blocked("local_market_fabric_schema_invalid", schema=schema)
        from H1_identity_coverage import inspect_identity_and_coverage
        result = inspect_identity_and_coverage(
            REPO_ROOT / "data" / "canonical_listing_universe_212.csv",
            report_path, database_path)
        return StageResult("PASS", evidence={
            "market_fabric_schema": schema,
            "identity_and_coverage": result,
            "only_verified_identities_are_acquisition_eligible": True,
            "unresolved_identities_are_classified_and_skipped": True,
            "coverage_is_metadata_not_raw_byte_verification": True})
    except Exception as exc:
        return _blocked("identity_or_H1_coverage_inspection_failed",
            exception_type=type(exc).__name__, detail=str(exc),
            identity_report_sha256=hashlib.sha256(report_path.read_bytes()).hexdigest(),
            database_path=str(database_path))


def mega_preflight() -> StageResult:
    """Read-only MEGA reachability, quota and archive-root inspection."""
    if not shutil.which("rclone"):
        return _blocked("rclone_not_installed")
    remotes = subprocess.run(["rclone", "listremotes"], text=True, capture_output=True, check=False)
    if remotes.returncode or "mega:" not in remotes.stdout.splitlines():
        return _blocked("mega_remote_unavailable", returncode=remotes.returncode)
    about = subprocess.run(["rclone", "about", "mega:"], text=True, capture_output=True, check=False)
    parent = subprocess.run(["rclone", "lsf", "--dirs-only", "mega:DATA"],
                             text=True, capture_output=True, check=False)
    root = subprocess.run(["rclone", "lsjson", MEGA_ROOT, "--recursive"],
                          text=True, capture_output=True, check=False)
    if about.returncode or parent.returncode or root.returncode:
        return _blocked("mega_read_only_preflight_failed",
            about_returncode=about.returncode, parent_returncode=parent.returncode,
            root_returncode=root.returncode,
            stderr=(about.stderr + parent.stderr + root.stderr)[-3000:])
    try:
        objects = json.loads(root.stdout or "[]")
        if not isinstance(objects, list):
            raise ValueError("root_listing_not_array")
    except (ValueError, json.JSONDecodeError):
        return _blocked("mega_root_listing_invalid_json")
    return StageResult("PASS", evidence={
        "remote_root": MEGA_ROOT, "quota_reported": bool(about.stdout.strip()),
        "parent_listing": parent.stdout.splitlines(), "existing_object_count": len(objects),
        "read_only": True, "write_capability_probed": False,
        "write_authorization_required_at_archive_stage": "H1_ALLOW_MEGA_UPLOAD=YES"})


def progressive_H1_acquisition() -> StageResult:
    """Build the 212-listing plan; download only after both explicit gates."""
    report_value = os.environ.get("H1_IDENTITY_REPORT")
    database_value = os.environ.get("H1_DATABASE")
    if not report_value or not database_value:
        return _blocked("identity_report_and_database_paths_must_be_explicit",
            market_data_downloaded=False, mega_upload_performed=False)
    try:
        from H1_acquisition import build_missing_history_plan, execute_missing_history_plan
        plan = build_missing_history_plan(
            REPO_ROOT / "data" / "canonical_listing_universe_212.csv",
            report_value, database_value)
        plan_evidence = {k:v for k,v in plan.items() if k not in {"eligible","excluded"}}
        plan_evidence["eligible_listing_ids"] = [x["canonical_listing_id"] for x in plan["eligible"]]
        plan_evidence["excluded_by_status"] = plan["excluded"]
        if plan["verified_identity_count"] == 0:
            return _blocked("no_verified_identities_available_for_H1_acquisition",
                acquisition_plan=plan_evidence, market_data_downloaded=False)
        if plan["eligible_missing_partition_count"] == 0:
            os.environ["H1_ACQUISITION_NOOP"] = "YES"
            return StageResult("PASS", evidence={
                "acquisition_plan": plan_evidence,
                "no_new_acquisition_required": True,
                "market_data_downloaded": False, "market_fabric_written": False,
                "mega_written": False})
        stage_root = os.environ.get("H1_STAGING_ROOT")
        if not stage_root:
            return _blocked("H1_staging_root_not_configured",
                acquisition_plan=plan_evidence, market_data_downloaded=False,
                mega_upload_performed=False)
        if os.environ.get("H1_ALLOW_PROVIDER_DOWNLOAD") != "YES":
            return _blocked("explicit_provider_download_permission_missing",
                acquisition_plan=plan_evidence, market_data_downloaded=False,
                mega_upload_performed=False)
        staged = execute_missing_history_plan(
            plan, stage_root, confirm_downloads=True)
        if staged.get("run_directory"):
            os.environ["H1_STAGED_RUN_DIRECTORY"] = staged["run_directory"]
            os.environ.pop("H1_ACQUISITION_NOOP", None)
        status = "PASS" if staged["failed_count"] == 0 else "BLOCKED"
        return StageResult(status, evidence={
            "acquisition_plan": plan_evidence, "staging": staged,
            "market_fabric_written": False, "mega_written": False},
            reason=None if status == "PASS" else "one_or_more_listing_acquisitions_failed")
    except Exception as exc:
        return _blocked("H1_acquisition_plan_or_staging_failed",
            exception_type=type(exc).__name__, detail=str(exc),
            market_data_downloaded=False, mega_upload_performed=False)


def archive_manifest_verification() -> StageResult:
    """Archive new objects, then byte-materialize all verified H1 partitions for replay."""
    staged_value=os.environ.get("H1_STAGED_RUN_DIRECTORY")
    noop=os.environ.get("H1_ACQUISITION_NOOP")=="YES"
    database_value=os.environ.get("H1_DATABASE")
    identity_value=os.environ.get("H1_IDENTITY_REPORT")
    readback_root=os.environ.get("H1_SCANNER_READBACK_ROOT")
    if not database_value or not identity_value or not readback_root:
        return _blocked("database_identity_report_and_scanner_readback_root_required")
    if os.environ.get("H1_ALLOW_MEGA_READBACK")!="YES":
        return _blocked("explicit_mega_readback_permission_missing",remote_readback_performed=False)
    publication=None;readback=None;registration=None
    try:
        if staged_value:
            if os.environ.get("H1_ALLOW_MEGA_UPLOAD")!="YES":
                return _blocked("explicit_mega_upload_permission_missing",mega_upload_performed=False)
            if os.environ.get("H1_ALLOW_MARKET_FABRIC_WRITE")!="YES":
                return _blocked("explicit_market_fabric_registration_confirmation_required",
                    mega_upload_performed=False,database_written=False)
            run_dir=Path(staged_value).expanduser()
            if run_dir.is_symlink(): return _blocked("staged_run_directory_must_not_be_symlink")
            run_dir=run_dir.resolve()
            staged_manifest=run_dir/"staged_manifest.jsonl"
            if not staged_manifest.is_file():
                return _blocked("staged_manifest_missing",mega_upload_performed=False)
            catalog_path=REPO_ROOT/"data"/"canonical_listing_universe_212.csv"
            catalog_sha=hashlib.sha256(catalog_path.read_bytes()).hexdigest()
            identity_path=Path(identity_value).expanduser()
            if identity_path.is_symlink() or not identity_path.is_file():
                return _blocked("identity_report_missing_or_symlink",mega_upload_performed=False)
            identity_raw=identity_path.read_bytes()
            identity_sha=hashlib.sha256(identity_raw).hexdigest()
            identity_report=json.loads(identity_raw.decode("utf-8"))
            verified={x["canonical_listing_id"]:x for x in identity_report["records"]
                      if str(x.get("status","")).upper()=="VERIFIED"}
            staged_rows=[json.loads(line) for line in staged_manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
            if not staged_rows: return _blocked("staged_manifest_empty",mega_upload_performed=False)
            for row in staged_rows:
                if row.get("catalog_sha256")!=catalog_sha or row.get("identity_report_sha256")!=identity_sha:
                    return _blocked("staged_object_identity_fingerprint_mismatch",mega_upload_performed=False)
                identity=verified.get(str(row.get("listing_id")))
                if identity is None:
                    return _blocked("staged_object_identity_not_verified",listing_id=row.get("listing_id"),mega_upload_performed=False)
                for field in ("market_fabric_instrument_id","market_fabric_listing_id","ticker","provider_name","provider_symbol","tradingview_symbol"):
                    if str(row.get(field) or "")!=str(identity.get(field) or ""):
                        return _blocked("staged_object_identity_mapping_mismatch",listing_id=row.get("listing_id"),field=field,mega_upload_performed=False)
            from H1_mega_archive import publish_and_verify_staged_run
            from H1_remote_readback import verify_remote_manifest
            publication=publish_and_verify_staged_run(run_dir)
            readback=verify_remote_manifest(publication["manifest_path"])
            if readback.get("object_count")!=publication.get("object_count"):
                return _blocked("remote_readback_object_count_mismatch",mega_upload_may_be_partial=True)
            from H1_market_fabric_register import register_verified_H1_objects
            registration=register_verified_H1_objects(database_value,publication["manifest_path"],
                readback_evidence=readback,confirm_write=True)
        elif not noop:
            return _blocked("staged_H1_run_directory_not_configured",mega_upload_performed=False)
        calendar_value=os.environ.get("H1_MARKET_CALENDAR_FILE")
        if not calendar_value or os.environ.get("H1_ALLOW_CALENDAR_VALIDATION")!="YES":
            return _blocked("explicit_market_calendar_file_and_validation_permission_required",
                publication=publication,market_fabric_registration=registration,
                calendar_validation_performed=False)
        from H1_remote_manifest_materializer import materialize_verified_H1_partitions
        materialized=materialize_verified_H1_partitions(
            REPO_ROOT/"data"/"canonical_listing_universe_212.csv",
            identity_value,database_value,readback_root,confirm_readback=True)
        from H1_calendar_validation import validate_historical_calendar_coverage
        calendar=validate_historical_calendar_coverage(
            materialized["manifest_path"],calendar_value,confirm_validation=True,
            window_start_utc=datetime(2026,1,2,tzinfo=timezone.utc))
        os.environ["H1_SCANNER_INPUT_MANIFEST"]=calendar["manifest_path"]
        return StageResult("PASS",evidence={
            "publication":publication,"independent_new_object_readback":readback,
            "market_fabric_registration":registration,"scanner_materialization":materialized,
            "calendar_validation":calendar,"remote_write_performed":bool(publication),
            "remote_bytes_recomputed":True,"market_fabric_written":bool(registration and registration["database_modified"]),
            "all_verified_H1_partitions_materialized":True,"historical_calendar_completeness_verified":True})
    except Exception as exc:
        return _blocked("H1_archive_readback_registration_or_materialization_failed",
            exception_type=type(exc).__name__,detail=str(exc),
            mega_upload_may_be_partial=bool(publication))


def scanner_first_cycle() -> StageResult:
    """Run nine point-in-time H1 shadow engines on every verified listing object."""
    manifest_value=os.environ.get("H1_SCANNER_INPUT_MANIFEST")
    ledger_value=os.environ.get("H1_SCANNER_LEDGER")
    identity_value=os.environ.get("H1_IDENTITY_REPORT")
    database_value=os.environ.get("H1_DATABASE")
    if not manifest_value or not ledger_value or not identity_value or not database_value:
        return _blocked("scanner_manifest_ledger_identity_report_and_database_required",cycle_executed=False)
    if os.environ.get("H1_ALLOW_SCANNER_LEDGER_WRITE")!="YES":
        return _blocked("explicit_scanner_ledger_write_permission_missing",cycle_executed=False)
    manifest_path=Path(manifest_value).expanduser().resolve()
    identity_path=Path(identity_value).expanduser().resolve()
    if not manifest_path.is_file() or not identity_path.is_file():
        return _blocked("scanner_input_manifest_or_identity_report_missing",cycle_executed=False)
    try:
        manifest=_json_file(manifest_path); identity_report=_json_file(identity_path)
        catalog_path=REPO_ROOT/"data"/"canonical_listing_universe_212.csv"
        catalog_sha=hashlib.sha256(catalog_path.read_bytes()).hexdigest()
        identity_sha=hashlib.sha256(identity_path.read_bytes()).hexdigest()
        if manifest.get("catalog_sha256")!=catalog_sha or manifest.get("identity_report_sha256")!=identity_sha:
            return _blocked("scanner_manifest_identity_fingerprint_mismatch",cycle_executed=False)
        if manifest.get("calendar_completeness_verified") is not True:
            return _blocked("exchange_calendar_completeness_not_verified",
                calendar_status=manifest.get("calendar_completeness_status","MISSING"),
                cycle_executed=False)
        expected={str(x["canonical_listing_id"]) for x in identity_report["records"]
                  if str(x.get("status","")).upper()=="VERIFIED"}
        objects=manifest.get("objects",[])
        supplied={str(x.get("listing_id")) for x in objects if x.get("verification_status")=="VERIFIED"}
        missing=sorted(expected-supplied)
        if missing or supplied!=expected:
            return _blocked("verified_identity_H1_objects_incomplete_or_extra",
                expected_verified_identities=len(expected),verified_objects=len(supplied),
                missing_canonical_listing_ids=missing[:50],
                extra_canonical_listing_ids=sorted(supplied-expected)[:50],cycle_executed=False)
        if any(x.get("verification_status")!="VERIFIED" for x in objects):
            return _blocked("scanner_manifest_contains_unverified_objects",cycle_executed=False)
        manifest_ids=[str(x.get("market_fabric_manifest_sha256") or "") for x in objects]
        partition_keys=[(str(x.get("market_fabric_listing_id") or ""),
                         str(x.get("interval_start_utc") or ""),str(x.get("interval_end_utc") or ""))
                        for x in objects]
        if len(set(manifest_ids))!=len(objects) or len(set(partition_keys))!=len(objects):
            return _blocked("duplicate_or_ambiguous_scanner_manifest_partitions",cycle_executed=False)
        # GAP is explicitly NOT_RUN when certified exchange-session IDs are absent.
        # The other eight engines still receive the same closed-bar replay.
        result=replay_verified_manifest(manifest_path,None)
        persistence=persist_scanner_detections(database_value,result,confirm_write=True)
        all_events=[event for report in result["reports"] for event in report["events"]]
        ledger=append_first_detections(all_events,ledger_value)
        result["market_fabric_persistence"]=persistence
        result["ledger"]=ledger
        return StageResult("PASS",evidence={"scanner_replay":result,
            "scanner_families":list(result["scanner_totals"]),
            "all_verified_identities_replayed":True,"lookahead_used":False,
            "future_outcomes_loaded":False,"first_detections_frozen_append_only":True,
            "market_fabric_persisted":persistence["database_modified"]})
    except Exception as exc:
        return _blocked("H1_scanner_first_cycle_failed",exception_type=type(exc).__name__,
            detail=str(exc),cycle_executed=False)

def build_stage_handlers() -> dict[str, Any]:
    """Return six concrete repository adapters in the pipeline's canonical order."""
    handlers = {
        "CATALOG_RECONCILIATION": catalog_reconciliation,
        "IDENTITY_AND_H1_GATE": identity_and_H1_gate,
        "MEGA_PREFLIGHT": mega_preflight,
        "H1_PROGRESSIVE_ACQUISITION": progressive_H1_acquisition,
        "ARCHIVE_AND_MANIFEST_VERIFICATION": archive_manifest_verification,
        "SCANNER_FIRST_CYCLE": scanner_first_cycle,
    }
    if tuple(handlers) != STAGES:
        raise RuntimeError("concrete_stage_adapter_order_mismatch")
    return handlers
