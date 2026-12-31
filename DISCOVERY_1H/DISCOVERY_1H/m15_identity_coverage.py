"""Read-only identity classification and registered H1 coverage for canonical 214."""
from __future__ import annotations
import csv, hashlib, json, sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

TOTAL=214
UNRESOLVED={"UNRESOLVED","UNVERIFIED","PENDING"}
EQUITIES={"EQUITY","ADR","FIXED_LEVERAGE_UNDERLYING"}
NON_EQUITIES={"INDEX","VOLATILITY_INDEX","COMMODITY_FUTURE"}
TFS=("1h","H1","1 hour")
DEFAULT_H1_START_UTC=datetime(2026,8,16,tzinfo=timezone.utc)

class IdentityCoverageError(ValueError): pass

def _s(row,key):
    value=row.get(key)
    return "" if value is None else str(value).strip()

def _evidence_ok(value):
    return isinstance(value,list) and bool(value) and all(
        isinstance(x,dict) and all(str(x.get(k,"")).strip()
        for k in ("source","reference","source_url","checked_at_utc"))
        and str(x.get("source_url","")).startswith(("https://","http://"))
        and len(str(x.get("source_sha256","")).strip())==64
        and all(ch in "0123456789abcdef" for ch in str(x.get("source_sha256","")).lower())
        for x in value)

def inspect_identity_and_coverage(catalog_path, report_path, database_path, *, as_of_utc=None, window_start_utc=None):
    raw=Path(catalog_path).read_bytes()
    catalog=list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    catalog_sha=hashlib.sha256(raw).hexdigest()
    if len(catalog)!=TOTAL: raise IdentityCoverageError("catalog_count_mismatch")
    by_id={_s(x,"listing_id"):x for x in catalog}
    if "" in by_id or len(by_id)!=TOTAL: raise IdentityCoverageError("catalog_ids_missing_or_duplicate")
    report_raw=Path(report_path).read_bytes()
    payload=json.loads(report_raw.decode("utf-8"))
    if not isinstance(payload,dict) or payload.get("schema_version")!="1.0":
        raise IdentityCoverageError("identity_report_schema_version_must_be_1_0")
    if payload.get("catalog_sha256")!=catalog_sha:
        raise IdentityCoverageError("identity_report_catalog_fingerprint_mismatch")
    records=payload.get("records")
    if not isinstance(records,list) or len(records)!=TOTAL:
        raise IdentityCoverageError("identity_report_must_contain_214_records")
    ids=[_s(x,"canonical_listing_id") for x in records if isinstance(x,dict)]
    if len(ids)!=TOTAL or len(set(ids))!=TOTAL or set(ids)!=set(by_id):
        raise IdentityCoverageError("identity_report_listing_set_mismatch")
    counts=Counter(); eligible=[]; errors=[]; mfids=[]
    for r in records:
        lid=_s(r,"canonical_listing_id"); status=_s(r,"status").upper(); counts[status or "MISSING"]+=1
        if status!= "VERIFIED":
            if status not in UNRESOLVED: errors.append({"listing_id":lid,"error":"unsupported_status:"+status})
            continue
        cls=_s(r,"identity_class").upper()
        required=["ticker","market_name","calendar_key","provider_name","provider_symbol","tradingview_symbol","market_fabric_instrument_id","market_fabric_listing_id","instrument_name"]
        if cls in EQUITIES: required += ["isin","mic","currency"]
        elif cls not in NON_EQUITIES: errors.append({"listing_id":lid,"error":"unsupported_identity_class:"+cls})
        if cls=="COMMODITY_FUTURE" and _s(r,"instrument_kind").upper() not in {"CONTINUOUS_FUTURE","CONTRACT"}:
            errors.append({"listing_id":lid,"error":"commodity_future_kind_not_explicit"})
        missing=[k for k in required if not _s(r,k)]
        if missing: errors.append({"listing_id":lid,"error":"missing_fields:"+",".join(missing)})
        if _s(r,"ticker")!=_s(by_id[lid],"ticker"):
            errors.append({"listing_id":lid,"error":"ticker_differs_from_catalog"})
        if not _evidence_ok(r.get("evidence")):
            errors.append({"listing_id":lid,"error":"identity_evidence_incomplete"})
        mfids.append(_s(r,"market_fabric_listing_id"))
        eligible.append(r)
    if len(mfids)!=len(set(mfids)): errors.append({"listing_id":"*","error":"duplicate_market_fabric_listing_id"})
    if errors: raise IdentityCoverageError("identity_report_invalid:"+json.dumps(errors[:20]))
    db=Path(database_path).resolve()
    if not db.is_file(): raise IdentityCoverageError("market_fabric_database_missing")
    con=sqlite3.connect("file:"+str(db)+"?mode=ro",uri=True); con.row_factory=sqlite3.Row
    try:
        tables={x[0] for x in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"instruments","listings","market_data_partitions","data_manifests"}.issubset(tables):
            raise IdentityCoverageError("market_fabric_required_tables_missing")
        cols={t:{x[1] for x in con.execute("PRAGMA table_info("+t+")")} for t in
              ("instruments","listings","market_data_partitions","data_manifests")}
        required={
          "instruments":{"instrument_id","asset_class","quality_status"},
          "listings":{"listing_id","instrument_id","ticker","provider_name","provider_symbol","tradingview_symbol","quality_status","market_name","mic","currency","isin","instrument_kind"},
          "market_data_partitions":{"listing_id","timeframe","interval_start_utc","interval_end_utc","manifest_sha256","row_count","quality_status"},
          "data_manifests":{"manifest_sha256","listing_id","timeframe","interval_start_utc","interval_end_utc","verification_status","content_sha256","object_path"}}
        if any(not required[t].issubset(cols[t]) for t in required):
            raise IdentityCoverageError("market_fabric_required_columns_missing")
        now=as_of_utc or datetime.now(timezone.utc)
        if now.tzinfo is None: raise IdentityCoverageError("as_of_must_be_timezone_aware")
        now=now.astimezone(timezone.utc)
        since=window_start_utc or DEFAULT_H1_START_UTC
        if since.tzinfo is None: raise IdentityCoverageError("window_start_must_be_timezone_aware")
        since=since.astimezone(timezone.utc)
        if since>=now: raise IdentityCoverageError("window_start_must_precede_as_of")
        lo,hi=since.isoformat(),now.isoformat()
        coverage=[]
        for r in eligible:
            lid=_s(r,"canonical_listing_id"); mid=_s(r,"market_fabric_listing_id")
            dbrow=con.execute(
                "SELECT l.*,i.asset_class,i.instrument_name,i.isin AS instrument_isin,i.quality_status AS instrument_quality_status "
                "FROM listings l JOIN instruments i ON i.instrument_id=l.instrument_id "
                "WHERE l.listing_id=?",(mid,)).fetchone()
            if dbrow is None:
                coverage.append({"canonical_listing_id":lid,"status":"MISSING_MARKET_FABRIC_LISTING"}); continue
            fields=("ticker","provider_name","provider_symbol","tradingview_symbol","market_name","mic","currency","isin")
            if _s(r,"instrument_kind"): fields += ("instrument_kind",)
            mismatches=[k for k in fields if _s(r,k)!=str(dbrow[k] or "").strip()]
            if str(dbrow["instrument_id"])!=_s(r,"market_fabric_instrument_id"):
                mismatches.append("market_fabric_instrument_id")
            if str(dbrow["instrument_name"])!=_s(r,"instrument_name"):
                mismatches.append("instrument_name")
            if str(dbrow["instrument_isin"] or "")!=_s(r,"isin"):
                mismatches.append("instrument_isin")
            if str(dbrow["asset_class"]).upper()!=_s(r,"identity_class").upper():
                mismatches.append("identity_class")
            if str(dbrow["quality_status"]).upper()!="VERIFIED" or str(dbrow["instrument_quality_status"]).upper()!="VERIFIED":
                mismatches.append("instrument_or_listing_quality_status")
            if mismatches:
                coverage.append({"canonical_listing_id":lid,"status":"MARKET_FABRIC_IDENTITY_CONFLICT","mismatches":mismatches}); continue
            parts=con.execute(
              "SELECT p.interval_start_utc,p.interval_end_utc,p.row_count,p.quality_status,"
              "m.verification_status,m.content_sha256,m.object_path,m.listing_id AS manifest_listing_id,"
              "m.timeframe AS manifest_timeframe,m.interval_start_utc AS manifest_start,"
              "m.interval_end_utc AS manifest_end "
              "FROM market_data_partitions p JOIN data_manifests m ON m.manifest_sha256=p.manifest_sha256 "
              "WHERE p.listing_id=? AND upper(p.timeframe) IN ('1h','H1','1 hour') AND datetime(p.interval_end_utc)>=datetime(?) AND datetime(p.interval_start_utc)<=datetime(?)",
              (mid,lo,hi)).fetchall()
            verified=[p for p in parts if str(p["quality_status"]).upper()=="VERIFIED"
                      and str(p["verification_status"]).upper()=="VERIFIED"
                      and str(p["manifest_listing_id"])==mid
                      and str(p["manifest_timeframe"]).lower() in {"1h","H1","1 hour"}
                      and str(p["manifest_start"])==str(p["interval_start_utc"])
                      and str(p["manifest_end"])==str(p["interval_end_utc"])
                      and len(str(p["content_sha256"] or ""))==64
                      and all(ch in "0123456789abcdefABCDEF" for ch in str(p["content_sha256"]))
                      and bool(str(p["object_path"] or "").strip())]
            metadata_invalid=len(parts)-len(verified)
            coverage.append({"canonical_listing_id":lid,
              "status":"REGISTERED_VERIFIED_PARTITION_METADATA" if verified and not metadata_invalid else
                       "REGISTERED_UNVERIFIED_PARTITION_METADATA" if parts else "NO_REGISTERED_H1_PARTITION",
              "registered_verified_partitions":len(verified),"registered_unverified_partitions":metadata_invalid,
              "registered_rows_in_intersecting_partitions":sum(int(p["row_count"]) for p in verified),
              "intervals":[{"start":p["interval_start_utc"],"end":p["interval_end_utc"],
                            "rows":int(p["row_count"]),"object_path":p["object_path"],
                            "content_sha256":p["content_sha256"]} for p in verified]})
    finally: con.close()
    return {"status":"PASS","catalog_sha256":catalog_sha,
      "identity_report_sha256":hashlib.sha256(report_raw).hexdigest(),"database_path":str(db),
      "as_of_utc":now.isoformat(),"window_start_utc":lo,"window_end_utc":hi,
      "identity_status_counts":dict(sorted(counts.items())),
      "verified_identity_count":len(eligible),
      "unresolved_identity_count":sum(v for k,v in counts.items() if k in {"UNRESOLVED","UNVERIFIED"}),
      "pending_identity_count":counts.get("PENDING",0),
      "non_verified_identity_count":sum(v for k,v in counts.items() if k in UNRESOLVED),
      "coverage_status_counts_for_verified_identities":dict(sorted(Counter(x["status"] for x in coverage).items())),
      "coverage":coverage,
      "coverage_semantics":"partition/manifest metadata only; not raw-byte readback or exchange-calendar completeness",
      "raw_object_sha256_recomputed":False,"read_only":True}
