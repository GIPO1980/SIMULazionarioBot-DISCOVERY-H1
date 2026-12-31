from pathlib import Path
from datetime import datetime, timezone
import sys
import hashlib
import inspect
import json
import traceback
import pandas as pd
import yfinance as yf

ROOT = Path.home() / "SIMULAZIONARIO_H1_COLLAUDO"
OUT = Path.home() / "storage/shared/Download"
sys.path.insert(0, str(ROOT))

from discovery_H1_data import fetch_h1

SYMBOLS = {
    "ISP.MI": "Intesa Sanpaolo",
    "NFLX": "Netflix",
    "BABA": "Alibaba",
}

NOW = datetime.now(timezone.utc)
STAMP = NOW.strftime("%Y%m%dT%H%M%S")
REPORT = OUT / f"CONFRONTO_HEADER_ISP_NFLX_BABA_{STAMP}.txt"

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

lines = []

def log(value=""):
    value = str(value)
    print(value)
    lines.append(value)

log("CONFRONTO DISCOVERY H1 — ISP.MI / NFLX / BABA")
log("Ora UTC: " + NOW.isoformat())
log("Funzione: " + str(inspect.signature(fetch_h1)))
log("Modulo: " + str(inspect.getsourcefile(fetch_h1)))
log()

for symbol, label in SYMBOLS.items():
    log("=" * 65)
    log(f"{label} — {symbol}")

    try:
        frame = fetch_h1(symbol, yf.Ticker, NOW)

        if not isinstance(frame, pd.DataFrame):
            raise TypeError(
                f"Tipo restituito inatteso: {type(frame)!r}"
            )

        log("Tipo: " + repr(type(frame)))
        log("MultiIndex: " + str(isinstance(
            frame.columns, pd.MultiIndex
        )))
        log("Barre: " + str(len(frame)))

        if frame.empty:
            log("RISULTATO: DATAFRAME VUOTO")
            continue

        log("Prima barra: " + str(frame.index[0]))
        log("Ultima barra: " + str(frame.index[-1]))
        log("Numero colonne: " + str(len(frame.columns)))

        for i, col in enumerate(frame.columns):
            log(f"COLONNA {i}: {col!r}")

        normalized = {}
        for i, col in enumerate(frame.columns):
            parts = col if isinstance(col, tuple) else (col,)
            for part in parts:
                key = str(part).strip().casefold()
                if key in {"open", "high", "low", "close", "volume"}:
                    normalized.setdefault(key, []).append(i)

        log("MAPPATURA OHLCV:")
        for name in ("open", "high", "low", "close", "volume"):
            positions = normalized.get(name, [])
            log(f"  {name}: posizioni={positions}")

        duplicates = [
            str(k) for k, positions in normalized.items()
            if len(positions) > 1
        ]
        log("Duplicati OHLCV: " + repr(duplicates))

        missing = [
            name for name in ("open", "high", "low", "close", "volume")
            if not normalized.get(name)
        ]
        log("Campi mancanti: " + repr(missing))
        log("ESITO: " + (
            "OHLCV RICONOSCIBILE"
            if not missing and not duplicates
            else "RICHIEDE ANALISI"
        ))

    except Exception as exc:
        log("ERRORE: " + repr(exc))
        log(traceback.format_exc())

    log()

module_path = Path(inspect.getsourcefile(fetch_h1))
log("=" * 65)
log("SHA256 discovery_H1_data.py: " + sha256(module_path))
log("SHA256 yfinance.py: " + sha256(Path(yf.__file__)))
log("REPORT: " + str(REPORT))

REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")

log("SHA256 REPORT: " + sha256(REPORT))
log("CONFRONTO_COMPLETATO")
