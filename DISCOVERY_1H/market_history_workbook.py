"""Build a structured daily Excel workbook from append-only market archives.

The workbook contains a separate worksheet for every observation date, plus
catalogue, PREMIUM list, source coverage, commodity KID expiry and normalized
history sheets. Missing data stays missing; no price or candle is synthesized.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime
from statistics import median
from pathlib import Path

import yaml
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parent
MASTER = ROOT / "data" / "equity_master.csv"
PREMIUM = ROOT / "data" / "premium_underlyings.csv"
PRICE_HISTORY = ROOT / "data" / "equity_price_history.jsonl"
MARKET_HISTORY = ROOT / "data" / "market_observations.jsonl"
KID_AUDIT = ROOT / "data" / "commodity_kid_audit.jsonl"
YEAR_ZERO = ROOT / "data" / "equity_year_zero.json"
COMMODITY_CONFIG = ROOT / "config" / "commodities_premium.yaml"
DEFAULT_OUTPUT = ROOT / "reports" / "simulazionario_storico_mercati.xlsx"

YELLOW = PatternFill("solid", fgColor="FFF2CC")
HEADER = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True)
BOLD = Font(bold=True)

INDEX_CHARACTERS = {
    "FTSEMIB": "GIPO",
    "ITMC": "ErMao Vontry",
    "SPX": "IVO",
    "DJI": "Fernan Dalio",
    "IXIC": "Stefan Inho",
    "DAX": "Elena Aruttob",
    "STOXX50E": "George Colombo",
}


def _read_csv(path):
    path = Path(path)
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            records.append(json.loads(line))
        except (json.JSONDecodeError, TypeError):
            continue
    return records


def _iso_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        raw = str(value)[:10]
        try:
            return datetime.strptime(raw, "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None


def _normalise_history(price_records, market_records, master_by_ticker, year_zero=None):
    rows = []
    for item in price_records:
        ticker = str(item.get("ticker") or "").upper()
        master = master_by_ticker.get(ticker, {})
        observed = item.get("quote_time") or item.get("observed_at") or item.get("quote_date")
        captured = item.get("captured_at")
        rows.append({
            "data_date": _iso_date(observed) or _iso_date(captured),
            "record_type": "PRICE",
            "ticker": ticker,
            "name": master.get("company") or item.get("name") or ticker,
            "isin": item.get("isin") or master.get("isin"),
            "market": master.get("exchange") or item.get("exchange"),
            "currency": item.get("currency") or master.get("currency"),
            "interval": item.get("interval") or item.get("quote_kind"),
            "open": item.get("open"),
            "high": item.get("high"),
            "low": item.get("low"),
            "price": item.get("price"),
            "volume": item.get("volume"),
            "change_pct": item.get("change_pct"),
            "source": item.get("source") or item.get("quote_source"),
            "observed_at": observed,
            "captured_at": captured,
            "quality": "OBSERVED",
        })

    for record in market_records:
        captured = record.get("captured_at")
        for item in record.get("observations") or []:
            observed = item.get("source_timestamp") or record.get("context_asof") or captured
            rows.append({
                "data_date": _iso_date(observed) or _iso_date(captured),
                "record_type": "MARKET_CONTEXT",
                "ticker": item.get("symbol"),
                "name": item.get("name"),
                "isin": None,
                "market": item.get("group"),
                "currency": None,
                "interval": "daily_context",
                "open": None,
                "high": None,
                "low": None,
                "price": None,
                "volume": None,
                "change_pct": item.get("observed_change_pct"),
                "source": item.get("source"),
                "observed_at": observed,
                "captured_at": captured,
                "quality": "SOURCE_CONTEXT_ONLY",
            })

    if year_zero:
        baseline_date = year_zero.get("baseline_date")
        for item in year_zero.get("observations") or []:
            ticker = str(item.get("ticker") or "").upper()
            master = master_by_ticker.get(ticker, {})
            observed = item.get("quote_date") or baseline_date
            rows.append({
                "data_date": _iso_date(observed),
                "record_type": "YEAR_ZERO",
                "ticker": ticker,
                "name": item.get("name") or master.get("company") or ticker,
                "isin": item.get("isin") or master.get("isin"),
                "market": master.get("exchange"),
                "currency": item.get("currency") or master.get("currency"),
                "interval": "baseline_daily",
                "open": None,
                "high": None,
                "low": None,
                "price": item.get("price"),
                "volume": None,
                "change_pct": item.get("change_pct"),
                "source": item.get("source") or "YEAR_ZERO",
                "observed_at": observed,
                "captured_at": baseline_date,
                "quality": item.get("status") or "BASELINE",
            })

    return sorted(
        (row for row in rows if row.get("data_date")),
        key=lambda row: (row["data_date"], str(row.get("ticker") or ""), str(row.get("interval") or "")),
    )


def _latest_kid_audits(records):
    latest = {}
    for record in records:
        key = record.get("instrument_key")
        if not key:
            continue
        if key not in latest or str(record.get("checked_at") or "") > str(latest[key].get("checked_at") or ""):
            latest[key] = record
    return latest


def _style_sheet(ws, header_row=1):
    ws.freeze_panes = f"A{header_row + 1}"
    if ws.max_row >= header_row and ws.max_column:
        ws.auto_filter.ref = ws.dimensions
    for cell in ws[header_row]:
        cell.fill = HEADER
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    for col in range(1, ws.max_column + 1):
        values = [str(ws.cell(row, col).value or "") for row in range(1, min(ws.max_row, 250) + 1)]
        width = min(max(max((len(v) for v in values), default=10) + 2, 12), 42)
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.row_dimensions[header_row].height = 30


def _add_table_sheet(wb, title, headers, rows, highlight=None):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for row in rows:
        ws.append([row.get(header) for header in headers])
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str) and cell.value.startswith(("https://", "http://")):
                cell.hyperlink = cell.value
                cell.style = "Hyperlink"
        if highlight and highlight(row):
            for cell in ws[ws.max_row]:
                cell.fill = YELLOW
    _style_sheet(ws)
    return ws


def _commodity_rows(config, kid_latest):
    rows = []
    for key, instrument in (config.get("instruments") or {}).items():
        audit = kid_latest.get(key, {})
        rows.append({
            "strumento": instrument.get("display_name"),
            "ISIN_certificato": instrument.get("isin"),
            "stato_KID": audit.get("status") or instrument.get("kid_status") or "NOT_RETRIEVED",
            "ultimo_giorno_negoziazione_certificato": instrument.get("last_trading_day"),
            "data_ultimo_giorno_KID": audit.get("kid_last_trading_day"),
            "data_ultimo_giorno_Vorvel": audit.get("vorvel_last_trading_day") or instrument.get("last_trading_day"),
            "fonte_data_fine_negoziazioni": instrument.get("last_trading_day_source"),
            "KID_verificato_il": audit.get("checked_at") or instrument.get("kid_checked_at"),
            "hash_KID": audit.get("kid_sha256") or instrument.get("kid_sha256"),
            "URL_KID": instrument.get("kid_pdf_url"),
            "URL_condizioni_definitive": instrument.get("final_terms_url"),
            "URL_Vorvel": instrument.get("vorvel_product_url"),
            "URL_ricerca_Fineco": instrument.get("kid_search_url"),
            "URL_snapshot_Fineco": instrument.get("fineco_snapshot_url"),
            "contratto_future_identificato_Vorvel": (instrument.get("candidate_future") or {}).get("contract_code"),
            "root_future": (instrument.get("candidate_future") or {}).get("root_symbol"),
            "stato_mapping": "VORVEL_VERIFIED_KID_CROSSCHECK_PENDING" if (instrument.get("candidate_future") or {}).get("contract_mapping_verified") else "NOT_VERIFIED",
            "stato_prodotto_Vorvel": audit.get("vorvel_status"),
            "mapping_contratto_confermato_nel_controllo": audit.get("contract_mapping_match"),
            "raccolta_PREMIUM": "BLOCCATA" if instrument.get("status") == "BLOCKED" or not config.get("collection_enabled") else "DA RIVALUTARE",
            "note": instrument.get("block_reason"),
        })
    return rows


def build_workbook(
    output_path=DEFAULT_OUTPUT,
    master_path=MASTER,
    premium_path=PREMIUM,
    price_history_path=PRICE_HISTORY,
    market_history_path=MARKET_HISTORY,
    kid_audit_path=KID_AUDIT,
    commodity_config_path=COMMODITY_CONFIG,
    year_zero_path=YEAR_ZERO,
):
    master_rows = _read_csv(master_path)
    premium_rows = _read_csv(premium_path)
    master_by_ticker = {str(row.get("ticker") or "").upper(): row for row in master_rows}
    premium_tickers = {str(row.get("master_ticker") or "").upper() for row in premium_rows if row.get("master_ticker")}
    price_records = _read_jsonl(price_history_path)
    market_records = _read_jsonl(market_history_path)
    kid_records = _read_jsonl(kid_audit_path)
    kid_latest = _latest_kid_audits(kid_records)
    try:
        commodity_config = yaml.safe_load(Path(commodity_config_path).read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        commodity_config = {}

    try:
        year_zero = json.loads(Path(year_zero_path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        year_zero = None
    history_rows = _normalise_history(price_records, market_records, master_by_ticker, year_zero)
    latest_price = {}
    for item in price_records:
        ticker = str(item.get("ticker") or "").upper()
        if ticker:
            latest_price[ticker] = item

    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = "SIMULazionario — storico mercati"
    wb.properties.subject = "Catalogo strumenti, storico prezzi, fonti e scadenze KID"
    wb.properties.creator = "SIMULazionario"

    catalogue = []
    for item in master_rows:
        ticker = str(item.get("ticker") or "").upper()
        quote = latest_price.get(ticker, {})
        catalogue.append({
            "ticker": ticker,
            "nome": item.get("company"),
            "ISIN_sottostante": item.get("isin"),
            "mercato": item.get("exchange"),
            "universo": item.get("universe"),
            "valuta": item.get("currency"),
            "personaggio_indice": INDEX_CHARACTERS.get(ticker),
            "PREMIUM": "SI" if ticker in premium_tickers else "NO",
            "fonte_ultima_osservazione": quote.get("source"),
            "intervallo_ultima_osservazione": quote.get("interval"),
            "timestamp_ultima_osservazione": quote.get("quote_time") or quote.get("captured_at"),
            "stato": "PRESENTE" if quote else "IN ATTESA DI NUOVI DATI",
        })
    if year_zero:
        baseline_rows = []
        for item in year_zero.get("observations") or []:
            baseline_rows.append({
                "baseline_date": year_zero.get("baseline_date"),
                "quote_session_date": year_zero.get("quote_session_date"),
                "ticker": item.get("ticker"),
                "name": item.get("name"),
                "isin": item.get("isin"),
                "price": item.get("price"),
                "currency": item.get("currency"),
                "quote_date": item.get("quote_date"),
                "source": item.get("source"),
                "quote_kind": item.get("quote_kind"),
                "change_pct": item.get("change_pct"),
                "status": item.get("status"),
                "data_symbol": item.get("data_symbol"),
            })
        _add_table_sheet(
            wb, "Year_Zero",
            ["baseline_date", "quote_session_date", "ticker", "name", "isin", "price", "currency", "quote_date", "source", "quote_kind", "change_pct", "status", "data_symbol"],
            baseline_rows,
        )

    _add_table_sheet(
        wb, "Catalogo",
        ["ticker", "nome", "ISIN_sottostante", "mercato", "universo", "valuta", "personaggio_indice", "PREMIUM", "fonte_ultima_osservazione", "intervallo_ultima_osservazione", "timestamp_ultima_osservazione", "stato"],
        catalogue,
        highlight=lambda row: row["PREMIUM"] == "SI",
    )

    premium_output = []
    for item in premium_rows:
        ticker = str(item.get("master_ticker") or "").upper()
        master = master_by_ticker.get(ticker, {})
        premium_output.append({
            "sottostante_PREMIUM": item.get("premium_name"),
            "mercato": item.get("market"),
            "ticker_catalogo": ticker or None,
            "ISIN_sottostante": master.get("isin") or item.get("underlying_isin") or None,
            "ISIN_certificato_Vorvel_Fineco_FIXLEV": item.get("certificate_isin") or None,
            "stato_riconciliazione": item.get("reconciliation_status") or "PENDING_SOURCE_RECONCILIATION",
            "fonte_ISIN_sottostante": item.get("isin_source") or ("equity_master.csv" if master.get("isin") else "DA VERIFICARE"),
            "URL_fonte_ISIN": item.get("isin_source_url") or None,
        })
    _add_table_sheet(
        wb, "Premium",
        ["sottostante_PREMIUM", "mercato", "ticker_catalogo", "ISIN_sottostante", "ISIN_certificato_Vorvel_Fineco_FIXLEV", "stato_riconciliazione", "fonte_ISIN_sottostante", "URL_fonte_ISIN"],
        premium_output,
        highlight=lambda row: True,
    )

    expiry_rows = _commodity_rows(commodity_config, kid_latest)
    _add_table_sheet(
        wb, "Scadenze_KID",
        ["strumento", "ISIN_certificato", "stato_KID", "ultimo_giorno_negoziazione_certificato", "data_ultimo_giorno_KID", "data_ultimo_giorno_Vorvel", "fonte_data_fine_negoziazioni", "KID_verificato_il", "hash_KID", "URL_KID", "URL_condizioni_definitive", "URL_Vorvel", "URL_ricerca_Fineco", "URL_snapshot_Fineco", "contratto_future_identificato_Vorvel", "root_future", "stato_mapping", "stato_prodotto_Vorvel", "mapping_contratto_confermato_nel_controllo", "raccolta_PREMIUM", "note"],
        expiry_rows,
    )

    _add_table_sheet(
        wb, "Storico",
        ["data_date", "record_type", "ticker", "name", "isin", "market", "currency", "interval", "open", "high", "low", "price", "volume", "change_pct", "source", "observed_at", "captured_at", "quality"],
        history_rows,
    )

    coverage_groups = defaultdict(list)
    for row in history_rows:
        coverage_groups[(row.get("ticker"), row.get("interval"), row.get("source"))].append(row)
    coverage_rows = []
    for (ticker, interval, source), items in sorted(coverage_groups.items(), key=lambda pair: tuple(str(v or "") for v in pair[0])):
        raw_times = [item.get("observed_at") or item.get("captured_at") for item in items]
        parsed_times = []
        for raw in raw_times:
            try:
                parsed_times.append(datetime.fromisoformat(str(raw).replace("Z", "+00:00")))
            except (TypeError, ValueError):
                continue
        parsed_times.sort()
        gaps = [
            (parsed_times[i] - parsed_times[i - 1]).total_seconds() / 60
            for i in range(1, len(parsed_times))
        ]
        cadence = round(median(gaps), 2) if gaps else None
        max_gap = round(max(gaps), 2) if gaps else None
        gaps_over_10m = sum(gap > 10 for gap in gaps)
        if interval == "5m":
            status = "GAP_5M_RILEVATO" if gaps_over_10m else ("OK" if len(parsed_times) > 1 else "DATI_INSUFFICIENTI")
        elif interval == "30m":
            status = "GRANULARITA_30M"
        elif interval in {"daily_context", "baseline_daily", "1d"}:
            status = "CONTESTO_DAILY"
        else:
            status = "INTERVALLO_DA_VALUTARE"
        coverage_rows.append({
            "ticker": ticker,
            "intervallo": interval,
            "fonte": source,
            "osservazioni": len(items),
            "prima_osservazione": min((str(value) for value in raw_times if value), default=None),
            "ultima_osservazione": max((str(value) for value in raw_times if value), default=None),
            "cadenza_mediana_minuti": cadence,
            "gap_massimo_minuti": max_gap,
            "intervalli_oltre_10m": gaps_over_10m,
            "stato_copertura": status,
            "qualita": "DATI OSSERVATI; nessuna interpolazione",
        })
    _add_table_sheet(
        wb, "Copertura",
        ["ticker", "intervallo", "fonte", "osservazioni", "prima_osservazione", "ultima_osservazione", "cadenza_mediana_minuti", "gap_massimo_minuti", "intervalli_oltre_10m", "stato_copertura", "qualita"],
        coverage_rows,
    )

    daily = defaultdict(list)
    for row in history_rows:
        daily[row["data_date"]].append(row)
    index_rows = []
    daily_headers = ["ticker", "name", "isin", "market", "currency", "interval", "open", "high", "low", "price", "volume", "change_pct", "source", "observed_at", "captured_at", "record_type", "quality"]
    for day, rows in sorted(daily.items()):
        sheet_name = "G_" + day.replace("-", "")
        _add_table_sheet(wb, sheet_name, daily_headers, rows)
        index_rows.append({
            "data": day,
            "foglio": sheet_name,
            "osservazioni": len(rows),
            "strumenti_distinti": len({row.get("ticker") for row in rows if row.get("ticker")}),
            "fonti_distinte": len({row.get("source") for row in rows if row.get("source")}),
        })
    _add_table_sheet(wb, "Indice_giorni", ["data", "foglio", "osservazioni", "strumenti_distinti", "fonti_distinte"], index_rows)

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)
    return output


if __name__ == "__main__":
    path = build_workbook()
    print(f"Workbook creato: {path}")
