#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
cd "$ROOT" || exit 1

SRC="$ROOT/numeric_format_m15.py"
DST="$ROOT/numeric_format_H1.py"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$ROOT/BACKUP_RIPARAZIONE_NUMERIC_H1_$STAMP"

echo "===== RIPARAZIONE NUMERIC FORMAT H1 ====="

# PREFLIGHT
[ -f "$SRC" ] || {
    echo "ERRORE: numeric_format_m15.py assente"
    exit 1
}

[ -f "$ROOT/rdx_strategy_pro.py" ] || {
    echo "ERRORE: rdx_strategy_pro.py assente"
    exit 1
}

python - "$SRC" <<'PY'
import ast, sys
from pathlib import Path

p = Path(sys.argv[1])
tree = ast.parse(p.read_text(encoding="utf-8"))

functions = {
    node.name for node in tree.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}

required = {
    "format_number",
    "format_number_with_status",
    "format_number_html",
}

missing = required - functions
if missing:
    raise SystemExit(f"PRECHECK FALLITO: funzioni mancanti {missing}")

print("PREFLIGHT_FORMAT_OK")
PY

# BACKUP
mkdir -p "$BACKUP"
[ ! -e "$DST" ] || cp -a "$DST" "$BACKUP/"

cp -a "$SRC" "$BACKUP/numeric_format_m15.py"
cp -a "$ROOT/rdx_strategy_pro.py" "$BACKUP/rdx_strategy_pro.py"

sha256sum "$SRC" "$ROOT/rdx_strategy_pro.py" \
    > "$BACKUP/SHA256_BEFORE.txt"

rollback() {
    echo "ERRORE: ripristino automatico"
    if [ -f "$BACKUP/numeric_format_H1.py" ]; then
        cp -a "$BACKUP/numeric_format_H1.py" "$DST"
    else
        rm -f "$DST"
    fi
}
trap rollback ERR

# RICOSTRUZIONE MODULO H1
cp "$SRC" "$DST"
chmod 600 "$DST"

# COMPILAZIONE E TEST
python - "$ROOT" <<'PY'
import sys
import py_compile
import importlib.util
from pathlib import Path

root = Path(sys.argv[1])

for name in ("numeric_format_H1.py", "rdx_strategy_pro.py"):
    py_compile.compile(
        str(root / name),
        doraise=True
    )
    print("PY_COMPILE_OK:", name)

spec = importlib.util.spec_from_file_location(
    "numeric_format_H1",
    root / "numeric_format_H1.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

tests = [
    (1.2347, True),
    (1.2346, False),
    (12.3458, True),
    (12.3456, False),
    (-1.2347, True),
    (-1.2346, False),
]

for value, expected in tests:
    formatted, rounded_up = module.format_number_with_status(value)

    assert rounded_up is expected, (
        f"ARROTONDAMENTO ERRATO: {value}: {formatted}"
    )
    assert formatted == module.format_number(value)

    print("FORMAT_OK:", value, "->", formatted)

html = module.format_number_html(123.4567, color="#008000")
assert isinstance(html, str) and html

print("FORMAT_HTML_OK")
print("TEST_NUMERIC_H1_OK")
PY

# VERIFICA INTEGRITÀ
sha256sum "$DST" "$SRC" > "$BACKUP/SHA256_AFTER.txt"

echo "===== TEST IMPORT RDX ====="

if python -c 'import rdx_strategy_pro; print("IMPORT_RDX_OK")'; then
    echo "RDX_IMPORT: OK"
else
    echo "ATTENZIONE: RDX presenta un ulteriore errore di import."
    echo "Il modulo numerico H1 è stato comunque verificato."
fi

trap - ERR

echo "===== RISULTATO ====="
echo "NUMERIC_FORMAT_H1: RIPRISTINATO"
echo "NUMERIC_FORMAT_M15: INALTERATO"
echo "RDX_STRATEGY_PRO: INALTERATO"
echo "BACKUP: $BACKUP"
echo "SHA256:"
sha256sum "$DST"

echo "RIPARAZIONE_COMPLETATA"
