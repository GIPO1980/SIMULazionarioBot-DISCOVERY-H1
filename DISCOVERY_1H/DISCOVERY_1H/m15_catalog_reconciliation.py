"""Read-only reconciliation of the canonical 214-listing H1 universe."""
from __future__ import annotations

import csv
import hashlib
from collections import Counter
from pathlib import Path
from typing import Any

EXPECTED_LOTS = {"BASE169": 169, "GEM42": 42, "ALIBABA_HK": 1, "INDEX2": 2}
EXPECTED_TOTAL = sum(EXPECTED_LOTS.values())
REQUIRED_COLUMNS = {
    "perimeter_id", "perimeter_lot", "listing_id", "identity_key", "ticker",
    "market", "source_mapping_status", "identity_status", "H1_status",
}


class CatalogReconciliationError(ValueError):
    """The canonical catalog is incomplete, ambiguous, or inconsistent."""


def reconcile_catalog(path: str | Path) -> dict[str, Any]:
    """Validate catalog identity keys, listing uniqueness, and lot counts.

    This stage does not certify identities or H1 availability. Those are
    deliberately separate gates and are reported as distributions only.
    No files or databases are modified.
    """
    source = Path(path)
    if not source.is_file():
        raise CatalogReconciliationError("canonical_catalog_missing")
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    try:
        reader = csv.DictReader(raw.decode("utf-8-sig").splitlines())
        if not reader.fieldnames or not REQUIRED_COLUMNS.issubset(reader.fieldnames):
            missing = sorted(REQUIRED_COLUMNS - set(reader.fieldnames or ()))
            raise CatalogReconciliationError("canonical_catalog_columns_missing:" + ",".join(missing))
        rows = list(reader)
    except UnicodeDecodeError as exc:
        raise CatalogReconciliationError("canonical_catalog_not_utf8") from exc
    if len(rows) != EXPECTED_TOTAL:
        raise CatalogReconciliationError(f"canonical_catalog_count:{len(rows)}:expected:{EXPECTED_TOTAL}")

    lot_counts = Counter((row.get("perimeter_lot") or "").strip() for row in rows)
    if dict(lot_counts) != EXPECTED_LOTS:
        raise CatalogReconciliationError("canonical_catalog_lot_counts:" + repr(dict(sorted(lot_counts.items()))))

    listing_ids = [(row.get("listing_id") or "").strip() for row in rows]
    identity_keys = [(row.get("identity_key") or "").strip() for row in rows]
    tickers = [(row.get("ticker") or "").strip() for row in rows]
    if any(not value for value in listing_ids):
        raise CatalogReconciliationError("canonical_catalog_empty_listing_id")
    if len(set(listing_ids)) != EXPECTED_TOTAL:
        raise CatalogReconciliationError("canonical_catalog_duplicate_listing_id")
    if any(not value for value in identity_keys):
        raise CatalogReconciliationError("canonical_catalog_empty_identity_key")
    if len(set(identity_keys)) != EXPECTED_TOTAL:
        raise CatalogReconciliationError("canonical_catalog_duplicate_identity_key")
    if any(not value for value in tickers):
        raise CatalogReconciliationError("canonical_catalog_empty_ticker")
    if any((row.get("perimeter_id") or "").strip() != "CANONICAL_214" for row in rows):
        raise CatalogReconciliationError("canonical_catalog_perimeter_mismatch")

    source_hashes = {
        (row.get("source_sha256") or "").strip().lower()
        for row in rows if row.get("perimeter_lot") == "BASE169"
    }
    if len(source_hashes) != 1 or any(
        len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value)
        for value in source_hashes
    ):
        raise CatalogReconciliationError("base169_source_fingerprint_missing_or_conflicted")

    identity_states = Counter((row.get("identity_status") or "MISSING").strip().upper() for row in rows)
    mapping_states = Counter((row.get("source_mapping_status") or "MISSING").strip().upper() for row in rows)
    H1_states = Counter((row.get("H1_status") or "MISSING").strip().upper() for row in rows)
    return {
        "status": "PASS",
        "catalog_path": str(source),
        "catalog_sha256": digest,
        "listing_count": len(rows),
        "lot_counts": dict(sorted(lot_counts.items())),
        "unique_listing_ids": len(set(listing_ids)),
        "unique_identity_keys": len(set(identity_keys)),
        "identity_status_counts": dict(sorted(identity_states.items())),
        "mapping_status_counts": dict(sorted(mapping_states.items())),
        "H1_status_counts": dict(sorted(H1_states.items())),
        "base169_source_sha256": next(iter(source_hashes)),
        "identity_certification_performed": False,
        "H1_bar_availability_verified": False,
        "read_only": True,
    }
