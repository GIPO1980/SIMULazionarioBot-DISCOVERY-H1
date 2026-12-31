"""Daily fail-closed audit of Fineco KID dates against Vorvel instrument data."""
from __future__ import annotations

import hashlib
import html
import io
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path

import requests
import yaml


ROOT = Path(__file__).resolve().parent
REGISTRY = ROOT / "config" / "commodities_premium.yaml"
OUTPUT = ROOT / "data" / "commodity_kid_audit.jsonl"


def _normalise_text(value: str) -> str:
    value = html.unescape(re.sub(r"<[^>]+>", " ", value or ""))
    return re.sub(r"\s+", " ", value).strip()


def _parse_date_near_label(text: str, labels):
    for label in labels:
        pattern = re.compile(
            r"(?:" + label + r")\s*[:\-]?\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})",
            flags=re.IGNORECASE,
        )
        match = pattern.search(text or "")
        if match:
            raw = match.group(1)
            for fmt in ("%d/%m/%Y", "%d.%m.%Y", "%d-%m-%Y"):
                try:
                    return datetime.strptime(raw, fmt).date().isoformat()
                except ValueError:
                    pass
    return None


def parse_last_trading_day(text: str):
    """Extract only a date explicitly attached to a last-trading-day label."""
    return _parse_date_near_label(
        text,
        (r"ultimo giorno di negoziazione", r"last trading day"),
    )


def parse_vorvel_last_trading_day(text: str):
    """Extract the certificate end-of-trading date from a Vorvel product detail."""
    return _parse_date_near_label(
        text,
        (r"data di fine negoziazioni", r"last trading date"),
    )


def _pdf_text(payload: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(payload))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def audit_registry(registry_path=REGISTRY, output_path=OUTPUT, now=None, get=requests.get):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    checked_at = now.astimezone(timezone.utc).isoformat()
    config = yaml.safe_load(Path(registry_path).read_text(encoding="utf-8")) or {}
    results = []

    for key, instrument in (config.get("instruments") or {}).items():
        isin = instrument.get("isin")
        pdf_url = instrument.get("kid_pdf_url")
        vorvel_url = instrument.get("vorvel_product_url")
        configured_day = instrument.get("last_trading_day")
        contract = (instrument.get("candidate_future") or {}).get("contract_code")
        kid_digest = None
        kid_day = None
        vorvel_day = None
        vorvel_status = None
        contract_match = False
        error_types = []
        status = "BLOCKED_KID_URL_MISSING"

        try:
            if not vorvel_url:
                raise ValueError("Vorvel product URL missing")
            page = get(vorvel_url, timeout=20, headers={"User-Agent": "SIMULazionario-KID-audit/1.0"})
            page.raise_for_status()
            page_text = _normalise_text(getattr(page, "text", "") or getattr(page, "content", b"").decode("utf-8", "replace"))
            vorvel_day = parse_vorvel_last_trading_day(page_text)
            status_matches = re.findall(r"\bStatus\s+(Active|Suspended|Liquidity Provider Off)\b", page_text, flags=re.IGNORECASE)
            vorvel_status = "; ".join(dict.fromkeys(value.title() for value in status_matches)) if status_matches else None
            contract_match = bool(contract and re.search(r"\b" + re.escape(contract) + r"\b", page_text, flags=re.IGNORECASE))
            if vorvel_day is None:
                status = "BLOCKED_VORVEL_DATE_NOT_EXPLICIT"
            elif configured_day and vorvel_day != configured_day:
                status = "BLOCKED_VORVEL_DATE_CHANGED_REVIEW_REQUIRED"
            elif contract and not contract_match:
                status = "BLOCKED_VORVEL_CONTRACT_MAPPING_CHANGED"
        except Exception as exc:
            status = "BLOCKED_VORVEL_REFERENCE_UNAVAILABLE"
            error_types.append(type(exc).__name__)

        if not pdf_url:
            status = "BLOCKED_KID_URL_MISSING"
        else:
            try:
                response = get(pdf_url, timeout=20, headers={"User-Agent": "SIMULazionario-KID-audit/1.0"})
                response.raise_for_status()
                payload = response.content
                if not payload.startswith(b"%PDF"):
                    raise ValueError("KID URL did not return a PDF document")
                kid_digest = hashlib.sha256(payload).hexdigest()
                kid_day = parse_last_trading_day(_pdf_text(payload))
                if kid_day is None:
                    status = "BLOCKED_LAST_TRADING_DAY_NOT_EXPLICIT"
                elif vorvel_day is None:
                    status = "BLOCKED_VORVEL_DATE_NOT_EXPLICIT"
                elif configured_day and vorvel_day != configured_day:
                    status = "BLOCKED_VORVEL_DATE_CHANGED_REVIEW_REQUIRED"
                elif contract and not contract_match:
                    status = "BLOCKED_VORVEL_CONTRACT_MAPPING_CHANGED"
                elif kid_day != vorvel_day:
                    status = "BLOCKED_KID_VORVEL_DATE_MISMATCH"
                elif date.fromisoformat(kid_day) < now.date():
                    status = "EXPIRED_LAST_TRADING_DAY_PASSED"
                else:
                    status = "KID_VORVEL_CROSSCHECK_OK"
            except Exception as exc:
                status = "BLOCKED_KID_FETCH_OR_PARSE_ERROR"
                error_types.append(type(exc).__name__)

        results.append({
            "schema_version": 2,
            "instrument_key": key,
            "isin": isin,
            "name": instrument.get("display_name"),
            "checked_at": checked_at,
            "kid_pdf_url": pdf_url,
            "vorvel_product_url": vorvel_url,
            "kid_sha256": kid_digest,
            "last_trading_day": kid_day or vorvel_day or configured_day,
            "kid_last_trading_day": kid_day,
            "vorvel_last_trading_day": vorvel_day,
            "configured_last_trading_day": configured_day,
            "last_trading_day_source": instrument.get("last_trading_day_source"),
            "contract_code": contract,
            "contract_mapping_match": contract_match,
            "vorvel_status": vorvel_status,
            "status": status,
            "error_types": error_types,
            "collection_enabled": False,
            "note": "Evidence audit only; PREMIUM collection remains blocked until KID, contract mapping and provider usage-rights gates are separately approved.",
        })

    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as stream:
        for record in results:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        stream.flush()
    print(json.dumps({"checked_at": checked_at, "instruments": len(results), "statuses": {r["instrument_key"]: r["status"] for r in results}}, ensure_ascii=False))
    return results


if __name__ == "__main__":
    audit_registry()
