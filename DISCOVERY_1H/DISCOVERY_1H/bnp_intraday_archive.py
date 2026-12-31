"""Append-only, hash-chained BNP point-in-time archive."""
from __future__ import annotations
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def make_record(snapshot, captured_at=None):
    now = captured_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    items = []
    for name, quote in (snapshot.get("items") or {}).items():
        if not isinstance(quote, dict):
            continue
        stamp = quote.get("source_stamp")
        items.append({
            "name": name,
            "page": quote.get("page"),
            "indicative_price_text": quote.get("price_text"),
            "price_field": quote.get("price_field", "unspecified"),
            "daily_change_pct": quote.get("change_pct"),
            "source_timestamp_text": stamp,
            "source_timestamp_parsed": bool(stamp and stamp != "timestamp non individuato"),
            "source_url": quote.get("url"),
            "raw_quote": quote,
        })
    return {
        "schema_version": 2,
        "captured_at": now.isoformat(),
        "provider": snapshot.get("provider", "BNP public indicative pages"),
        "provider_fetched_at": snapshot.get("fetched_at"),
        "pages_ok": snapshot.get("pages_ok", 0),
        "errors": snapshot.get("errors", []),
        "observations": items,
        "raw_matches": snapshot.get("raw_matches", []),
        "interpretation": (
            "BNP public indicative snapshot; capture time is not necessarily quote time. "
            "No lead over Yahoo/Stooq is assumed: it must be measured only on comparable "
            "instruments and independently timestamped observations."
        ),
    }


def validate_snapshot(snapshot):
    """Fail closed: never archive a technically successful but empty BNP scrape."""
    rows = snapshot.get("raw_matches") or []
    priced = [
        row for row in rows
        if isinstance(row, dict)
        and row.get("price_text") is not None
        and row.get("price_field") in {"last_price", "previous_close"}
    ]
    if not priced:
        diagnostics = snapshot.get("page_diagnostics") or {}
        summary = {
            name: {
                "status": detail.get("http_status"),
                "rows": detail.get("table_rows", 0),
                "priced": detail.get("priced_rows", 0),
                "error": detail.get("error"),
            }
            for name, detail in diagnostics.items()
        }
        raise RuntimeError(
            "BNP capture returned zero priced rows; archive NOT appended. "
            + _canonical(summary)
        )
    return len(priced)


def append_record(record, path=None, retention_days=None):
    """Append one immutable, hash-chained JSONL row; legacy retention argument is ignored."""
    path = Path(path or os.environ.get(
        "BNP_INTRADAY_ARCHIVE_PATH", "data/bnp_intraday_observations.jsonl"
    ))
    path.parent.mkdir(parents=True, exist_ok=True)
    key = record.get("captured_at")
    if not key:
        raise ValueError("record.captured_at is required")

    previous_hash = None
    count = 0
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            count += 1
            if item.get("captured_at") == key:
                return path, count
            if item.get("record_hash"):
                previous_hash = item["record_hash"]

    row = dict(record)
    row["previous_hash"] = previous_hash
    row.pop("record_hash", None)
    row["record_hash"] = hashlib.sha256(_canonical(row).encode("utf-8")).hexdigest()
    with path.open("a", encoding="utf-8") as stream:
        stream.write(_canonical(row) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    return path, count + 1


def verify_archive(path=None):
    """Return (ok, checked_rows, errors) for the hash chain; legacy unhashed rows are allowed."""
    path = Path(path or os.environ.get(
        "BNP_INTRADAY_ARCHIVE_PATH", "data/bnp_intraday_observations.jsonl"
    ))
    if not path.exists():
        return True, 0, []
    previous_hash = None
    checked = 0
    errors = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            errors.append(f"line {line_number}: invalid JSON")
            continue
        digest = row.get("record_hash")
        if not digest:
            continue
        if row.get("previous_hash") != previous_hash:
            errors.append(f"line {line_number}: previous hash mismatch")
        payload = dict(row)
        payload.pop("record_hash", None)
        calculated = hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()
        if calculated != digest:
            errors.append(f"line {line_number}: record hash mismatch")
        previous_hash = digest
        checked += 1
    return not errors, checked, errors


def main():
    from bnp_market_data import collect_bnp_snapshot
    snapshot = collect_bnp_snapshot()
    priced_rows = validate_snapshot(snapshot)
    record = make_record(snapshot)
    path, count = append_record(record)
    ok, checked, errors = verify_archive(path)
    if not ok:
        raise RuntimeError("BNP archive integrity check failed: " + "; ".join(errors[:3]))
    print(
        f"BNP archive: {count} immutable snapshots; hash-chain rows={checked}; "
        f"pages={record['pages_ok']}/{snapshot.get('pages_total', record['pages_ok'])}; "
        f"rows={len(record['raw_matches'])}; priced={priced_rows}; "
        f"live={sum(1 for x in record['observations'] if x.get('price_field') == 'last_price')}; "
        f"close={sum(1 for x in record['observations'] if x.get('price_field') == 'previous_close')}; file={path}"
    )


if __name__ == "__main__":
    main()
