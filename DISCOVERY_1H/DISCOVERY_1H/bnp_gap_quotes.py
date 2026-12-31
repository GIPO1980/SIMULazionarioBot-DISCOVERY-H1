"""Fresh BNP indicative spot overlay for /gap; never substitutes for OHLC history."""
from __future__ import annotations

import csv
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
MASTER = ROOT / "data" / "equity_master.csv"


def _norm(value):
    value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower().strip()
    legal_suffix = r"(?:\s|[,.-])+(?:s\.?p\.?a\.?|s\.?a\.?|n\.?v\.?|p\.?l\.?c\.?|a\.?g\.?|corporation|incorporated|limited|ltd|company|group|corp|inc|plc|spa|sa|nv|se|ag)\.?$"
    while re.search(legal_suffix, value):
        value = re.sub(legal_suffix, "", value).strip()
    return re.sub(r"[^a-z0-9]", "", value)


def _stamp(raw, exchange, now):
    text = str(raw or "").strip()
    if not text or text.lower() in {"timestamp non individuato", "n/d", "none", "--"}:
        return None
    tz = ZoneInfo("America/New_York") if str(exchange).upper() in {"NASDAQ", "NYSE"} else ZoneInfo("Europe/Rome")
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if value.tzinfo is None:
            value = value.replace(tzinfo=tz)
    except ValueError:
        value = None
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%H:%M:%S", "%H:%M"):
            try:
                parsed = datetime.strptime(text, fmt)
                if "%Y" not in fmt:
                    parsed = parsed.replace(year=now.astimezone(tz).year, month=now.astimezone(tz).month, day=now.astimezone(tz).day)
                value = parsed.replace(tzinfo=tz)
                break
            except ValueError:
                continue
    return value.astimezone(timezone.utc) if value else None


def _number(value):
    text = str(value or "").strip().replace(" ", "")
    if not text:
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        result = float(text)
        return result if result > 0 else None
    except ValueError:
        return None


def collect_fresh_quotes(master_path=MASTER, now=None, snapshot=None):
    """Return ticker->quote only for timestamped, fresh BNP last prices."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    if snapshot is None:
        from bnp_market_data import collect_bnp_snapshot
        snapshot = collect_bnp_snapshot(timeout=4)

    with Path(master_path).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    aliases = {}
    for row in rows:
        ticker = str(row.get("ticker") or "").upper()
        if not ticker:
            continue
        for key in (row.get("company"), row.get("bnp_label"), ticker, ticker.removesuffix(".MI")):
            norm = _norm(key)
            if norm:
                bucket = aliases.setdefault(norm, {})
                bucket[ticker] = row

    quotes = {}
    for raw in (snapshot.get("raw_matches") or []):
        if raw.get("price_field") != "last_price":
            continue
        price = _number(raw.get("price_text"))
        if price is None:
            continue
        matches = aliases.get(_norm(raw.get("name")), {})
        if len(matches) != 1:
            continue
        row = next(iter(matches.values()))
        stamp = _stamp(raw.get("source_stamp"), row.get("exchange"), now)
        if stamp is None:
            continue
        age = (now - stamp).total_seconds() / 60
        if age < -2 or age > 30:
            continue
        ticker = str(row["ticker"]).upper()
        old = quotes.get(ticker)
        if old is None or stamp > old["timestamp_utc"]:
            quotes[ticker] = {
                "price": price, "timestamp_utc": stamp,
                "timestamp": stamp.isoformat(), "source": "BNP Paribas",
                "age_minutes": max(0.0, age),
            }
    return quotes


def apply_quotes(items, quotes):
    """Overlay fresh BNP spot prices on Yahoo-derived gap structure; drop already-filled gaps."""
    output = []
    for original in items:
        item = dict(original)
        # Never replace an extended-hours quote with a regular-session BNP spot.
        quote = None if item.get("session_type") == "PREMARKET" else quotes.get(str(item.get("symbol", "")).upper())
        if quote:
            price = float(quote["price"])
            fill = float(item["fill_price"])
            if (item["gap_side"] == "UP" and price <= fill) or (item["gap_side"] == "DOWN" and price >= fill):
                continue
            item.update(price=price, price_source=quote["source"],
                        price_timestamp=quote["timestamp"],
                        price_age_minutes=quote["age_minutes"])
            item["distance_pct"] = ((price / fill - 1) * 100 if item["gap_side"] == "UP"
                                    else (fill / price - 1) * 100)
            item["distance_pct"] = abs(float(item["distance_pct"]))
        else:
            item.setdefault("price_source", "Yahoo Finance 1h")
            item.setdefault("price_timestamp", item.get("timestamp"))
        output.append(item)
    return output
