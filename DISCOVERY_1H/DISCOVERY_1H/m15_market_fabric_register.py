"""Append-only Market Fabric registration after verified MEGA byte read-back."""
from __future__ import annotations
import hashlib,json,os,sqlite3
from datetime import datetime,timezone
from pathlib import Path

REMOTE_ROOT="mega:DATA/SIMULAZIONARIO_EVIDENZE_CERTIFICATE"
class MarketFabricRegisterError(RuntimeError): pass

def _canonical(value): return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)
def _sha(value): return hashlib.sha256(_canonical(value).encode()).hexdigest()

def register_verified_H1_objects(database_path,verified_manifest_path,*,readback_evidence,confirm_write=False,now=None):
    if confirm_write is not True: raise MarketFabricRegisterError("explicit_market_fabric_write_confirmation_required")
    if os.environ.get("H1_ALLOW_MARKET_FABRIC_WRITE")!="YES":
        raise MarketFabricRegisterError("H1_ALLOW_MARKET_FABRIC_WRITE_must_be_YES")
    path=Path(verified_manifest_path).expanduser().resolve()
    if not path.is_file(): raise MarketFabricRegisterError("verified_archive_manifest_missing")
    payload=json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema_version")!="1.0" or payload.get("readback_verified") is not True:
        raise MarketFabricRegisterError("remote_readback_verified_manifest_required")
    objects=payload.get("objects")
    if not isinstance(objects,list) or not objects: raise MarketFabricRegisterError("verified_archive_objects_required")
    if not isinstance(readback_evidence,dict) or readback_evidence.get("status")!="PASS":
        raise MarketFabricRegisterError("independent_remote_readback_evidence_required")
    readback_items=readback_evidence.get("objects",[])
    readback_by_path={x.get("object_path"):x for x in readback_items if isinstance(x,dict)}
    if readback_evidence.get("object_count")!=len(objects) or len(readback_by_path)!=len(objects):
        raise MarketFabricRegisterError("remote_readback_object_count_mismatch")
    dbpath=Path(database_path).expanduser()
    if dbpath.is_symlink() or not dbpath.is_file(): raise MarketFabricRegisterError("valid_market_fabric_database_required")
    from market_fabric_v2.storage_schema import verify_database
    if not verify_database(dbpath).get("valid"): raise MarketFabricRegisterError("market_fabric_schema_invalid")
    stamp=now or datetime.now(timezone.utc)
    if stamp.tzinfo is None: raise MarketFabricRegisterError("registration_time_must_be_timezone_aware")
    recorded=stamp.astimezone(timezone.utc).isoformat()
    prepared=[]
    seen=set()
    for item in objects:
        if item.get("verification_status")!="VERIFIED": raise MarketFabricRegisterError("unverified_object_in_archive_manifest")
        if item.get("remote_readback_sha256")!=item.get("content_sha256"): raise MarketFabricRegisterError("remote_object_sha256_not_verified")
        remote=item.get("remote_object_path")
        verified_bytes=readback_by_path.get(remote)
        if not verified_bytes or verified_bytes.get("status")!="BYTE_VERIFIED" or verified_bytes.get("content_sha256")!=item.get("content_sha256") or int(verified_bytes.get("byte_size",-1))!=int(item.get("byte_size",-2)):
            raise MarketFabricRegisterError("remote_readback_evidence_object_mismatch")
        if not isinstance(remote,str) or not remote.startswith(REMOTE_ROOT+"/") or ".." in Path(remote.split(":",1)[-1]).parts:
            raise MarketFabricRegisterError("remote_object_path_outside_certified_root")
        listing_id=str(item.get("market_fabric_listing_id") or "")
        if not listing_id or listing_id in seen: raise MarketFabricRegisterError("missing_or_duplicate_market_fabric_listing_id")
        seen.add(listing_id)
        core={
            "manifest_type":"H1_OHLCV","schema_version":"1.0",
            "source_name":str(item.get("provider") or item.get("source_name") or ""),
            "source_url":None,"listing_id":listing_id,"timeframe":"1h",
            "interval_start_utc":str(item.get("interval_start_utc") or ""),
            "interval_end_utc":str(item.get("interval_end_utc") or ""),
            "record_count":int(item.get("row_count",0)),"byte_size":int(item.get("byte_size",0)),
            "object_path":remote,"content_sha256":str(item.get("content_sha256") or ""),
            "run_id":str(payload.get("run_id") or ""),
        }
        if not core["source_name"] or not core["interval_start_utc"] or not core["interval_end_utc"] or core["record_count"]<=0 or core["byte_size"]<=0:
            raise MarketFabricRegisterError("manifest_core_fields_invalid")
        digest=_sha(core)
        if digest!=item.get("market_fabric_manifest_sha256"):
            raise MarketFabricRegisterError("market_fabric_manifest_sha256_mismatch")
        prepared.append((item,core,digest))
    con=sqlite3.connect(str(dbpath));con.row_factory=sqlite3.Row
    inserted_m=inserted_p=existing_m=existing_p=0
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        for item,core,digest in prepared:
            listing=con.execute(
                "SELECT l.ticker,l.provider_name,l.provider_symbol,l.tradingview_symbol,l.quality_status,"
                "i.quality_status AS instrument_quality_status FROM listings l "
                "JOIN instruments i ON i.instrument_id=l.instrument_id WHERE l.listing_id=?",
                (core["listing_id"],)).fetchone()
            if listing is None: raise MarketFabricRegisterError("market_fabric_listing_missing:"+core["listing_id"])
            if str(listing["quality_status"]).upper()!="VERIFIED" or str(listing["instrument_quality_status"]).upper()!="VERIFIED":
                raise MarketFabricRegisterError("market_fabric_identity_not_verified:"+core["listing_id"])
            if str(listing["ticker"])!=str(item.get("ticker")) or str(listing["provider_name"])!=str(item.get("provider_name")) or str(listing["provider_symbol"])!=str(item.get("provider_symbol")) or str(listing["tradingview_symbol"])!=str(item.get("tradingview_symbol")):
                raise MarketFabricRegisterError("provider_symbol_conflict:"+core["listing_id"])
            data_row={**core,"manifest_sha256":digest,"created_at":str(item.get("staged_at_utc") or recorded),
                      "verified_remote_at":recorded,"verification_status":"VERIFIED"}
            existing=con.execute("SELECT * FROM data_manifests WHERE manifest_sha256=?",(digest,)).fetchone()
            if existing is None:
                cols=list(data_row)
                con.execute("INSERT INTO data_manifests("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
                            tuple(data_row[k] for k in cols));inserted_m+=1
            else:
                mismatches=[k for k,v in data_row.items() if k not in {"created_at","verified_remote_at"} and existing[k]!=v]
                if mismatches: raise MarketFabricRegisterError("existing_manifest_conflict:"+digest)
                existing_m+=1
            partition_id=hashlib.sha256((core["listing_id"]+"|1h|"+core["interval_start_utc"]+"|"+core["interval_end_utc"]+"|"+digest).encode()).hexdigest()
            partition={
                "partition_id":partition_id,"listing_id":core["listing_id"],"timeframe":"1h",
                "interval_start_utc":core["interval_start_utc"],"interval_end_utc":core["interval_end_utc"],
                "manifest_sha256":digest,"row_count":core["record_count"],"quality_status":"VERIFIED","recorded_at":recorded,
            }
            conflict=con.execute(
                "SELECT partition_id,manifest_sha256,row_count,quality_status,interval_start_utc,interval_end_utc "
                "FROM market_data_partitions WHERE listing_id=? AND timeframe='1h' "
                "AND datetime(interval_start_utc)<datetime(?) AND datetime(interval_end_utc)>datetime(?)",
                (core["listing_id"],core["interval_end_utc"],core["interval_start_utc"])).fetchall()
            if conflict and not any(x["partition_id"]==partition_id and x["manifest_sha256"]==digest for x in conflict):
                raise MarketFabricRegisterError("existing_partition_interval_overlap_conflict:"+core["listing_id"])
            existing_p_row=con.execute("SELECT * FROM market_data_partitions WHERE partition_id=?",(partition_id,)).fetchone()
            if existing_p_row is None:
                cols=list(partition)
                con.execute("INSERT INTO market_data_partitions("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
                            tuple(partition[k] for k in cols));inserted_p+=1
            else:
                mismatches=[k for k,v in partition.items() if k!="recorded_at" and existing_p_row[k]!=v]
                if mismatches: raise MarketFabricRegisterError("existing_partition_conflict:"+partition_id)
                existing_p+=1
        con.commit()
    except Exception:
        con.rollback();raise
    finally: con.close()
    if not verify_database(dbpath).get("valid"): raise MarketFabricRegisterError("market_fabric_schema_invalid_after_registration")
    return {"status":"REGISTERED","inserted_manifests":inserted_m,"inserted_partitions":inserted_p,
            "existing_manifests":existing_m,"existing_partitions":existing_p,
            "database_modified":bool(inserted_m or inserted_p),"remote_bytes_reverified_before_registration":True}
