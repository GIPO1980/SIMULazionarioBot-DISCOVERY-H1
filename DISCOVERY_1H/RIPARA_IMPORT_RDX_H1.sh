#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
cd "$ROOT" || exit 1

RDX="$ROOT/rdx_strategy_pro.py"
VAL="$ROOT/discovery_h1_validation.py"
DATA="$ROOT/discovery_h1_data.py"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$ROOT/BACKUP_IMPORT_RDX_H1_$STAMP"

echo "===== PREFLIGHT RDX H1 ====="

for f in "$RDX" "$VAL" "$DATA" "$ROOT/numeric_format_H1.py"; do
    [ -s "$f" ] || {
        echo "BLOCCO: file assente o vuoto: $f"
        exit 1
    }
done

# Verifica API realmente esportata
python - "$VAL" "$RDX" <<'PY'
import ast, sys
from pathlib import Path

tree = ast.parse(Path(sys.argv[1]).read_text())
exports = {
    n.name for n in tree.body
    if isinstance(n, (ast.FunctionDef, ast.ClassDef))
}
assignments = {
    t.id
    for n in tree.body if isinstance(n, (ast.Assign, ast.AnnAssign))
    for t in (n.targets if isinstance(n, ast.Assign) else [n.target])
    if isinstance(t, ast.Name)
}

available = exports | assignments

required = {"validate_frame", "STEP"}
missing = required - available

if missing:
    raise SystemExit(f"STOP: API H1 incompleta: {missing}")

rdx = Path(sys.argv[2]).read_text()
old = "from discovery_H1_data import validate_frame, STEP"
new = "from discovery_h1_validation import validate_frame, STEP"

if old not in rdx:
    raise SystemExit("STOP: import RDX non corrispondente; nessuna modifica")

if rdx.count(old) != 1:
    raise SystemExit("STOP: import ambiguo; nessuna modifica")

print("PREFLIGHT_API_H1_OK")
print("PREFLIGHT_IMPORT_RDX_OK")
PY

# BACKUP
mkdir -p "$BACKUP"
cp -a "$RDX" "$BACKUP/"
cp -a "$VAL" "$BACKUP/"
cp -a "$DATA" "$BACKUP/"
cp -a "$ROOT/numeric_format_H1.py" "$BACKUP/"

sha256sum "$RDX" "$VAL" "$DATA" \
    > "$BACKUP/SHA256_BEFORE.txt"

rollback() {
    echo "ERRORE: ROLLBACK"
    cp -a "$BACKUP/rdx_strategy_pro.py" "$RDX"
}
trap rollback ERR

# PATCH MINIMA: SOLO IMPORT RDX
python - "$RDX" <<'PY'
import sys
from pathlib import Path

p = Path(sys.argv[1])
s = p.read_text(encoding="utf-8")

old = "from discovery_H1_data import validate_frame, STEP"
new = "from discovery_h1_validation import validate_frame, STEP"

assert s.count(old) == 1
p.write_text(s.replace(old, new), encoding="utf-8")
print("PATCH_IMPORT_OK")
PY

# COMPILAZIONE
python -m py_compile \
    rdx_strategy_pro.py \
    discovery_h1_validation.py \
    discovery_h1_data.py \
    numeric_format_H1.py

echo "PY_COMPILE_OK"

# TEST IMPORT E API
python - <<'PY'
import discovery_h1_validation as validation
import discovery_h1_data as data
import numeric_format_H1

assert callable(validation.validate_frame)
assert hasattr(validation, "STEP")
assert hasattr(data, "fetch_h1")

import rdx_strategy_pro

print("IMPORT_VALIDATION_OK")
print("IMPORT_DISCOVERY_DATA_OK")
print("IMPORT_NUMERIC_H1_OK")
print("IMPORT_RDX_OK")
print("STEP_H1:", validation.STEP)
print("FETCH_H1_OK")
PY

# INTEGRITÀ
sha256sum rdx_strategy_pro.py \
    discovery_h1_validation.py \
    discovery_h1_data.py \
    > "$BACKUP/SHA256_AFTER.txt"

trap - ERR

echo "===== RIPARAZIONE COMPLETATA ====="
echo "SOLO IMPORT RDX MODIFICATO"
echo "ACQUISITORE YAHOO: INALTERATO"
echo "STRATEGIA RDX: INALTERATA"
echo "BACKUP: $BACKUP"

sha256sum rdx_strategy_pro.py

