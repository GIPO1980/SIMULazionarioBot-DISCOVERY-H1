"""Build an explicit 214-listing identity report without promoting candidates.

Only records in a separate, evidence-bearing certification artifact can become
VERIFIED. Every other canonical listing remains PENDING, UNRESOLVED or
UNVERIFIED. The builder never resolves provider symbols or guesses Market Fabric
IDs from tickers.
"""
from __future__ import annotations
import csv, hashlib, json, os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TOTAL=214
EQUITIES={"EQUITY","ADR","FIXED_LEVERAGE_UNDERLYING"}
NON_EQUITIES={"INDEX","VOLATILITY_INDEX","COMMODITY_FUTURE"}
class IdentityReportError(ValueError): pass

def _sha(data:bytes)->str: return hashlib.sha256(data).hexdigest()
def _s(row,key): 
    value=row.get(key)
    return "" if value is None else str(value).strip()

def _evidence_valid(items):
    return isinstance(items,list) and bool(items) and all(
        isinstance(x,dict) and all(str(x.get(k,"")).strip()
        for k in ("source","reference","source_url","checked_at_utc"))
        and str(x.get("source_sha256","")).strip() and len(str(x.get("source_sha256","")).strip())==64
        and all(ch in "0123456789abcdef" for ch in str(x.get("source_sha256","")).lower())
        and str(x.get("source_url","")).startswith(("https://","http://")) for x in items)

def _validate_certification(record,catalog_row):
    errors=[]
    cls=_s(record,"identity_class").upper()
    common=("ticker","market_name","calendar_key","provider_name","provider_symbol","tradingview_symbol","market_fabric_instrument_id","market_fabric_listing_id","instrument_name")
    required=list(common)
    if cls in EQUITIES: required.extend(("isin","mic","currency"))
    elif cls not in NON_EQUITIES: errors.append("unsupported_identity_class")
    if cls=="COMMODITY_FUTURE" and _s(record,"instrument_kind").upper() not in {"CONTINUOUS_FUTURE","CONTRACT"}:
        errors.append("commodity_future_kind_not_explicit")
    missing=[x for x in required if not _s(record,x)]
    if missing: errors.append("missing_fields:"+",".join(missing))
    if _s(record,"ticker")!=_s(catalog_row,"ticker"): errors.append("ticker_differs_from_canonical_catalog")
    for field in ("isin","mic","currency"):
        canonical=_s(catalog_row,field)
        certified=_s(record,field)
        if canonical and certified and canonical!=certified:
            errors.append(field+"_differs_from_canonical_catalog")
    if not _evidence_valid(record.get("evidence")): errors.append("identity_evidence_incomplete")
    return errors

def build_identity_report(catalog_path, certification_path=None, *, generated_at_utc=None):
    raw=Path(catalog_path).read_bytes()
    catalog=list(csv.DictReader(raw.decode("utf-8-sig").splitlines()))
    if len(catalog)!=TOTAL: raise IdentityReportError("canonical_catalog_must_have_214_rows")
    by_id={_s(x,"listing_id"):x for x in catalog}
    if "" in by_id or len(by_id)!=TOTAL: raise IdentityReportError("canonical_listing_ids_missing_or_duplicate")
    catalog_sha=_sha(raw)
    certification_sha=None; certified={}
    if certification_path:
        cert_raw=Path(certification_path).read_bytes()
        cert_payload=json.loads(cert_raw.decode("utf-8"))
        if not isinstance(cert_payload,dict) or cert_payload.get("schema_version")!="1.0":
            raise IdentityReportError("certification_artifact_schema_must_be_1_0")
        if cert_payload.get("catalog_sha256")!=catalog_sha:
            raise IdentityReportError("certification_artifact_catalog_fingerprint_mismatch")
        entries=cert_payload.get("records")
        if not isinstance(entries,list): raise IdentityReportError("certification_records_must_be_list")
        certification_sha=_sha(cert_raw)
        mfids=[]
        for item in entries:
            if not isinstance(item,dict): raise IdentityReportError("certification_record_not_object")
            lid=_s(item,"canonical_listing_id")
            if lid not in by_id: raise IdentityReportError("certification_listing_not_in_catalog:"+lid)
            if lid in certified: raise IdentityReportError("duplicate_certification:"+lid)
            if _s(item,"status").upper()!="VERIFIED": raise IdentityReportError("certification_must_explicitly_be_VERIFIED:"+lid)
            errors=_validate_certification(item,by_id[lid])
            if errors: raise IdentityReportError("invalid_certification:"+lid+":"+",".join(errors))
            mfid=_s(item,"market_fabric_listing_id")
            mfids.append(mfid); certified[lid]=item
        if len(mfids)!=len(set(mfids)): raise IdentityReportError("duplicate_market_fabric_listing_id")
    records=[]; counts=Counter()
    for lid,row in by_id.items():
        if lid in certified:
            record=dict(certified[lid]); record["canonical_listing_id"]=lid; record["status"]="VERIFIED"
        else:
            raw_status=(_s(row,"identity_status")+" "+_s(row,"source_mapping_status")).upper()
            status="UNRESOLVED" if "UNRESOLVED" in raw_status else "PENDING" if "PENDING" in raw_status else "UNVERIFIED"
            record={
                "canonical_listing_id":lid,"status":status,
                "ticker":_s(row,"ticker"),"isin":_s(row,"isin"),"mic":_s(row,"mic"),
                "currency":_s(row,"currency"),"market_candidate":_s(row,"market"),
                "provider_symbol_candidate":_s(row,"tradingview_symbol_candidate"),
                "source_instrument_id_candidate":_s(row,"source_instrument_id"),
                "identity_status_source":_s(row,"identity_status"),
                "source_mapping_status":_s(row,"source_mapping_status"),
                "evidence_status":_s(row,"source_evidence_status"),
            }
        records.append(record); counts[record["status"]]+=1
    generated=generated_at_utc or datetime.now(timezone.utc)
    if generated.tzinfo is None: raise IdentityReportError("generated_at_must_be_timezone_aware")
    return {
        "schema_version":"1.0","generated_at_utc":generated.astimezone(timezone.utc).isoformat(),
        "catalog_sha256":catalog_sha,"certification_artifact_sha256":certification_sha,
        "record_count":len(records),"identity_status_counts":dict(sorted(counts.items())),
        "verified_identity_count":counts["VERIFIED"],
        "unresolved_identity_count":counts["UNRESOLVED"]+counts["UNVERIFIED"],
        "pending_identity_count":counts["PENDING"],
        "non_verified_identity_count":counts["UNRESOLVED"]+counts["UNVERIFIED"]+counts["PENDING"],
        "records":records,
        "certification_semantics":"only explicit evidence-bearing records from certification artifact can be VERIFIED",
        "read_only_inputs":True,
    }

def write_identity_report(report, output_path):
    original=Path(output_path).expanduser()
    if original.is_symlink(): raise IdentityReportError("identity_report_output_must_not_be_symlink")
    target=original.resolve()
    target.parent.mkdir(parents=True,exist_ok=True)
    data=(json.dumps(report,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode("utf-8")
    try: fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    except FileExistsError: raise IdentityReportError("identity_report_output_exists_no_overwrite")
    try:
        with os.fdopen(fd,"wb") as stream: stream.write(data); stream.flush(); os.fsync(stream.fileno())
    except Exception: raise
    return {"path":str(target),"sha256":_sha(data),"bytes":len(data),"verified":report["verified_identity_count"],
            "unresolved":report["unresolved_identity_count"],"append_only":True}
