"""Append-only daily point-in-time cross-source observation archive (no trading signals)."""
from __future__ import annotations
import json, os
from datetime import datetime, timezone
from pathlib import Path


def build_record(context, captured_at=None):
    captured_at = captured_at or datetime.now(timezone.utc)
    groups = context.get("groups", {})
    observations = []
    for group, items in groups.items():
        for name, quote in items.items():
            if not isinstance(quote, dict):
                continue
            observations.append({
                "group": group, "name": name, "symbol": quote.get("symbol"),
                "observed_change_pct": quote.get("change"),
                "short_change_pct": quote.get("short"),
                "bnp_daily_change_pct": quote.get("bnp_change_pct"),
                "source": quote.get("source"),
                "source_timestamp": quote.get("stamp"),
                "source_age_minutes": quote.get("age_min"),
                "bnp_source_timestamp": quote.get("bnp_stamp"),
            })
    bnp = context.get("bnp", {})
    return {
        "schema_version": 2,
        "captured_at": captured_at.astimezone(timezone.utc).isoformat(),
        "context_asof": context.get("asof"),
        "bnp_fetched_at": bnp.get("fetched_at"),
        "bnp_pages_ok": bnp.get("pages_ok"),
        "bnp_errors": bnp.get("errors", []),
        "observations": observations,
        "method_note": (
            "Append-only point-in-time snapshot. BNP daily percentage and intraday/EOD "
            "quotes retain distinct horizons. Missing historical BNP data is never inferred."
        ),
    }


def append_record(record, path=None, max_records=None):
    """Append-only JSONL. max_records is ignored for backward compatibility; no auto-pruning."""
    path = Path(path or os.environ.get("MARKET_ARCHIVE_PATH", "data/market_observations.jsonl"))
    path.parent.mkdir(parents=True, exist_ok=True)
    key = record.get("captured_at")
    if not key:
        raise ValueError("record.captured_at is required")
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                if json.loads(line).get("captured_at") == key:
                    return path
            except json.JSONDecodeError:
                continue
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("a", encoding="utf-8") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    return path


def main():
    record = build_record(collect_context())
    path = append_record(record)
    print(f"Saved {len(record['observations'])} observations to {path}; BNP pages {record['bnp_pages_ok']}/4")


if __name__ == "__main__":
    main()
