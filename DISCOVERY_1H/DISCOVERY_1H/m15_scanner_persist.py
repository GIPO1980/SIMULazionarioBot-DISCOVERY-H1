"""Append-only persistence of first H1 scanner detections into Market Fabric."""
from __future__ import annotations
import json,os,sqlite3,hashlib
from datetime import datetime,timezone
from pathlib import Path

class ScannerPersistenceError(RuntimeError): pass

def _canonical(x): return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False)

def persist_scanner_detections(database_path,replay_result,*,confirm_write=False,now=None):
    if confirm_write is not True: raise ScannerPersistenceError("explicit_scanner_ledger_write_confirmation_required")
    if os.environ.get("H1_ALLOW_SCANNER_LEDGER_WRITE")!="YES":
        raise ScannerPersistenceError("H1_ALLOW_SCANNER_LEDGER_WRITE_must_be_YES")
    if replay_result.get("status")!="REPLAYED" or replay_result.get("lookahead_used") is not False or replay_result.get("future_outcomes_loaded") is not False:
        raise ScannerPersistenceError("point_in_time_no_lookahead_replay_required")
    calendar_sha=str(replay_result.get("calendar_sha256") or "").lower()
    if replay_result.get("calendar_completeness_verified") is not True or len(calendar_sha)!=64 or any(c not in "0123456789abcdef" for c in calendar_sha):
        raise ScannerPersistenceError("certified_30day_exchange_calendar_required")
    reports=replay_result.get("reports")
    if not isinstance(reports,list) or not reports: raise ScannerPersistenceError("scanner_replay_reports_required")
    target=Path(database_path).expanduser()
    if target.is_symlink() or not target.is_file(): raise ScannerPersistenceError("valid_market_fabric_database_required")
    from market_fabric_v2.storage_schema import verify_database
    if not verify_database(target).get("valid"): raise ScannerPersistenceError("market_fabric_schema_invalid")
    stamp=now or datetime.now(timezone.utc)
    if stamp.tzinfo is None: raise ScannerPersistenceError("recorded_at_must_be_timezone_aware")
    recorded=stamp.astimezone(timezone.utc).isoformat()
    events=[]
    for report in reports:
        if report.get("lookahead_used") is not False or report.get("future_outcomes_loaded") is not False:
            raise ScannerPersistenceError("scanner_report_contains_future_conditioning")
        for event in report.get("events",[]):
            if event.get("lookahead_used") is not False: raise ScannerPersistenceError("event_lookahead_flag_invalid")
            if event.get("calendar_sha256")!=calendar_sha:
                raise ScannerPersistenceError("event_calendar_fingerprint_mismatch")
            if "outcome_status" in event or "future_return" in event or "matured_outcome" in event:
                raise ScannerPersistenceError("future_outcome_fields_forbidden_in_first_detection")
            events.append(event)
    if not events:
        return {"status":"NO_DETECTIONS","inserted_opportunities":0,"inserted_events":0,
                "database_modified":False,"future_outcomes_loaded":False}
    if len({x.get("event_id") for x in events})!=len(events): raise ScannerPersistenceError("duplicate_event_id_in_replay")
    con=sqlite3.connect(str(target));con.row_factory=sqlite3.Row
    inserted_o=inserted_e=existing_o=existing_e=0
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        for event in events:
            scanner=str(event["scanner_id"])
            listing=str(event["listing_id"])
            manifest=str(event["data_manifest_sha256"])
            event_id=str(event["event_id"])
            if not event_id or len(event_id)!=64 or any(ch not in "0123456789abcdef" for ch in event_id.lower()):
                raise ScannerPersistenceError("event_id_invalid")
            if len(manifest)!=64 or any(ch not in "0123456789abcdef" for ch in manifest.lower()):
                raise ScannerPersistenceError("data_manifest_sha256_invalid")
            if not str(event.get("scanner_version") or "").strip():
                raise ScannerPersistenceError("scanner_version_missing")
            config_sha=str(event.get("config_sha256") or "").lower()
            if len(config_sha)!=64 or any(ch not in "0123456789abcdef" for ch in config_sha):
                raise ScannerPersistenceError("scanner_config_sha256_invalid")
            if event.get("timeframe")!="1h": raise ScannerPersistenceError("only_H1_scanner_events_can_be_persisted")
            if event.get("bar_close_time_utc") is None: raise ScannerPersistenceError("event_close_time_missing")
            direction=str(event.get("direction","")).upper()
            direction={"BULLISH":"LONG","BUY":"LONG","BEARISH":"SHORT","SELL":"SHORT"}.get(direction,direction)
            if direction not in {"LONG","SHORT","NEUTRAL"}: raise ScannerPersistenceError("event_direction_invalid")
            input_manifests=event.get("input_manifest_sha256s")
            if not isinstance(input_manifests,list) or not input_manifests or manifest not in input_manifests:
                raise ScannerPersistenceError("scanner_input_manifest_provenance_missing")
            if len(set(input_manifests))!=len(input_manifests):
                raise ScannerPersistenceError("duplicate_input_manifest_provenance")
            for input_manifest in input_manifests:
                input_manifest=str(input_manifest).lower()
                if len(input_manifest)!=64 or any(ch not in "0123456789abcdef" for ch in input_manifest):
                    raise ScannerPersistenceError("input_manifest_sha256_invalid")
                manifest_row=con.execute("SELECT listing_id,timeframe,verification_status FROM data_manifests WHERE manifest_sha256=?",(input_manifest,)).fetchone()
                if manifest_row is None or manifest_row["listing_id"]!=listing or str(manifest_row["timeframe"]).lower() not in {"1h","H1","1 hour"} or str(manifest_row["verification_status"]).upper()!="VERIFIED":
                    raise ScannerPersistenceError("verified_input_manifest_missing_or_mismatched:"+listing)
                if input_manifest==manifest:
                    partition=con.execute(
                        "SELECT 1 FROM market_data_partitions WHERE listing_id=? AND manifest_sha256=? "
                        "AND upper(timeframe) IN ('1h','H1','1 hour') AND upper(quality_status)='VERIFIED' "
                        "AND datetime(interval_start_utc)<=datetime(?) AND datetime(interval_end_utc)>=datetime(?) LIMIT 1",
                        (listing,input_manifest,event["bar_close_time_utc"],event["bar_close_time_utc"])).fetchone()
                else:
                    partition=con.execute(
                        "SELECT 1 FROM market_data_partitions WHERE listing_id=? AND manifest_sha256=? "
                        "AND upper(timeframe) IN ('1h','H1','1 hour') AND upper(quality_status)='VERIFIED' LIMIT 1",
                        (listing,input_manifest)).fetchone()
                if partition is None: raise ScannerPersistenceError("verified_input_H1_partition_missing:"+listing)
            listing_row=con.execute("SELECT quality_status FROM listings WHERE listing_id=?",(listing,)).fetchone()
            if listing_row is None or str(listing_row["quality_status"]).upper()!="VERIFIED":
                raise ScannerPersistenceError("verified_listing_missing:"+listing)
            opportunity_id=hashlib.sha256((event_id+"|opportunity").encode()).hexdigest()
            opportunity={
                "opportunity_id":opportunity_id,"scanner_id":scanner,"listing_id":listing,
                "timeframe":"1h","window_close_time_utc":event["bar_close_time_utc"],
                "scanner_version":event["scanner_version"],"config_sha256":event["config_sha256"],
                "data_manifest_sha256":manifest,"detector_decision":"DETECTED",
                "event_id":event_id,"eligibility_reason":None,"recorded_at":recorded,
            }
            existing=con.execute("SELECT * FROM scanner_opportunities WHERE opportunity_id=?",(opportunity_id,)).fetchone()
            if existing is None:
                cols=list(opportunity)
                con.execute("INSERT INTO scanner_opportunities("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
                            tuple(opportunity[k] for k in cols));inserted_o+=1
            else:
                mismatch=[k for k,v in opportunity.items() if k!="recorded_at" and existing[k]!=v]
                if mismatch: raise ScannerPersistenceError("existing_opportunity_conflict:"+opportunity_id)
                existing_o+=1
            payload=dict(event);payload["direction"]=direction
            details=event.get("details") if isinstance(event.get("details"),dict) else {}
            row={
                "event_id":event_id,"scanner_id":scanner,"listing_id":listing,
                "opportunity_id":opportunity_id,"timeframe":"1h",
                "bar_close_time_utc":event["bar_close_time_utc"],"event_code":event["event_code"],
                "direction":direction,"scanner_version":event["scanner_version"],
                "config_sha256":event["config_sha256"],"data_manifest_sha256":manifest,
                "reference_close":details.get("close"),
                "payload_json":_canonical(payload),"recorded_at":recorded,
            }
            existing_event=con.execute("SELECT * FROM scanner_events WHERE event_id=?",(event_id,)).fetchone()
            if existing_event is None:
                cols=list(row)
                con.execute("INSERT INTO scanner_events("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
                            tuple(row[k] for k in cols));inserted_e+=1
            else:
                mismatch=[k for k,v in row.items() if k!="recorded_at" and existing_event[k]!=v]
                if mismatch: raise ScannerPersistenceError("existing_scanner_event_conflict:"+event_id)
                existing_e+=1
        con.commit()
    except Exception:
        con.rollback();raise
    finally: con.close()
    if not verify_database(target).get("valid"): raise ScannerPersistenceError("market_fabric_schema_invalid_after_scanner_write")
    return {"status":"PERSISTED","inserted_opportunities":inserted_o,"inserted_events":inserted_e,
            "existing_opportunities":existing_o,"existing_events":existing_e,
            "database_modified":bool(inserted_o or inserted_e),"future_outcomes_loaded":False}
