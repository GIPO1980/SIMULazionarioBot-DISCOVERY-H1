"""BNP public market overview collector.

Captures live indicative fields and clearly-labelled previous closes. BNP pages
may show "No data" for current prices outside the provider session; we never
mislabel a close as a live quote.
"""
from datetime import datetime, timezone
import re

BNP_PAGES = {
    "Indici": "https://warrants.bnpparibas.com/ita/it/market-overview/indices/",
    "Materie prime": "https://warrants.bnpparibas.com/ita/it/market-overview/commodities/",
    "Tassi e valute": "https://warrants.bnpparibas.com/ita/it/market-overview/currencies/",
    "NASDAQ 100 USA stocks": "https://warrants.bnpparibas.com/ita/it/market-overview/nasdaq-100/",
    "Dow Jones USA stocks": "https://warrants.bnpparibas.com/ita/it/market-overview/dow-jones/",
    "S&P 500 USA stocks": "https://warrants.bnpparibas.com/ita/it/market-overview/s-p-500/",
    "Euro Stoxx 50 stocks": "https://warrants.bnpparibas.com/ita/it/market-overview/euro-stoxx-50/",
    "DAX stocks": "https://warrants.bnpparibas.com/ita/it/market-overview/dax/",
    "Overview": "https://warrants.bnpparibas.com/ita/it/market-overview/",
}

def _norm(value):
    return re.sub(r"\s+", " ", str(value)).strip()

def _is_missing(value):
    return _norm(value).lower() in {"", "nan", "none", "no data", "n/a", "--", "-"}

def _display_price(value):
    """Keep pandas-parsed decimal values in Italian display notation."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _norm(value)
    return f"{number:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def _number(value):
    """Parse localized number text; missing data remains None."""
    text = _norm(value).replace("%", "").replace(" ", "")
    if _is_missing(text):
        return None
    if "," in text and "." in text:
        text = text.replace(".", "").replace(",", ".") if text.rfind(",") > text.rfind(".") else text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except (TypeError, ValueError):
        return None

def parse_bnp_tables(html_text, page, url):
    """Read quote columns by their headings, even when the change % is missing."""
    import io
    import pandas as pd
    try:
        tables = pd.read_html(io.StringIO(html_text), decimal=",", thousands=".")
    except Exception:
        tables = []
    parsed = []
    for table in tables:
        headers = [_norm(x).lower() for x in table.columns]
        def col(*terms):
            return next((i for i, h in enumerate(headers) if any(t in h for t in terms)), None)
        name_i = col("nome", "name", "underlying", "strumento", "indication on", "indicazione su")
        last_i = col("ultimo prezzo", "last", "ultimo")
        close_i = col("chiusura precedente", "previous close", "close")
        change_i = col("variazione %", "change %", "daily change")
        stamp_i = col("ultimo aggiornamento", "last update", "update time")
        if name_i is None:
            continue
        for values in table.astype(str).values.tolist():
            name = _norm(values[name_i])
            if _is_missing(name) or name.lower() in {"nome", "name"}:
                continue
            last = _display_price(values[last_i]) if last_i is not None else ""
            close = _display_price(values[close_i]) if close_i is not None else ""
            pct_text = _norm(values[change_i]) if change_i is not None else ""
            pct = _number(pct_text)
            if not _is_missing(last) and _number(last) is not None:
                price, field = last, "last_price"
            elif not _is_missing(close) and _number(close) is not None:
                price, field = close, "previous_close"
            else:
                price, field = None, "unavailable"
            stamp = _norm(values[stamp_i]) if stamp_i is not None else ""
            parsed.append({
                "name": name, "page": page, "price_text": price,
                "price_field": field, "change_pct": pct, "source_stamp": stamp,
                "url": url, "raw_row": " | ".join(_norm(v) for v in values),
            })
    return parsed

def collect_bnp_snapshot(timeout=18):
    import requests
    snapshot = {
        "provider": "BNP Paribas public indicative pages",
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "items": {}, "raw_matches": [], "pages_ok": 0, "pages_total": len(BNP_PAGES),
        "errors": [], "page_diagnostics": {},
    }
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
               "Accept": "text/html,application/xhtml+xml"}
    for page, url in BNP_PAGES.items():
        try:
            response = requests.get(url, headers=headers, timeout=timeout)
            response.raise_for_status()
            rows = parse_bnp_tables(response.text, page, url)
            snapshot["pages_ok"] += 1
            snapshot["page_diagnostics"][page] = {
                "http_status": response.status_code, "html_bytes": len(response.content),
                "table_rows": len(rows),
                "priced_rows": sum(1 for r in rows if r.get("price_text") is not None),
                "contains_no_data": "no data" in response.text.lower(),
            }
            for row in rows:
                snapshot["raw_matches"].append(row)
                if row.get("price_text") is not None:
                    existing = snapshot["items"].get(row["name"])
                    if not existing or (existing.get("price_field") != "last_price"
                                       and row.get("price_field") == "last_price"):
                        snapshot["items"][row["name"]] = row
        except Exception as exc:
            snapshot["errors"].append(page + ":" + type(exc).__name__)
            snapshot["page_diagnostics"][page] = {"error": type(exc).__name__}
    return snapshot
