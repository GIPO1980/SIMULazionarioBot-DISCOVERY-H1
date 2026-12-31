#!/usr/bin/env python3
"""Read-only uniqueness audit for the append-only equity price history."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def load_isins(master_path: Path) -> dict[str, str]:
    with master_path.open(encoding="utf-8-sig", newline="") as stream:
        return {
            (row.get("ticker") or "").strip().upper(): (row.get("isin") or "").strip().upper()
            for row in csv.DictReader(stream)
            if row.get("ticker")
        }


def identity(record: dict, isins: dict[str, str]):
    ticker = str(record.get("ticker") or "").strip().upper()
    instrument = str(record.get("isin") or isins.get(ticker) or ticker).strip().upper()
    interval = str(record.get("interval") or record.get("timeframe") or ("year_zero" if record.get("baseline") == "YEAR_ZERO" else "")).strip().lower()
    raw_time = record.get("quote_time") or record.get("quote_date")
    if not instrument or not interval or not raw_time:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        stamp = stamp.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None
    return instrument, interval, stamp


def audit(history_path: Path, master_path: Path, candidate_path: Path | None = None) -> dict:
    isins = load_isins(master_path)
    seen: dict[tuple, tuple[str, str]] = {}
    exact_duplicates = 0
    conflicting_duplicates = 0
    invalid_json = 0
    invalid_identity = 0
    rows = 0
    by_ticker = Counter()
    by_interval = Counter()
    by_source = Counter()
    examples = []
    candidate_lines = []
    with history_path.open(encoding="utf-8") as stream:
        for line_number, raw in enumerate(stream, 1):
            if not raw.strip():
                continue
            rows += 1
            try:
                record = json.loads(raw)
                if not isinstance(record, dict):
                    raise ValueError("JSON record is not an object")
            except (json.JSONDecodeError, ValueError):
                invalid_json += 1
                candidate_lines.append(raw)
                continue
            ticker = str(record.get("ticker") or "UNKNOWN").upper()
            interval = str(record.get("interval") or "UNKNOWN").lower()
            source = str(record.get("source") or "UNKNOWN")
            by_ticker[ticker] += 1
            by_interval[interval] += 1
            by_source[source] += 1
            key = identity(record, isins)
            if key is None:
                invalid_identity += 1
                candidate_lines.append(raw)
                continue
            canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            if key in seen:
                previous_digest, previous_line = seen[key]
                if digest == previous_digest:
                    exact_duplicates += 1
                    kind = "exact"
                else:
                    conflicting_duplicates += 1
                    kind = "conflict"
                if len(examples) < 20:
                    examples.append({"kind": kind, "key": key, "first_line": previous_line, "duplicate_line": line_number})
                if kind == "conflict":
                    candidate_lines.append(raw)
            else:
                seen[key] = (digest, line_number)
                candidate_lines.append(raw)
    candidate_info = None
    if candidate_path is not None:
        candidate_path.parent.mkdir(parents=True, exist_ok=True)
        with candidate_path.open("w", encoding="utf-8", newline="") as output:
            output.writelines(candidate_lines)
        candidate_info = {"file": str(candidate_path), "rows": len(candidate_lines), "bytes": candidate_path.stat().st_size,
                          "exact_duplicate_rows_removed": exact_duplicates,
                          "conflicting_duplicate_rows_preserved": conflicting_duplicates,
                          "invalid_rows_preserved": invalid_json + invalid_identity}
    return {
        "file": str(history_path),
        "bytes": history_path.stat().st_size,
        "rows": rows,
        "unique_bar_keys": len(seen),
        "exact_duplicate_rows": exact_duplicates,
        "conflicting_duplicate_rows": conflicting_duplicates,
        "invalid_json_rows": invalid_json,
        "rows_without_valid_identity": invalid_identity,
        "certified_unique": not (exact_duplicates or conflicting_duplicates or invalid_json or invalid_identity),
        "rows_by_interval": dict(sorted(by_interval.items())),
        "rows_by_source": dict(sorted(by_source.items())),
        "rows_by_ticker": dict(sorted(by_ticker.items())),
        "duplicate_examples": examples,
        "deduplicated_candidate": candidate_info,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", default="data/equity_price_history.jsonl")
    parser.add_argument("--master", default="data/equity_master.csv")
    parser.add_argument("--fail-on-duplicates", action="store_true")
    parser.add_argument("--candidate", help="Write a non-destructive candidate file; exact duplicate rows are removed, conflicts and invalid rows are retained.")
    args = parser.parse_args()
    report = audit(Path(args.history), Path(args.master), Path(args.candidate) if args.candidate else None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.fail_on_duplicates and not report["certified_unique"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
