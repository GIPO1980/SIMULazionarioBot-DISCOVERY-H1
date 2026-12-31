"""Read-only listing resolver and data bundle facade over MSCYFData."""
from __future__ import annotations

class MSCYFScannerBridge:
    def __init__(self, data: MSCYFData | None = None):
        self.data = data or MSCYFData()

    def get_listing_ids(self):
        return self.data.get_listing_ids()

    def resolve(self, ticker: str) -> dict:
        matches = self.data.resolve_ticker(ticker)
        if not matches:
            return {"status": "NOT_FOUND", "ticker": str(ticker).upper(),
                    "listing_id": None, "matches": []}
        if len(matches) != 1:
            return {"status": "AMBIGUOUS", "ticker": str(ticker).upper(),
                    "listing_id": None, "matches": matches}
        row = matches[0]
        identity = "IDENTITY_VERIFIED" if row.get("mapping_status") == "VERIFIED" else "IDENTITY_REVIEW_REQUIRED"
        return {"status": "RESOLVED", "ticker": str(ticker).upper(),
                "listing_id": row["listing_id"], "identity_status": identity,
                "listing": row, "matches": matches}

    def get_bundle(self, listing_id: str, start=None, end=None,
                   daily_timeframe: str = "1d", include_staging: bool = False):
        """Return only certified archive inputs; staging is excluded by default."""
        status = self.data.get_listing_status(listing_id)
        daily = self.data.get_daily(listing_id, start, end, daily_timeframe)
        hourly = self.data.get_daily(listing_id, start, end, "1h")
        m1 = self.data.get_m1(listing_id, start, end)
        staging = self.data.get_m1_staging(listing_id, start, end) if include_staging else []
        availability = ("DAILY_AND_M1" if daily and m1 else "DAILY_ONLY" if daily
                        else "M1_ONLY" if m1 else "NO_DATA")
        return {"listing_id": listing_id, "listing_status": status,
                "identity_status": ("IDENTITY_VERIFIED" if status and status.get("mapping_status") == "VERIFIED"
                                    else "IDENTITY_REVIEW_REQUIRED" if status else "IDENTITY_UNKNOWN"),
                "history_status": "HISTORY_AVAILABLE" if daily or hourly or m1 else "HISTORY_UNAVAILABLE",
                "availability": availability, "daily": daily, "hourly": hourly,
                "m1_canonical": m1, "m1_staging": staging,
                "m1_staging_status": "NOT_CERTIFIED" if staging else "NOT_PRESENT"}

    def get_availability(self, listing_id=None):
        return self.data.get_availability(listing_id)

    def close(self):
        self.data.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
