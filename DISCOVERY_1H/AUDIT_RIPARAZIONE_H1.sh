#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
cd "$ROOT" || exit 1

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
LOG="$ROOT/AUDIT_H1_QTEX_$STAMP.log"
BACKUP="$ROOT/BACKUP_H1_$STAMP"

FILES=(
  "discovery_h1_data.py"
  "tests/test_discovery_h1_data.py"
)

exec > >(tee -a "$LOG") 2>&1

echo "=================================================="
echo " DISCOVERY_1H - AUDIT E COLLAUDO QTEX"
echo "=================================================="
echo "Data UTC: $STAMP"
echo "Root: $ROOT"

fail() {
  echo "ERRORE: $*" >&2
  exit 1
}

echo
echo "FASE 1 - PREFLIGHT"

[[ -d "$ROOT" ]] || fail "Directory progetto assente."
[[ -f discovery_h1_data.py ]] || fail "Modulo H1 assente."
[[ -f tests/test_discovery_h1_data.py ]] || fail "Test H1 assenti."
[[ -f rdx_strategy_pro.py ]] || echo "ATTENZIONE: motore RDX non trovato."
command -v python >/dev/null || fail "Python non disponibile."
python -c 'import sys; print(sys.version)'
python -c 'import pandas, yfinance; print("PANDAS",pandas.__version__); print("YFINANCE",yfinance.__version__)' \
  || fail "Dipendenze H1 mancanti."
python -c 'import pytest; print("PYTEST",pytest.__version__)' \
  || fail "pytest non disponibile."

echo
echo "FASE 2 - LETTURA E VERIFICA FILE"

for f in "${FILES[@]}"; do
  echo "----- $f -----"
  sed -n '1,260p' "$f"
  echo "SHA256:"
  sha256sum "$f"
done

echo
echo "FASE 3 - IMPORT E COMPILAZIONE"

python -m py_compile \
  discovery_h1_data.py \
  tests/test_discovery_h1_data.py \
  || fail "Compilazione fallita."

python - <<'PY'
import discovery_h1_data as h

print("IMPORT_H1_OK")
print("H1_INTERVAL:", h.H1_INTERVAL)
print("FETCH_H1:", callable(h.fetch_h1))

if h.H1_INTERVAL != "1h":
    raise SystemExit("INTERVALLO_H1_NON_VALIDO")

if not callable(h.fetch_h1):
    raise SystemExit("FETCH_H1_NON_DISPONIBILE")
PY

echo
echo "FASE 4 - TEST AUTOMATICI H1"

python -m pytest -q tests/test_discovery_h1_data.py \
  || fail "Test automatici H1 falliti."

echo
echo "FASE 5 - ACQUISIZIONE REALE QTEX"
echo "Nessuna modifica ai file del progetto."

python - <<'PY'
import json
import pandas as pd
from datetime import datetime, timezone
from discovery_h1_data import fetch_h1

print("Avvio fetch_h1('QTEX')...")
frame = fetch_h1("QTEX")

if not isinstance(frame, pd.DataFrame):
    raise SystemExit("RISULTATO_NON_DATAFRAME")

if frame.empty:
    raise SystemExit("QTEX_SENZA_BARRE")

print("\nRISULTATO QTEX")
print("RIGHE:", len(frame))
print("COLONNE:", list(frame.columns))
print("INDICE_TIPO:", type(frame.index).__name__)
print("PRIMA_BARRA:", frame.index.min())
print("ULTIMA_BARRA:", frame.index.max())
print("DUPLICATI:", int(frame.index.duplicated().sum()))
print("TIMEZONE:", getattr(frame.index, "tz", None))
print("ATTRIBUTI:", json.dumps(frame.attrs, default=str))

required = {"Open", "High", "Low", "Close", "Volume"}
missing = required.difference(frame.columns)

if missing:
    raise SystemExit("COLONNE_MANCANTI:" + ",".join(sorted(missing)))

if frame.index.has_duplicates:
    raise SystemExit("TIMESTAMP_DUPLICATI")

if not frame.index.is_monotonic_increasing:
    raise SystemExit("TIMESTAMP_NON_ORDINATI")

if frame[list(required)].isna().any().any():
    raise SystemExit("VALORI_OHLCV_MANCANTI")

if not isinstance(frame.index, pd.DatetimeIndex):
    raise SystemExit("INDICE_NON_DATETIME")

if frame.index.tz is None:
    raise SystemExit("TIMEZONE_ASSENTE")

now = pd.Timestamp(datetime.now(timezone.utc))

# Controllo conservativo: nessuna barra con apertura
# nell'ora UTC corrente o successiva è considerata chiusa.
current_hour = now.floor("h")
open_or_future = frame.index >= current_hour

print("ORA_UTC_CORRENTE:", now)
print("BARRE_NON_CHIUSE_O_FUTURE:", int(open_or_future.sum()))

closed = frame.loc[~open_or_future]

if closed.empty:
    raise SystemExit("NESSUNA_BARRA_CHIUSA")

print("BARRE_CHIUSE:", len(closed))
print("ULTIMA_BARRA_CHIUSA:", closed.index[-1])

gaps = closed.index.to_series().diff().dropna()
print("INTERVALLO_MEDIANO:", gaps.median() if not gaps.empty else "N/D")
print("GAP_SUPERIORI_2H:", int((gaps > pd.Timedelta(hours=2)).sum()))

print("\nCOPERTURA:")
print("GIORNI_CALENDARIO:", (closed.index[-1] - closed.index[0]).days)
print("INIZIO:", closed.index[0])
print("FINE:", closed.index[-1])

# Il controllo non presume che Yahoo garantisca 729 giorni.
print("\nQTEX_H1_ACQUISIZIONE_OK")
PY

echo
echo "FASE 6 - BACKUP PREVENTIVO"
echo "Nessuna correzione automatica autorizzata in questa fase."

mkdir -p "$BACKUP"

for f in "${FILES[@]}"; do
  mkdir -p "$BACKUP/$(dirname "$f")"
  cp -p "$f" "$BACKUP/$f"
done

sha256sum "${FILES[@]}" > "$BACKUP/SHA256_ORIGINALI.txt"
sha256sum -c "$BACKUP/SHA256_ORIGINALI.txt" \
  || fail "Verifica backup fallita."

echo "BACKUP_VERIFICATO: $BACKUP"

echo
echo "FASE 7 - VERIFICA INTEGRITÀ FINALE"

for f in "${FILES[@]}"; do
  cmp -s "$f" "$BACKUP/$f" \
    || fail "File modificato durante l'audit: $f"
done

python -m py_compile \
  discovery_h1_data.py \
  tests/test_discovery_h1_data.py \
  || fail "Compilazione finale fallita."

python -m pytest -q tests/test_discovery_h1_data.py \
  || fail "Test finali falliti."

echo
echo "=================================================="
echo " AUDIT H1 COMPLETATO"
echo " QTEX H1 TESTATO"
echo " FILE ORIGINALI INALTERATI"
echo " TELEGRAM_DISCOVERY.PY NON MODIFICATO"
echo "=================================================="
echo "LOG: $LOG"
echo "BACKUP: $BACKUP"
