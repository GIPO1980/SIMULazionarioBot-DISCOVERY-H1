from pathlib import Path
from datetime import datetime, timezone
import sys
import hashlib
import inspect
import traceback

ROOT = Path.home() / "SIMULAZIONARIO_H1_COLLAUDO"
OUT = Path.home() / "storage/shared/Download"
sys.path.insert(0, str(ROOT))

SYMBOL = "ISP.MI"
LABEL = "Intesa Sanpaolo"
NOW = datetime.now(timezone.utc)

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def extract_frame(value):
    import pandas as pd

    if isinstance(value, pd.DataFrame):
        return value

    if isinstance(value, dict):
        for key in ("frame", "data", "history", "ohlcv"):
            candidate = value.get(key)
            if isinstance(candidate, pd.DataFrame):
                return candidate

    if isinstance(value, (tuple, list)):
        for item in value:
            if isinstance(item, pd.DataFrame):
                return item

    raise TypeError(
        "fetch_H1 non ha restituito un DataFrame riconoscibile. "
        f"Tipo ricevuto: {type(value).__name__}"
    )

def main():
    import pandas as pd
    import yfinance as yf

    from discovery_H1_data import fetch_H1
    from rdx_strategy_pro import analyze_rdx, format_report

    print("SIMULAZIONARIO — DISCOVERY ISP.MI")
    print("Ora UTC:", NOW.isoformat())
    print("Titolo:", LABEL, "| Simbolo:", SYMBOL)
    print("Timeframe: H1")
    print()

    print("1. ACQUISIZIONE YAHOO")
    print("Funzione:", inspect.signature(fetch_H1))

    acquired = fetch_H1(SYMBOL, yf.Ticker, NOW)
    frame = extract_frame(acquired)

    if frame.empty:
        raise RuntimeError("Yahoo non ha restituito barre H1.")

    frame = frame.sort_index()
    print("Barre ricevute:", len(frame))
    print("Prima barra:", frame.index[0])
    print("Ultima barra:", frame.index[-1])

    # Riconoscimento universale delle intestazioni OHLCV Yahoo.
    import re

    required_order = ["Open", "High", "Low", "Close", "Volume"]
    original_columns = list(frame.columns)

    print("Intestazioni originali Yahoo:")
    for i, col in enumerate(original_columns):
        print(f"  COLONNA {i}: {col!r}")

    selected_positions = []

    for canonical in required_order:
        matches = []

        for pos, col in enumerate(original_columns):
            parts = col if isinstance(col, tuple) else (col,)
            normalized = [
                str(part).strip().casefold()
                for part in parts
            ]

            if canonical.casefold() in normalized:
                matches.append((pos, normalized))

        if len(matches) > 1:
            symbol_matches = [
                item for item in matches
                if SYMBOL.casefold() in item[1]
            ]
            if len(symbol_matches) == 1:
                matches = symbol_matches

        if len(matches) != 1:
            raise RuntimeError(
                f"Colonna {canonical}: identificazione non univoca. "
                f"Corrispondenze={matches!r}; "
                f"intestazioni={original_columns!r}"
            )

        selected_positions.append(matches[0][0])

    if len(set(selected_positions)) != 5:
        raise RuntimeError(
            f"Colonne OHLCV non distinte: {selected_positions}"
        )

    # Estrae le cinque colonne per posizione:
    # funziona anche con intestazioni MultiIndex.
    frame = frame.iloc[:, selected_positions].copy()
    frame.columns = required_order

    print("Colonne riconosciute:", list(frame.columns))

    if frame[required_order].isna().any().any():
        raise RuntimeError("Rilevati valori OHLCV mancanti.")

    print("Controllo OHLCV: OK")
    print()

    print("2. ANALISI RDX H1")
    print("Funzione:", inspect.signature(analyze_rdx))

    result = analyze_rdx(SYMBOL, frame, LABEL, NOW)

    if result is None:
        raise RuntimeError("analyze_rdx ha restituito None.")

    print("Analisi completata.")
    print()

    print("3. FORMATTAZIONE DEL RAPPORTO")
    report = format_report(result)

    if not isinstance(report, str):
        report = str(report)

    if not report.strip():
        raise RuntimeError("Il rapporto prodotto è vuoto.")

    OUT.mkdir(parents=True, exist_ok=True)
    stamp = NOW.strftime("%Y%m%d_%H%M%S")
    report_path = OUT / f"ISP_MI_DISCOVERY_H1_{stamp}.txt"

    header = (
        "SIMULAZIONARIO — DISCOVERY H1\n"
        f"Titolo: {LABEL} ({SYMBOL})\n"
        f"Acquisizione UTC: {NOW.isoformat()}\n"
        f"Barre H1: {len(frame)}\n"
        f"Prima barra: {frame.index[0]}\n"
        f"Ultima barra: {frame.index[-1]}\n"
        f"SHA256 discovery_H1_data.py: "
        f"{sha256(ROOT / 'discovery_H1_data.py')}\n"
        f"SHA256 rdx_strategy_pro.py: "
        f"{sha256(ROOT / 'rdx_strategy_pro.py')}\n"
        + "=" * 65 + "\n\n"
    )

    report_path.write_text(header + report, encoding="utf-8")

    print("4. RISULTATO")
    print("=" * 65)
    print(report)
    print("=" * 65)
    print("FILE:", report_path)
    print("DIMENSIONE:", report_path.stat().st_size, "byte")
    print("SHA256:", sha256(report_path))
    print("DISCOVERY_ISP_MI=OK")

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\nDISCOVERY_ISP_MI=ERRORE")
        traceback.print_exc()
        sys.exit(1)
