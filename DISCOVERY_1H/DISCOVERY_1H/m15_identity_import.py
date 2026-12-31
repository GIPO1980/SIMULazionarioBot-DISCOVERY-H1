"""Append-only import of explicitly certified identities into Market Fabric v2."""
from __future__ import annotations
import csv,hashlib,json,os,sqlite3
from datetime import datetime,timezone
from pathlib import Path
from typing import Any

class IdentityImportError(RuntimeError): pass
EQUITIES={"EQUITY","ADR","FIXED_LEVERAGE_UNDERLYING"}
NON_EQUITIES={"INDEX","VOLATILITY_INDEX","COMMODITY_FUTURE"}

def import_verified_identities(catalog_path,identity_report_path,database_path,*,confirm_import=False,now=None):
    if confirm_import is not True: raise IdentityImportError("explicit_identity_import_confirmation_required")
    if os.environ.get("H1_ALLOW_IDENTITY_IMPORT")!="YES":
        raise IdentityImportError("H1_ALLOW_IDENTITY_IMPORT_must_be_YES")
    catalog_raw=Path(catalog_path).read_bytes()
    catalog_sha=hashlib.sha256(catalog_raw).hexdigest()
    report_raw=Path(identity_report_path).read_bytes()
    report=json.loads(report_raw.decode("utf-8"))
    if report.get("schema_version")!="1.0" or report.get("catalog_sha256")!=catalog_sha:
        raise IdentityImportError("identity_report_catalog_fingerprint_mismatch")
    catalog=list(csv.DictReader(catalog_raw.decode("utf-8-sig").splitlines()))
    if len(catalog)!=212: raise IdentityImportError("canonical_catalog_must_cover_212_listings")
    catalog_by_id={str(x.get("listing_id","")).strip():x for x in catalog}
    records=report.get("records")
    ids=[str(x.get("canonical_listing_id","")).strip() for x in records] if isinstance(records,list) else []
    if len(ids)!=212 or len(set(ids))!=212 or set(ids)!=set(catalog_by_id):
        raise IdentityImportError("identity_report_listing_set_mismatch")
    allowed={"VERIFIED","UNRESOLVED","UNVERIFIED","PENDING"}
    if any(str(x.get("status","")).upper() not in allowed for x in records):
        raise IdentityImportError("identity_report_contains_unsupported_status")
    verified=[x for x in records if str(x.get("status","")).upper()=="VERIFIED"]
    unresolved=[x for x in records if str(x.get("status","")).upper()!="VERIFIED"]
    target=Path(database_path).expanduser()
    if target.is_symlink() or not target.is_file(): raise IdentityImportError("valid_regular_market_fabric_database_required")
    from market_fabric_v2.storage_schema import verify_database
    schema=verify_database(target)
    if not schema.get("valid"): raise IdentityImportError("market_fabric_schema_invalid")
    stamp=(now or datetime.now(timezone.utc))
    if stamp.tzinfo is None: raise IdentityImportError("import_timestamp_must_be_timezone_aware")
    recorded=stamp.astimezone(timezone.utc).isoformat()
    instruments={}
    listings={}
    seen_listing_ids=set()
    for r in verified:
        cls=str(r.get("identity_class","")).upper()
        if cls not in EQUITIES|NON_EQUITIES: raise IdentityImportError("unsupported_identity_class")
        canonical_id=str(r.get("canonical_listing_id") or "").strip()
        canonical=catalog_by_id[canonical_id]
        if str(r.get("ticker","")).strip()!=str(canonical.get("ticker","")).strip():
            raise IdentityImportError("certified_ticker_differs_from_canonical_catalog:"+canonical_id)
        for field in ("isin","mic","currency"):
            expected=str(canonical.get(field,"") or "").strip()
            actual=str(r.get(field,"") or "").strip()
            if expected and actual!=expected:
                raise IdentityImportError("certified_"+field+"_differs_from_canonical_catalog:"+canonical_id)
        instrument_id=str(r.get("market_fabric_instrument_id") or "").strip()
        listing_id=str(r.get("market_fabric_listing_id") or "").strip()
        if not instrument_id or not listing_id: raise IdentityImportError("explicit_market_fabric_instrument_and_listing_ids_required")
        if listing_id in seen_listing_ids: raise IdentityImportError("duplicate_market_fabric_listing_id:"+listing_id)
        seen_listing_ids.add(listing_id)
        evidence=r.get("evidence")
        if not isinstance(evidence,list) or not evidence: raise IdentityImportError("identity_evidence_missing")
        source=str(evidence[0].get("source","")).strip()
        reference=str(evidence[0].get("reference","")).strip()
        checked_at=str(evidence[0].get("checked_at_utc","")).strip()
        source_url=str(evidence[0].get("source_url","")).strip()
        source_sha=str(evidence[0].get("source_sha256","")).lower()
        if not source or not reference or not checked_at or not source_url.startswith(("https://","http://")) or len(source_sha)!=64 or any(c not in "0123456789abcdef" for c in source_sha):
            raise IdentityImportError("identity_evidence_source_url_or_sha256_invalid")
        name=str(r.get("instrument_name") or "").strip()
        if not name: raise IdentityImportError("instrument_name_required")
        instrument={
            "instrument_id":instrument_id,"issuer_id":r.get("issuer_id") or None,
            "instrument_name":name,"asset_class":cls,"isin":r.get("isin") or None,
            "source_name":source,"source_url":source_url,"quality_status":"VERIFIED",
            "valid_from":r.get("valid_from") or None,"valid_to":r.get("valid_to") or None,
            "recorded_at":recorded,"supersedes_id":None,
        }
        listing={
            "listing_id":listing_id,"instrument_id":instrument_id,"ticker":str(r.get("ticker") or "").strip(),
            "mic":r.get("mic") or None,"market_name":str(r.get("market_name") or "").strip(),
            "currency":r.get("currency") or None,"isin":r.get("isin") or None,
            "provider_name":str(r.get("provider_name") or "").strip(),
            "provider_symbol":str(r.get("provider_symbol") or "").strip(),
            "tradingview_symbol":str(r.get("tradingview_symbol") or "").strip(),
            "instrument_kind":r.get("instrument_kind") or None,
            "session_timezone":r.get("session_timezone") or None,
            "source_name":source,"source_url":source_url,"quality_status":"VERIFIED",
            "valid_from":r.get("valid_from") or None,"valid_to":r.get("valid_to") or None,
            "recorded_at":recorded,"supersedes_id":None,
        }
        if not str(r.get("calendar_key") or "").strip():
            raise IdentityImportError("explicit_exchange_calendar_key_required")
        if not listing["ticker"] or not listing["market_name"] or not listing["provider_name"] or not listing["provider_symbol"] or not listing["tradingview_symbol"]:
            raise IdentityImportError("required_listing_fields_missing")
        if cls in EQUITIES and (not listing["isin"] or not listing["mic"] or not listing["currency"]):
            raise IdentityImportError("equity_identity_requires_isin_mic_currency")
        if cls=="COMMODITY_FUTURE" and listing["instrument_kind"] not in {"CONTINUOUS_FUTURE","CONTRACT"}:
            raise IdentityImportError("commodity_future_kind_not_explicit")
        if instrument_id in instruments:
            core=("issuer_id","instrument_name","asset_class","isin","source_name","source_url","valid_from","valid_to")
            if any(instruments[instrument_id][k]!=instrument[k] for k in core):
                raise IdentityImportError("conflicting_instrument_certifications:"+instrument_id)
        if listing_id in listings and listings[listing_id]!=listing:
            raise IdentityImportError("duplicate_listing_certification:"+listing_id)
        instruments[instrument_id]=instrument; listings[listing_id]=listing

    con=sqlite3.connect(str(target));con.row_factory=sqlite3.Row
    inserted_i=inserted_l=existing_i=existing_l=0
    inserted_q=existing_q=0
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("BEGIN IMMEDIATE")
        for candidate in unresolved:
            status=str(candidate.get("status","")).upper()
            canonical_id=str(candidate["canonical_listing_id"])
            candidate_id=hashlib.sha256((catalog_sha+"|"+canonical_id+"|"+status).encode()).hexdigest()
            quarantine_row={
                "candidate_id":candidate_id,"source_id":None,"source_record_id":canonical_id,
                "raw_identity_json":json.dumps(candidate,sort_keys=True,separators=(",",":"),ensure_ascii=False),
                "reason_code":"IDENTITY_STATUS_"+status,"recorded_at":recorded,
            }
            existing=con.execute("SELECT * FROM identity_quarantine WHERE candidate_id=?",(candidate_id,)).fetchone()
            if existing is None:
                cols=list(quarantine_row)
                con.execute("INSERT INTO identity_quarantine("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",
                            tuple(quarantine_row[k] for k in cols))
                inserted_q+=1
            else:
                mismatches=[k for k,v in quarantine_row.items() if k!="recorded_at" and existing[k]!=v]
                if mismatches: raise IdentityImportError("existing_quarantine_conflict:"+candidate_id)
                existing_q+=1
        for iid,row in instruments.items():
            existing=con.execute("SELECT * FROM instruments WHERE instrument_id=?",(iid,)).fetchone()
            if existing is None:
                cols=list(row); con.execute("INSERT INTO instruments("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",tuple(row[k] for k in cols));inserted_i+=1
            else:
                mismatches=[k for k,v in row.items() if k!="recorded_at" and existing[k]!=v]
                if mismatches: raise IdentityImportError("existing_instrument_conflict:"+iid+":"+",".join(mismatches))
                existing_i+=1
        for lid,row in listings.items():
            existing=con.execute("SELECT * FROM listings WHERE listing_id=?",(lid,)).fetchone()
            if existing is None:
                cols=list(row); con.execute("INSERT INTO listings("+",".join(cols)+") VALUES("+",".join("?" for _ in cols)+")",tuple(row[k] for k in cols));inserted_l+=1
            else:
                mismatches=[k for k,v in row.items() if k!="recorded_at" and existing[k]!=v]
                if mismatches: raise IdentityImportError("existing_listing_conflict:"+lid+":"+",".join(mismatches))
                existing_l+=1
        con.commit()
    except Exception:
        con.rollback();raise
    finally: con.close()
    verified_schema=verify_database(target)
    if not verified_schema.get("valid"): raise IdentityImportError("market_fabric_schema_invalid_after_identity_import")
    status="QUARANTINE_ONLY" if not verified else "IMPORTED"
    if not (inserted_i or inserted_l or inserted_q): status="ALREADY_PRESENT"
    return {"status":status,"inserted_instruments":inserted_i,"inserted_listings":inserted_l,
            "inserted_quarantine_candidates":inserted_q,
            "already_present_instruments":existing_i,"already_present_listings":existing_l,
            "already_present_quarantine_candidates":existing_q,
            "database_modified":bool(inserted_i or inserted_l or inserted_q),"schema_verified":True,
            "market_data_downloaded":False,"mega_written":False}
