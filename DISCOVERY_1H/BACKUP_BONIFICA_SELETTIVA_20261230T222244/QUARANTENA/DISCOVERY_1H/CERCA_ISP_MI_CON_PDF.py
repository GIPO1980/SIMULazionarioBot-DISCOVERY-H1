from pathlib import Path
from datetime import datetime, timezone
import sys
import hashlib
import traceback
import json

ROOT = Path.home() / "SIMULAZIONARIO_H1_COLLAUDO"
OUT = Path.home() / "storage/shared/Download"

sys.path.insert(0, str(ROOT))

import pandas as pd
import yfinance as yf

from discovery_H1_data import fetch_H1
import telegram_discovery as td

SYMBOL = "ISP.MI"
LABEL = "Intesa Sanpaolo"
NOW = datetime.now(timezone.utc)

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def describe(value, level=0):
    prefix = "  " * level

    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, (dict, list, tuple)):
                print(f"{prefix}{key}:")
                describe(item, level + 1)
            else:
                print(f"{prefix}{key}: {item!r}")
    elif isinstance(value, (list, tuple)):
        for item in value:
            describe(item, level + 1)
    else:
        print(prefix + repr(value))

print("=" * 65)
print("SIMULAZIONARIO — /CERCA ISP.MI")
print("Generazione PDF e grafici RDX")
print("Ora UTC:", NOW.isoformat())
print("Timeframe: H1")
print("Destinazione:", OUT)
print("Archivio persistente: DISATTIVATO")
print("=" * 65)

before = {
    p.resolve()
    for p in OUT.rglob("*")
    if p.is_file()
}

try:
    print("\n1. ACQUISIZIONE YAHOO")
    frame = fetch_H1(SYMBOL, yf.Ticker, NOW)

    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise RuntimeError("Discovery non ha restituito barre H1.")

    print("Barre ricevute:", len(frame))
    print("Prima barra:", frame.index[0])
    print("Ultima barra:", frame.index[-1])
    print("Intestazioni originali:", list(frame.columns))

    print("\n2. CONTROLLO OHLCV")
    expected = {"open", "high", "low", "close", "volume"}
    actual = {str(c).strip().casefold() for c in frame.columns}

    if not expected.issubset(actual):
        raise RuntimeError(
            f"Colonne OHLCV mancanti: {expected - actual}"
        )

    if frame[list(expected)].isna().any().any():
        raise RuntimeError("Valori OHLCV mancanti.")

    print("OHLCV: OK")
    print("Dati originali Discovery conservati.")

    print("\n3. GENERAZIONE UFFICIALE DEGLI ARTEFATTI")
    print("Percorso: telegram_discovery.analyze")
    print("Archivio campione: disattivato")

    result = td.analyze(
        SYMBOL,
        frame,
        LABEL,
        download_root=OUT,
        archive=False
    )

    print("\n4. RISULTATO DEL GENERATORE")
    print("Tipo restituito:", type(result).__name__)
    describe(result)

    after = [
        p for p in OUT.rglob("*")
        if p.is_file() and p.resolve() not in before
    ]

    print("\n5. FILE NUOVI PRODOTTI")
    if not after:
        print("ATTENZIONE: nessun file nuovo rilevato.")
    else:
        for p in sorted(after):
            print("\nFILE:", p)
            print("DIMENSIONE:", p.stat().st_size, "byte")
            print("SHA256:", sha256(p))

    pdfs = [p for p in after if p.suffix.lower() == ".pdf"]
    pngs = [p for p in after if p.suffix.lower() == ".png"]

    print("\n6. ESITO")
    print("PDF_GENERATI:", len(pdfs))
    print("GRAFICI_PNG_GENERATI:", len(pngs))

    if not pdfs:
        raise RuntimeError(
            "Il generatore non ha prodotto un PDF nuovo. "
            "Controllare il risultato e i file elencati."
        )

    print("CERCA_ISP_MI_PDF=OK")

except Exception:
    print("\nCERCA_ISP_MI_PDF=ERRORE")
    traceback.print_exc()
    raise

print("\nBOT_NON_AVVIATO")
print("WEBHOOK_NON_AVVIATO")
print("RENDER_NON_CONTATTATO")
print("ARCHIVIO_PERSISTENTE_NON_MODIFICATO")
