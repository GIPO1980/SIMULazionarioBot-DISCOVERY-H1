"""Read-only MSCYF adapter for DEF1d and M1WEEK SQLite releases.

The runtime supplies local, verified read-only copies via explicit paths.
This module never downloads, writes, migrates, or promotes archive data.
"""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

class MSCYFConfigurationError(RuntimeError):
    pass

class MSCYFData:
    def __init__(self, daily_path: str | os.PathLike | None = None,
                 m1_path: str | os.PathLike | None = None):
        self.daily_path = Path(daily_path or os.getenv("MSCYF_DEF1D_PATH", "")).expanduser()
        self.m1_path = Path(m1_path or os.getenv("MSCYF_M1WEEK_PATH", "")).expanduser()
        self._daily = self._open(self.daily_path, required=("bars", "instruments", "listings"))
        try:
            self._m1 = self._open(self.m1_path, required=("M1WEEK_BARS_V2", "instruments", "listings"))
        except Exception:
            self._daily.close()
            raise

    @staticmethod
    def _open(path: Path, required: tuple[str, ...]) -> sqlite3.Connection:
        if not str(path) or not path.is_file():
            raise MSCYFConfigurationError("MSCYF database path missing or unreadable")
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        names = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        missing = set(required) - names
        if missing:
            conn.close()
            raise MSCYFConfigurationError("MSCYF schema mismatch: " + ",".join(sorted(missing)))
        return conn

    @staticmethod
    def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
        return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}

    @staticmethod
    def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> list[dict]:
        return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def get_listing_ids(self) -> list[str]:
        sql = "SELECT id FROM listings ORDER BY id"
        ids = {str(r[0]) for r in self._daily.execute(sql)}
        ids.update(str(r[0]) for r in self._m1.execute(sql))
        return sorted(ids)

    def get_listing_status(self, listing_id: str) -> dict | None:
        sql = """SELECT l.id AS listing_id,l.instrument_id,l.ticker,l.market,l.currency,
                 l.quote_type,l.listing_kind,l.origin,l.mapping_status,l.provider_status,
                 l.approved,l.evidence,l.last_check,i.name AS instrument_name,
                 i.isin,i.source_ticker,i.source_status
                 FROM listings l LEFT JOIN instruments i ON i.id=l.instrument_id
                 WHERE l.id=?"""
        daily = self._rows(self._daily, sql, (str(listing_id),))
        m1 = self._rows(self._m1, sql, (str(listing_id),))
        row = (daily or m1)
        if not row:
            return None
        return row[0]

    def resolve_ticker(self, ticker: str) -> list[dict]:
        """Return every exact case-insensitive match; never select an ambiguous listing."""
        value = str(ticker or "").strip().upper()
        if not value:
            return []
        sql = """SELECT l.id AS listing_id,l.instrument_id,l.ticker,l.market,l.currency,
                 l.mapping_status,l.provider_status,l.approved,i.name AS instrument_name,
                 i.isin,i.source_ticker,i.source_status
                 FROM listings l LEFT JOIN instruments i ON i.id=l.instrument_id
                 WHERE UPPER(l.ticker)=? OR UPPER(i.source_ticker)=?
                 ORDER BY l.id"""
        found = {}
        for conn in (self._daily, self._m1):
            for row in self._rows(conn, sql, (value, value)):
                found[row["listing_id"]] = row
        return [found[key] for key in sorted(found)]

    def get_daily(self, listing_id: str, start=None, end=None, timeframe: str = "1d") -> list[dict]:
        if timeframe not in {"1d", "1h"}:
            raise ValueError("unsupported_daily_timeframe")
        return self._get_bars(self._daily, "bars", listing_id, timeframe, start, end)

    def get_m1(self, listing_id: str, start=None, end=None) -> list[dict]:
        """Canonical M1 only. Staging is intentionally not exposed here."""
        table = "M1WEEK_BARS_V2"
        cols = self._columns(self._m1, table)
        required = {"listing_id", "timestamp", "open", "high", "low", "close", "volume"}
        if not required.issubset(cols):
            raise MSCYFConfigurationError("M1WEEK canonical schema mismatch")
        return self._select_bars(self._m1, table, listing_id, "1m", start, end)

    def get_m1_staging(self, listing_id: str, start=None, end=None) -> list[dict]:
        table = "M1WEEK_STAGING_V2"
        names = {r[0] for r in self._m1.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if table not in names:
            return []
        rows = self._select_bars(self._m1, table, listing_id, "1m", start, end)
        for row in rows:
            row["data_status"] = "NOT_CERTIFIED"
        return rows

    def _get_bars(self, conn, table, listing_id, timeframe, start, end):
        cols = self._columns(conn, table)
        if "timeframe" not in cols:
            raise MSCYFConfigurationError("bars timeframe column missing")
        return self._select_bars(conn, table, listing_id, timeframe, start, end)

    @staticmethod
    def _select_bars(conn, table, listing_id, timeframe, start, end):
        cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
        timestamp = "timestamp" if "timestamp" in cols else None
        required = {"listing_id", "open", "high", "low", "close", "volume"}
        if not timestamp or not required.issubset(cols):
            raise MSCYFConfigurationError(f"{table} OHLCV schema mismatch")
        clauses = ["listing_id=?"]
        params: list[Any] = [str(listing_id)]
        if "timeframe" in cols:
            clauses.append("timeframe=?")
            params.append(timeframe)
        if start is not None:
            clauses.append("timestamp>=?")
            params.append(str(start))
        if end is not None:
            clauses.append("timestamp<=?")
            params.append(str(end))
        sql = f'SELECT * FROM "{table}" WHERE ' + " AND ".join(clauses) + " ORDER BY timestamp"
        return [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]

    def get_availability(self, listing_id: str | None = None) -> dict:
        if listing_id is None:
            daily = self._daily.execute("SELECT COUNT(DISTINCT listing_id) FROM bars WHERE timeframe='1d'").fetchone()[0]
            m1 = self._m1.execute("SELECT COUNT(DISTINCT listing_id) FROM M1WEEK_BARS_V2").fetchone()[0]
        else:
            daily = self._daily.execute("SELECT COUNT(*) FROM bars WHERE listing_id=? AND timeframe='1d'", (str(listing_id),)).fetchone()[0]
            m1 = self._m1.execute("SELECT COUNT(*) FROM M1WEEK_BARS_V2 WHERE listing_id=?", (str(listing_id),)).fetchone()[0]
        return {"daily": int(daily), "m1_canonical": int(m1),
                "availability": "DAILY_AND_M1" if daily and m1 else
                "DAILY_ONLY" if daily else "M1_ONLY" if m1 else "NO_DATA"}

    def close(self):
        for conn in (getattr(self, "_daily", None), getattr(self, "_m1", None)):
            if conn is not None:
                conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
