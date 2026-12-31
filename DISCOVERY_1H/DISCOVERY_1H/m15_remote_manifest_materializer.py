"""Read-only MEGA materialization of verified H1 partitions for scanner replay."""
from __future__ import annotations
import csv,hashlib,json,os,sqlite3,subprocess
from datetime import datetime,timedelta,timezone
from pathlib import Path

REMOTE_ROOT="mega:DATA/SIMULAZIONARIO_EVIDENZE_CERTIFICATE"
class MaterializationError(RuntimeError): pass

def _sha_file(path):
    h=hashlib.sha256();size=0
    with open(path,"rb") as f:
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk);size+=len(chunk)
    return h.hexdigest(),size

def materialize_verified_H1_partitions(catalog_path,identity_report_path,database_path,output_root,
    *,confirm_readback=False,now=None,runner=None):
    if confirm_readback is not True: raise MaterializationError("explicit_mega_readback_confirmation_required")
    if os.environ.get("H1_ALLOW_MEGA_READBACK")!="YES": raise MaterializationError("H1_ALLOW_MEGA_READBACK_must_be_YES")
    cat_raw=Path(catalog_path).read_bytes();cat_sha=hashlib.sha256(cat_raw).hexdigest()
    catalog=list(csv.DictReader(cat_raw.decode("utf-8-sig").splitlines()))
    if len(catalog)!=212: raise MaterializationError("canonical_catalog_must_have_212_rows")
    report_path=Path(identity_report_path).expanduser()
    if report_path.is_symlink() or not report_path.is_file(): raise MaterializationError("identity_report_missing_or_symlink")
    report_raw=report_path.read_bytes();report=json.loads(report_raw.decode("utf-8"))
    report_sha=hashlib.sha256(report_raw).hexdigest()
    if report.get("schema_version")!="1.0" or report.get("catalog_sha256")!=cat_sha or len(report.get("records",[]))!=212:
        raise MaterializationError("identity_report_catalog_or_schema_mismatch")
    report_records=report.get("records",[])
    catalog_ids=[str(x.get("listing_id","")).strip() for x in catalog]
    report_ids=[str(x.get("canonical_listing_id","")).strip() for x in report_records if isinstance(x,dict)]
    if len(report_ids)!=212 or len(set(report_ids))!=212 or set(report_ids)!=set(catalog_ids):
        raise MaterializationError("identity_report_listing_set_mismatch")
    allowed={"VERIFIED","UNRESOLVED","UNVERIFIED","PENDING"}
    if any(str(x.get("status","")).upper() not in allowed for x in report_records):
        raise MaterializationError("identity_report_contains_unsupported_status")
    verified={str(x["canonical_listing_id"]):x for x in report_records if str(x.get("status","")).upper()=="VERIFIED"}
    if not verified: raise MaterializationError("no_verified_identities_for_scanner_replay")
    mfids=[str(x.get("market_fabric_listing_id") or "") for x in verified.values()]
    if any(not x for x in mfids) or len(set(mfids))!=len(mfids):
        raise MaterializationError("verified_market_fabric_listing_ids_missing_or_duplicate")
    db=Path(database_path).expanduser()
    if db.is_symlink() or not db.is_file(): raise MaterializationError("valid_market_fabric_database_required")
    from market_fabric_v2.storage_schema import verify_database
    if not verify_database(db).get("valid"): raise MaterializationError("market_fabric_schema_invalid")
    stamp=now or datetime.now(timezone.utc)
    if stamp.tzinfo is None: raise MaterializationError("as_of_must_be_timezone_aware")
    stamp=stamp.astimezone(timezone.utc);since=stamp-timedelta(days=30)
    con=sqlite3.connect("file:"+str(db.resolve())+"?mode=ro",uri=True);con.row_factory=sqlite3.Row
    try:
        by_mf={}
        for canonical_id,identity in verified.items():
            mfid=str(identity.get("market_fabric_listing_id") or "")
            if not mfid: raise MaterializationError("verified_identity_missing_market_fabric_listing_id:"+canonical_id)
            listing=con.execute(
              "SELECT l.*,i.quality_status AS instrument_quality_status FROM listings l "
              "JOIN instruments i ON i.instrument_id=l.instrument_id WHERE l.listing_id=?",(mfid,)).fetchone()
            if listing is None or str(listing["quality_status"]).upper()!="VERIFIED" or str(listing["instrument_quality_status"]).upper()!="VERIFIED":
                raise MaterializationError("market_fabric_identity_not_verified:"+canonical_id)
            for field in ("ticker","provider_name","provider_symbol","tradingview_symbol"):
                if str(listing[field] or "").strip()!=str(identity.get(field) or "").strip():
                    raise MaterializationError("market_fabric_identity_conflict:"+canonical_id+":"+field)
            rows=con.execute(
              "SELECT p.interval_start_utc,p.interval_end_utc,p.row_count,p.quality_status AS partition_quality,"
              "m.manifest_sha256,m.manifest_type,m.schema_version,m.source_name,m.source_url,m.listing_id,"
              "m.timeframe,m.interval_start_utc AS manifest_start,m.interval_end_utc AS manifest_end,"
              "m.record_count,m.byte_size,m.object_path,m.content_sha256,m.verification_status,m.run_id "
              "FROM market_data_partitions p JOIN data_manifests m ON m.manifest_sha256=p.manifest_sha256 "
              "WHERE p.listing_id=? AND upper(p.timeframe) IN ('1h','H1','1 hour') "
              "AND datetime(p.interval_end_utc)>=datetime(?) AND datetime(p.interval_start_utc)<=datetime(?) "
              "ORDER BY p.interval_start_utc",
              (mfid,since.isoformat(),stamp.isoformat())).fetchall()
            if not rows: raise MaterializationError("no_registered_H1_partitions_for_verified_identity:"+canonical_id)
            previous_end=None
            for row in rows:
                if str(row["partition_quality"]).upper()!="VERIFIED" or str(row["verification_status"]).upper()!="VERIFIED":
                    raise MaterializationError("unverified_partition_or_manifest:"+canonical_id)
                if row["listing_id"]!=mfid or str(row["timeframe"]).lower() not in {"1h","H1","1 hour"}:
                    raise MaterializationError("manifest_listing_or_timeframe_mismatch:"+canonical_id)
                if row["interval_start_utc"]!=row["manifest_start"] or row["interval_end_utc"]!=row["manifest_end"] or int(row["row_count"])!=int(row["record_count"]):
                    raise MaterializationError("partition_manifest_metadata_mismatch:"+canonical_id)
                remote=str(row["object_path"] or "")
                if not remote.startswith(REMOTE_ROOT+"/") or ".." in Path(remote.split(":",1)[-1]).parts:
                    raise MaterializationError("object_path_outside_certified_mega_root:"+canonical_id)
                if not remote.lower().endswith((".csv.gz",".csv")):
                    raise MaterializationError("unsupported_scanner_object_format:"+remote)
                sha=str(row["content_sha256"] or "").lower()
                mfsha=str(row["manifest_sha256"] or "").lower()
                if len(sha)!=64 or any(ch not in "0123456789abcdef" for ch in sha) or len(mfsha)!=64 or any(ch not in "0123456789abcdef" for ch in mfsha):
                    raise MaterializationError("manifest_sha256_or_content_sha256_invalid:"+canonical_id)
                start=datetime.fromisoformat(str(row["interval_start_utc"]).replace("Z","+00:00"))
                end=datetime.fromisoformat(str(row["interval_end_utc"]).replace("Z","+00:00"))
                if previous_end is not None and start<previous_end:
                    raise MaterializationError("overlapping_H1_partitions:"+canonical_id)
                previous_end=end
                by_mf.setdefault(mfid,[]).append((canonical_id,identity,row))
    finally: con.close()
    original_root=Path(output_root).expanduser()
    if original_root.is_symlink(): raise MaterializationError("materialization_root_must_not_be_symlink")
    root=original_root.resolve();root.mkdir(parents=True,exist_ok=True)
    run_name="H1-readback-"+stamp.strftime("%Y%m%dT%H%M%SZ")+"-"+report_sha[:8]
    run_dir=root/run_name
    if run_dir.exists() or run_dir.is_symlink(): raise MaterializationError("materialization_run_directory_exists")
    run_dir.mkdir(parents=True)
    objects=[];coverage_spans={}
    execute=runner or (lambda args: subprocess.run(args,check=True,capture_output=True,text=True))
    for mfid,entries in by_mf.items():
        for canonical_id,identity,row in entries:
            mfsha=str(row["manifest_sha256"])
            extension=".csv.gz" if str(row["object_path"]).lower().endswith(".csv.gz") else ".csv"
            relative=Path("objects")/"H1"/mfid/(mfsha+extension)
            target=run_dir/relative;target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists():
                raise MaterializationError("content_addressed_local_object_already_exists:"+str(relative))
            execute(["rclone","copyto",str(row["object_path"]),str(target)])
            actual_sha,actual_size=_sha_file(target)
            if actual_sha!=str(row["content_sha256"]) or actual_size!=int(row["byte_size"]):
                raise MaterializationError("MEGA_READBACK_SHA256_OR_SIZE_MISMATCH:"+str(row["object_path"]))
            span=coverage_spans.setdefault(canonical_id,{"first_interval_start_utc":row["interval_start_utc"],
                "last_interval_end_utc":row["interval_end_utc"],"partition_count":0})
            span["first_interval_start_utc"]=min(span["first_interval_start_utc"],row["interval_start_utc"])
            span["last_interval_end_utc"]=max(span["last_interval_end_utc"],row["interval_end_utc"])
            span["partition_count"]+=1
            objects.append({
              "listing_id":canonical_id,"market_fabric_listing_id":mfid,
              "ticker":identity["ticker"],"provider_name":identity["provider_name"],
              "calendar_key":identity["calendar_key"],
              "provider_symbol":identity["provider_symbol"],"tradingview_symbol":identity["tradingview_symbol"],
              "provider":row["source_name"],"manifest_sha256":mfsha,"market_fabric_manifest_sha256":mfsha,
              "object_name":relative.as_posix(),"remote_object_path":row["object_path"],
              "content_sha256":actual_sha,"remote_readback_sha256":actual_sha,
              "byte_size":actual_size,"row_count":int(row["row_count"]),
              "interval_start_utc":row["interval_start_utc"],"interval_end_utc":row["interval_end_utc"],
              "verification_status":"VERIFIED",
            })
    if {x["listing_id"] for x in objects}!=set(verified):
        raise MaterializationError("materialized_H1_partition_set_incomplete")
    payload={"schema_version":"1.0","run_id":run_name,"remote_root":REMOTE_ROOT,
      "catalog_sha256":cat_sha,"identity_report_sha256":report_sha,
      "object_count":len(objects),"objects":objects,"readback_verified":True,
      "window_start_utc":since.isoformat(),"window_end_utc":stamp.isoformat(),
      "coverage_spans":coverage_spans,"calendar_completeness_verified":False,
      "calendar_completeness_status":"UNVERIFIED_EXCHANGE_CALENDAR_REQUIRED",
      "readback_semantics":"each remote object copied locally and SHA-256 plus byte size recomputed",
      "raw_objects_written_to_mega":False}
    manifest=run_dir/"remote_verified_manifest.json"
    data=(json.dumps(payload,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode()
    fd=os.open(manifest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as stream: stream.write(data);stream.flush();os.fsync(stream.fileno())
    return {"status":"PASS","manifest_path":str(manifest),"run_directory":str(run_dir),
      "object_count":len(objects),"listing_count":len(verified),"readback_verified":True,
      "mega_written":False,"market_fabric_written":False}
