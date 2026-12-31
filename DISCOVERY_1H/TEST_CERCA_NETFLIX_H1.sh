#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
DOWNLOAD="$HOME/storage/shared/Download"
OUT="$DOWNLOAD/SIMULAZIONARIO_RDX"

cd "$ROOT" || exit 1

echo "======================================================"
echo " /CERCA NETFLIX - DISCOVERY H1 - RDX - PDF"
echo "======================================================"
echo "Progetto: DISCOVERY_1H"
echo "Ticker: NFLX"
echo "Timeframe: H1"
echo "Output: $OUT"
echo

# PREFLIGHT
for f in \
    discovery_h1_data.py \
    discovery_h1_validation.py \
    numeric_format_H1.py \
    rdx_strategy_pro.py
do
    [[ -s "$ROOT/$f" ]] || {
        echo "ERRORE PREFLIGHT: $f assente o vuoto"
        exit 1
    }
done

[[ -d "$ROOT/assets" ]] || {
    echo "ERRORE: cartella assets assente"
    exit 1
}

for f in \
    SIMULAZIONARIO_LOGO_COMPLETO.png \
    SIMULAZIONARIO_LOGO_SMART.png
do
    [[ -s "$ROOT/assets/$f" ]] || {
        echo "ERRORE: logo mancante: $f"
        exit 1
    }
done

mkdir -p "$OUT"

echo "PREFLIGHT_OK"
echo

python - <<'PY'
import os
import sys
import hashlib
import inspect
import traceback
import py_compile
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path.home() / "DISCOVERY_1H"
DOWNLOAD = Path.home() / "storage/shared/Download"
OUT = DOWNLOAD / "SIMULAZIONARIO_RDX"

os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

try:
    import discovery_h1_data as discovery
    import discovery_h1_validation as validation
    import numeric_format_H1
    import rdx_strategy_pro as rdx

    print("[1/6] IMPORT MODULI OK")

    # Verifica firme reali prima di avviare Yahoo.
    fetch_sig = inspect.signature(discovery.fetch_h1)
    validate_sig = inspect.signature(validation.validate_frame)
    original = getattr(
        rdx, "_rdx_build_rdx_artifacts_original", None
    )

    if original is None:
        raise RuntimeError(
            "Generatore PDF originale non trovato"
        )

    original_sig = inspect.signature(original)

    print("FETCH:", fetch_sig)
    print("VALIDATE:", validate_sig)
    print("PDF ORIGINALE:", original_sig)

    original_sig.bind(
        "NFLX",
        object(),
        label="NETFLIX",
        download_root=str(DOWNLOAD),
        archive=False,
    )

    for name in (
        "discovery_h1_data.py",
        "discovery_h1_validation.py",
        "numeric_format_H1.py",
        "rdx_strategy_pro.py",
    ):
        py_compile.compile(name, doraise=True)

    print("PY_COMPILE_OK")

    # UNICA ACQUISIZIONE
    print("\n[2/6] ACQUISIZIONE YAHOO H1 NFLX")
    frame = discovery.fetch_h1("NFLX")

    if frame is None or frame.empty:
        raise RuntimeError("Yahoo non ha restituito barre NFLX")

    print("FETCH_H1_OK")
    print("BARRE RICEVUTE:", len(frame))
    print("PRIMA BARRA:", frame.index.min())
    print("ULTIMA BARRA:", frame.index.max())

    # VALIDAZIONE ESPLICITA
    print("\n[3/6] VALIDAZIONE OHLCV H1")
    frame = validation.validate_frame(frame, "NFLX")

    if frame.empty:
        raise RuntimeError("DataFrame H1 vuoto dopo validazione")

    if frame.index.tz is None:
        raise RuntimeError("Indice H1 privo di timezone")

    if frame.index.has_duplicates:
        raise RuntimeError("Timestamp H1 duplicati")

    print("VALIDAZIONE_H1_OK")
    print("BARRE VALIDE:", len(frame))
    print("COLONNE:", list(frame.columns))

    # SALVATAGGIO CAMPIONE: nessuna nuova acquisizione
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    csv_path = OUT / f"NFLX_BARRE_H1_{stamp}.csv"

    frame.to_csv(csv_path, index=True)

    if not csv_path.is_file() or csv_path.stat().st_size == 0:
        raise RuntimeError("Salvataggio CSV H1 non riuscito")

    print("\nCSV H1 CONSERVATO:", csv_path)
    print("CSV SHA256:", sha256(csv_path))

    # ANALISI RDX E GENERAZIONE PDF
    # Il generatore originale esegue la propria analisi sul frame.
    # Non passiamo un risultato precalcolato al posto del DataFrame.
    print("\n[4/6] AVVIO GENERATORE RDX ORIGINALE")
    artifacts = rdx.build_rdx_artifacts(
        "NFLX",
        frame,
        label="NETFLIX",
        download_root=str(DOWNLOAD),
        archive=False,
    )

    if not isinstance(artifacts, dict):
        raise RuntimeError("Il generatore non ha restituito un dizionario")

    print("RDX_BUILD_OK")
    print("CHIAVI ARTIFACT:", list(artifacts.keys()))

    # VERIFICA RISULTATO ANALITICO
    result = artifacts.get("result")

    if not isinstance(result, dict):
        raise RuntimeError("Risultato RDX assente negli artifact")

    print("\n[5/6] RISULTATO ANALISI NETFLIX H1")
    for key in (
        "symbol",
        "timeframe",
        "bars_closed",
        "first_bar_utc",
        "last_bar_open_utc",
        "last_close",
        "direction",
        "bullish_pairs",
        "bearish_pairs",
        "rsi14",
        "macd",
        "macd_signal",
        "atr14",
    ):
        print(f"{key}: {result.get(key)}")

    print("VOLUME INTELLIGENCE:",
          "PRESENTE" if result.get("volume_intelligence") is not None
          else "ASSENTE")

    print("FIBONACCI:",
          result.get("fibonacci", {}).get("status"))

    # VERIFICA PDF REALE
    pdf_value = artifacts.get("pdf_path")

    if not pdf_value:
        raise RuntimeError("Il generatore non ha restituito pdf_path")

    pdf_path = Path(pdf_value)

    if not pdf_path.is_file():
        raise RuntimeError(f"PDF non trovato: {pdf_path}")

    if pdf_path.stat().st_size < 10000:
        raise RuntimeError("PDF troppo piccolo: possibile generazione incompleta")

    with pdf_path.open("rb") as f:
        if f.read(5) != b"%PDF-":
            raise RuntimeError("Firma PDF non valida")

    digest = sha256(pdf_path)

    print("\nPDF GENERATO E VERIFICATO")
    print("PERCORSO:", pdf_path)
    print("DIMENSIONE:", pdf_path.stat().st_size, "byte")
    print("SHA256:", digest)

    # Verifica TXT, JSON e manifest, se restituiti.
    for key in ("txt_path", "json_path", "manifest_path"):
        value = artifacts.get(key)
        if value:
            p = Path(value)
            if p.is_file():
                print(key.upper() + ":", p, p.stat().st_size, "byte")

    print("\n[6/6] COLLAUDO COMPLETATO")
    print("TICKER: NETFLIX (NFLX)")
    print("TIMEFRAME: H1")
    print("ACQUISIZIONI YAHOO: 1")
    print("MOTORE RDX: ORIGINALE")
    print("PDF: VERIFICATO")
    print("CSV H1: CONSERVATO")
    print("SORGENTI MODIFICATI: 0")
    print("======================================================")

except Exception as exc:
    print("\nCOLLAUDO NON COMPLETATO")
    print("ERRORE:", repr(exc))
    traceback.print_exc()
    sys.exit(1)
PY
