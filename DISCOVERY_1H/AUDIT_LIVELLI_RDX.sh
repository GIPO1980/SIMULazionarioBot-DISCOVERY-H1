#!/data/data/com.termux/files/usr/bin/bash
set -eu

ROOT="$HOME/SIMULazionarioSMARTbot_TEST_PR84"
FILE="$ROOT/rdx_strategy_pro.py"

echo "=================================================="
echo " AUDIT LIVELLI SUPPORTO/RESISTENZA RDX"
echo "=================================================="

if [ ! -f "$FILE" ]; then
    echo "ERRORE: file non trovato: $FILE"
    exit 1
fi

echo
echo "FILE:"
ls -lh "$FILE"
sha256sum "$FILE"

echo
echo "1) FUNZIONI E COSTANTI INTERESSANTI"
grep -nE \
'^(def |class )|EMA_PAIRS|FIB_|support|resistan|pivot|breakout|zone_context|confirmed_pivots|axhline|hlines|plot\(' \
"$FILE" | head -240 || true

echo
echo "2) CORPO DELLE FUNZIONI DI STRUTTURA"
python - "$FILE" <<'PY'
import ast
import sys

path = sys.argv[1]
source = open(path, encoding="utf-8").read()
tree = ast.parse(source)

wanted = {
    "_zone_context",
    "_confirmed_pivots",
    "_fibonacci_analysis",
    "_historical_crossovers",
    "analyze_rdx",
    "pair_story",
}

for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if node.name in wanted:
            print("\n" + "=" * 70)
            print(f"FUNZIONE: {node.name} | righe {node.lineno}-{node.end_lineno}")
            print("=" * 70)
            print(ast.get_source_segment(source, node))
PY

echo
echo "3) PUNTI DI DISEGNO DEI GRAFICI"
grep -nE \
'add_subplot|subplots\(|axhline|hlines|fill_between|set_ylim|set_xlim|savefig|plot\(' \
"$FILE" | head -220 || true

echo
echo "4) VERIFICA INTEGRITA'"
sha256sum "$FILE"

echo
echo "AUDIT COMPLETATO: NESSUN FILE MODIFICATO."
echo "Incolla qui tutto il risultato."
