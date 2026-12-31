#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
DOWNLOAD="$HOME/storage/shared/Download"
OUT="$DOWNLOAD/SIMULAZIONARIO_RDX"
BRIDGE="$ROOT/rdx_H1_structure.py"
SOURCE="$ROOT/rdx_m15_structure.py"
RDX="$ROOT/rdx_strategy_pro.py"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$ROOT/BACKUP_NETFLIX_H1_$STAMP"
CREATED=0

rollback() {
    rc=$?
    if [ "$rc" -ne 0 ] && [ "$CREATED" -eq 1 ]; then
        echo
        echo "ERRORE: rollback del modulo-ponte."
        rm -f "$BRIDGE"
        echo "ROLLBACK_OK"
    fi
    exit "$rc"
}
trap rollback EXIT

echo "============================================================"
echo "GENERAZIONE PDF NETFLIX - DISCOVERY H1"
echo "============================================================"

echo "[1/7] PREFLIGHT"

cd "$ROOT"
test -f "$SOURCE" || { echo "Manca $SOURCE"; exit 1; }
test -f "$RDX" || { echo "Manca $RDX"; exit 1; }
test -d "$OUT" || mkdir -p "$OUT"

if [ -e "$BRIDGE" ]; then
    echo "STOP: il modulo-ponte esiste già; non verrà sovrascritto."
    exit 1
fi

CSV="$(find "$OUT" -maxdepth 1 -type f \
    -name 'NFLX_BARRE_H1_*.csv' -printf '%T@ %p\n' |
    sort -nr | head -n 1 | cut -d' ' -f2-)"

test -n "$CSV" && test -f "$CSV" || {
    echo "CSV NETFLIX H1 non trovato."
    exit 1
}

mkdir -p "$BACKUP"
sha256sum "$SOURCE" "$RDX" "$CSV" > "$BACKUP/SHA256_PRE.txt"
cp "$SOURCE" "$BACKUP/rdx_m15_structure.py.original"
cp "$RDX" "$BACKUP/rdx_strategy_pro.py.original"

echo "PREFLIGHT_OK"
echo "CSV: $CSV"
echo "BACKUP: $BACKUP"

echo
echo "[2/7] CREAZIONE MODULO-PONTE H1"

cat > "$BRIDGE" <<'PY'
"""Compatibilità import RDX H1.

La funzione effettiva è definita nel modulo strutturale
e lavora su barre H1 già chiuse.
"""
from rdx_m15_structure import analyze_H1_patterns

__all__ = ["analyze_H1_patterns"]
PY

CREATED=1
sha256sum "$BRIDGE"

echo
echo "[3/7] COMPILAZIONE E IMPORT"

python -m py_compile "$BRIDGE" "$SOURCE" "$RDX"

python - <<'PY'
from rdx_H1_structure import analyze_H1_patterns
import inspect

assert callable(analyze_H1_patterns)
print("IMPORT_H1_OK")
print("FIRMA:", inspect.signature(analyze_H1_patterns))
PY

echo
echo "[4/7] CARICAMENTO CSV ESISTENTE E VALIDAZIONE"

export NFLX_H1_CSV="$CSV"

python - <<'PY'
import os
import pandas as pd

from discovery_h1_validation import validate_frame
from rdx_H1_structure import analyze_H1_patterns

path = os.environ["NFLX_H1_CSV"]

frame = pd.read_csv(path, index_col=0)
frame.index = pd.to_datetime(frame.index, utc=True)
frame.index.name = "Datetime"

frame = validate_frame(frame, "NFLX")
assert len(frame) >= 30, "Storico insufficiente"

structure = analyze_H1_patterns(frame)

assert structure.get("timeframe") == "H1"
assert isinstance(structure.get("patterns"), list)

print("CSV_RIUTILIZZATO_OK")
print("BARRE:", len(frame))
print("PATTERN:", len(structure["patterns"]))
print("SUPPORTI_RESISTENZE:", len(structure.get("support_resistance", [])))
print("TRENDLINE:", len(structure.get("trendlines", [])))
PY

echo
echo "[5/7] GENERAZIONE PDF RDX ORIGINALE"

python - <<'PY'
import os
import hashlib
from pathlib import Path
import pandas as pd

from discovery_h1_validation import validate_frame
import rdx_strategy_pro as rdx

csv_path = Path(os.environ["NFLX_H1_CSV"])
download = Path.home() / "storage/shared/Download"

frame = pd.read_csv(csv_path, index_col=0)
frame.index = pd.to_datetime(frame.index, utc=True)
frame.index.name = "Datetime"
frame = validate_frame(frame, "NFLX")

artifacts = rdx.build_rdx_artifacts(
    "NFLX",
    frame,
    label="NETFLIX",
    download_root=str(download),
    archive=False,
)

pdf_value = artifacts.get("pdf_path")
if not pdf_value:
    raise RuntimeError(
        "Il generatore non ha restituito pdf_path. "
        f"Chiavi disponibili: {list(artifacts.keys())}"
    )

pdf = Path(pdf_value)
if not pdf.is_file():
    raise RuntimeError(f"PDF non trovato: {pdf}")

data = pdf.read_bytes()
if len(data) < 10000 or not data.startswith(b"%PDF-"):
    raise RuntimeError("PDF non valido o incompleto")

digest = hashlib.sha256(data).hexdigest()

print("PDF_NETFLIX_GENERATO_OK")
print("PDF:", pdf)
print("DIMENSIONE:", len(data), "byte")
print("SHA256:", digest)

for key in (
    "txt_path",
    "json_path",
    "manifest_path",
    "fibonacci_chart_path",
):
    value = artifacts.get(key)
    if value:
        print(f"{key.upper()}: {value}")

print("REPORT:")
print(artifacts.get("report", "Non disponibile"))

print("VERIFICA_FIRMA_PDF_OK")
PY

echo
echo "[6/7] VERIFICA FINALE"

python -m py_compile "$BRIDGE" "$RDX"
sha256sum "$BRIDGE" "$SOURCE" "$RDX" "$CSV"

echo
echo "[7/7] COLLAUDO COMPLETATO"
echo "Modulo-ponte conservato: $BRIDGE"
echo "CSV originale conservato: $CSV"
echo "Backup: $BACKUP"
echo "NESSUNA MODIFICA AL MOTORE RDX."
echo "NESSUNA NUOVA ACQUISIZIONE YAHOO."

CREATED=0
trap - EXIT
