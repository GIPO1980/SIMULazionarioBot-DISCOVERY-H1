"""Strict H1 completeness validation against an explicit exchange calendar."""
from __future__ import annotations
import csv,hashlib,json,os
from datetime import datetime,timedelta,timezone,date
from pathlib import Path
import pandas as pd

class CalendarValidationError(RuntimeError): pass

def _parse_utc(value,field):
    try:
        dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
        if dt.tzinfo is None: raise ValueError("timezone missing")
        return dt.astimezone(timezone.utc)
    except Exception as exc: raise CalendarValidationError(field+"_invalid_or_timezone_naive") from exc

def validate_historical_calendar_coverage(materialized_manifest_path,calendar_path,*,confirm_validation=False,now=None,window_start_utc=None,output_path=None):
    if confirm_validation is not True: raise CalendarValidationError("explicit_calendar_validation_confirmation_required")
    if os.environ.get("H1_ALLOW_CALENDAR_VALIDATION")!="YES": raise CalendarValidationError("H1_ALLOW_CALENDAR_VALIDATION_must_be_YES")
    manifest_path=Path(materialized_manifest_path).expanduser()
    calendar_file=Path(calendar_path).expanduser()
    if manifest_path.is_symlink() or calendar_file.is_symlink() or not manifest_path.is_file() or not calendar_file.is_file():
        raise CalendarValidationError("manifest_or_calendar_file_missing_or_symlink")
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("readback_verified") is not True: raise CalendarValidationError("remote_byte_readback_required")
    raw=calendar_file.read_bytes();calendar_sha=hashlib.sha256(raw).hexdigest()
    rows=list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    required={"calendar_key","calendar_date","session_id","open_utc","close_utc","status",
              "source","source_url","source_sha256","checked_at_utc"}
    if not rows or not required.issubset(set(rows[0])):
        raise CalendarValidationError("calendar_file_required_columns_missing")
    stamp=now or datetime.now(timezone.utc)
    if stamp.tzinfo is None: raise CalendarValidationError("as_of_must_be_timezone_aware")
    stamp=stamp.astimezone(timezone.utc)
    since=window_start_utc or datetime(2026,1,2,tzinfo=timezone.utc)
    if since.tzinfo is None: raise CalendarValidationError("window_start_must_be_timezone_aware")
    since=since.astimezone(timezone.utc)
    if since>=stamp: raise CalendarValidationError("window_start_must_precede_as_of")
    by_key={}
    for row in rows:
        key=str(row["calendar_key"]).strip();day=str(row["calendar_date"]).strip()
        status=str(row["status"]).strip().upper()
        if not key or status not in {"OPEN","CLOSED"}: raise CalendarValidationError("calendar_key_or_status_invalid")
        try: date.fromisoformat(day)
        except Exception as exc: raise CalendarValidationError("calendar_date_invalid") from exc
        source=str(row["source"]).strip();url=str(row["source_url"]).strip()
        sha=str(row["source_sha256"]).strip().lower();checked=str(row["checked_at_utc"]).strip()
        if not source or not url.startswith(("https://","http://")) or len(sha)!=64 or any(c not in "0123456789abcdef" for c in sha):
            raise CalendarValidationError("calendar_source_evidence_invalid:"+key+":"+day)
        _parse_utc(checked,"calendar_checked_at_utc")
        entry=by_key.setdefault(key,{"dates":set(),"sessions":[],"closed":set()})
        if day in entry["dates"] and status=="CLOSED": raise CalendarValidationError("duplicate_calendar_date:"+key+":"+day)
        entry["dates"].add(day)
        if status=="CLOSED":
            if str(row["open_utc"]).strip() or str(row["close_utc"]).strip():
                raise CalendarValidationError("closed_session_must_not_have_open_or_close")
            entry["closed"].add(day)
        else:
            if day in entry["closed"]: raise CalendarValidationError("date_marked_both_open_and_closed:"+key+":"+day)
            sid=str(row["session_id"]).strip()
            if not sid: raise CalendarValidationError("open_session_id_missing")
            start=_parse_utc(row["open_utc"],"open_utc");end=_parse_utc(row["close_utc"],"close_utc")
            if end<=start or (end-start).total_seconds()%900!=0:
                raise CalendarValidationError("session_duration_must_be_positive_multiple_of_1h")
            entry["sessions"].append((day,sid,start,end))
    for key,entry in by_key.items():
        sessions=sorted(entry["sessions"],key=lambda x:x[2])
        seen_ids=set();previous_end=None
        for day,sid,start,end in sessions:
            if sid in seen_ids: raise CalendarValidationError("duplicate_session_id:"+key+":"+sid)
            seen_ids.add(sid)
            if int(start.timestamp())%900 or int(end.timestamp())%900:
                raise CalendarValidationError("session_open_close_not_aligned_to_1h:"+key+":"+sid)
            if previous_end is not None and start<previous_end:
                raise CalendarValidationError("overlapping_calendar_sessions:"+key+":"+sid)
            previous_end=end
    expected_dates={(since.date()+timedelta(days=i)).isoformat() for i in range((stamp.date()-since.date()).days+1)}
    objects=manifest.get("objects")
    if not isinstance(objects,list) or not objects: raise CalendarValidationError("materialized_objects_missing")
    verified_ids={str(x["listing_id"]) for x in objects if x.get("verification_status")=="VERIFIED"}
    expected_ids={str(x["canonical_listing_id"]) for x in manifest.get("identity_records",[]) if x.get("status")=="VERIFIED"}
    # If identity records are not embedded, the materializer's coverage_spans keys are the authoritative set.
    if not expected_ids: expected_ids=set(manifest.get("coverage_spans",{}))
    if verified_ids!=expected_ids: raise CalendarValidationError("materialized_listing_set_incomplete")
    by_listing={};listing_calendar_keys={}
    for item in objects:
        canonical=str(item["listing_id"]);calendar_key=str(item.get("calendar_key") or "")
        if canonical in listing_calendar_keys and listing_calendar_keys[canonical]!=calendar_key:
            raise CalendarValidationError("inconsistent_calendar_key_across_partitions:"+canonical)
        listing_calendar_keys[canonical]=calendar_key
        if not calendar_key: raise CalendarValidationError("verified_identity_calendar_key_missing:"+canonical)
        if calendar_key not in by_key: raise CalendarValidationError("calendar_key_missing_from_calendar_file:"+calendar_key)
        dates=by_key[calendar_key]["dates"]
        if not expected_dates.issubset(dates):
            missing_dates=sorted(expected_dates-dates)
            raise CalendarValidationError("calendar_date_coverage_incomplete:"+calendar_key+":"+",".join(missing_dates[:10]))
        relative=Path(str(item["object_name"]))
        if relative.is_absolute() or ".." in relative.parts:
            raise CalendarValidationError("materialized_object_path_escape:"+canonical)
        candidate=manifest_path.parent/relative
        if candidate.is_symlink(): raise CalendarValidationError("materialized_object_must_not_be_symlink:"+canonical)
        local=candidate.resolve()
        if manifest_path.parent.resolve() not in local.parents or not local.is_file():
            raise CalendarValidationError("materialized_object_missing_or_symlink:"+canonical)
        frame=pd.read_csv(local)
        if not {"timestamp_utc","is_closed"}.issubset(frame.columns):
            raise CalendarValidationError("closed_bar_state_or_timestamp_missing:"+canonical)
        ts=pd.to_datetime(frame["timestamp_utc"],utc=True,errors="coerce")
        if ts.isna().any() or ts.duplicated().any() or not ts.is_monotonic_increasing:
            raise CalendarValidationError("bar_timestamps_invalid_or_duplicate:"+canonical)
        closed=frame["is_closed"].astype(str).str.strip().str.lower().isin({"true","1","yes"})
        if not bool(closed.all()): raise CalendarValidationError("in_progress_or_unverified_bar_present:"+canonical)
        actual={x.to_pydatetime().astimezone(timezone.utc) for x in ts
                if since < x.to_pydatetime().astimezone(timezone.utc)+timedelta(minutes=15) <= stamp}
        by_listing.setdefault(canonical,[]).extend(actual)
    coverage={};missing_total=extra_total=0
    for canonical,key in listing_calendar_keys.items():
        calendar=by_key[key];expected=set()
        for day,sid,start,end in calendar["sessions"]:
            if day not in expected_dates: continue
            t=start
            if t<since:
                delta=(since-t).total_seconds()
                steps=int(delta//900)
                t=t+timedelta(minutes=15*steps)
            while t<end and t+timedelta(minutes=15)<=stamp:
                if t+timedelta(minutes=15)>since: expected.add(t)
                t+=timedelta(minutes=15)
        actual_rows=by_listing.get(canonical,[])
        if len(actual_rows)!=len(set(actual_rows)):
            raise CalendarValidationError("duplicate_bar_timestamp_across_partitions:"+canonical)
        actual=set(actual_rows)
        missing=sorted(expected-actual);extra=sorted(actual-expected)
        missing_total+=len(missing);extra_total+=len(extra)
        coverage[canonical]={"calendar_key":key,"expected_bars":len(expected),"actual_bars":len(actual),
            "missing_bars":len(missing),"unexpected_bars":len(extra),
            "first_expected_utc":min(expected).isoformat() if expected else None,
            "last_expected_utc":max(expected).isoformat() if expected else None,
            "missing_sample_utc":[x.isoformat() for x in missing[:10]],
            "unexpected_sample_utc":[x.isoformat() for x in extra[:10]]}
    if missing_total or extra_total:
        raise CalendarValidationError("H1_CALENDAR_COVERAGE_MISMATCH:"+json.dumps({
            "missing_bars":missing_total,"unexpected_bars":extra_total,"coverage":coverage},sort_keys=True))
    ready=dict(manifest)
    ready.update({"calendar_completeness_verified":True,"calendar_completeness_status":"VERIFIED",
      "calendar_sha256":calendar_sha,"calendar_window_start_utc":since.isoformat(),
      "calendar_window_end_utc":stamp.isoformat(),"calendar_expected_bars":sum(x["expected_bars"] for x in coverage.values()),
      "calendar_actual_bars":sum(x["actual_bars"] for x in coverage.values()),"calendar_coverage":coverage})
    target=Path(output_path).expanduser() if output_path else manifest_path.parent/"scanner_ready_manifest.json"
    if target.is_symlink() or target.exists(): raise CalendarValidationError("scanner_ready_manifest_exists_no_overwrite")
    data=(json.dumps(ready,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode()
    fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as stream: stream.write(data);stream.flush();os.fsync(stream.fileno())
    return {"status":"PASS","manifest_path":str(target),"calendar_sha256":calendar_sha,
      "window_start_utc":since.isoformat(),"window_end_utc":stamp.isoformat(),
      "expected_bars":sum(x["expected_bars"] for x in coverage.values()),
      "actual_bars":sum(x["actual_bars"] for x in coverage.values()),"listing_count":len(coverage),
      "calendar_completeness_verified":True}
