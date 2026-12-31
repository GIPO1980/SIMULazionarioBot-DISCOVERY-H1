#!/data/data/com.termux/files/usr/bin/bash
set -eu

ROOT="$HOME/DISCOVERY_1H"
if [ ! -d "$ROOT" ]; then
  echo "ERRORE: cartella non trovata: $ROOT"
  exit 1
fi
cd "$ROOT"

STAMP="$(date +%Y%m%d_%H%M%S)"
OUT="$ROOT/AUDIT_CASCATA_FERNAN_${STAMP}.txt"
TMP="$ROOT/.fernan_audit_${STAMP}.py"

cleanup() { rm -f "$TMP"; }
trap cleanup EXIT

cat > "$TMP" <<'PY'
import ast, hashlib, sys
from pathlib import Path

root = Path.home() / "DISCOVERY_1H"
out = Path(sys.argv[1])
names = [
    "rdx_strategy_pro.py",
    "business_fernand_adapter.py",
    "business_pose_scoring.py",
    "business_fernand_oroscopo.py",
]
report = []
sources = {}

def add(value=""):
    report.append(str(value))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

add("AUDIT READ-ONLY - CASCATA FERNAN H1")
add("ROOT: " + str(root))

for name in names:
    path = root / name
    add("\n" + "=" * 58 + "\n" + name)
    if not path.is_file():
        add("FILE MANCANTE")
        continue
    source = path.read_text(errors="replace")
    sources[name] = source
    add(f"BYTE: {path.stat().st_size} SHA256: {digest(path)}")
    try:
        tree = ast.parse(source)
        add("AST: OK")
    except Exception as exc:
        add("AST ERROR: " + repr(exc))
        continue
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in {
                "analyze_rdx", "score_pose", "rank_poses",
                "get_configuration", "get_pose_number", "get_daily_sign"
            }:
                add(f"FUNZIONE: {node.name} riga {node.lineno}")
                add("  FIRMA: " + ast.unparse(node.args))

rdx = sources.get("rdx_strategy_pro.py", "")
adapter = sources.get("business_fernand_adapter.py", "")
scoring = sources.get("business_pose_scoring.py", "")
fern = sources.get("business_fernand_oroscopo.py", "")

add("\n===== PRESENZA TERMINI / INDICATORI =====")
checks = [
    ("RDX", rdx, ["EMA", "RSI", "MACD", "ROC", "ADX", "DI+", "DI-",
                  "Stocastico", "CCI", "Williams", "MFI", "OBV", "CMF",
                  "Bollinger", "ATR"]),
    ("ADAPTER", adapter, ["analyze_rdx", "score_pose", "rank_poses",
                          "get_pose_number", "get_configuration"]),
    ("SCORING", scoring, ["EMA3", "EMA7", "EMA9", "EMA21", "EMA50",
                          "EMA100", "EMA150", "EMA200", "RSI14",
                          "MACD", "ROC8", "ADX14", "ATR14"]),
    ("FERNAN", fern, ["get_configuration", "get_pose_number",
                      "get_daily_sign"]),
]
for label, source, terms in checks:
    add("\n" + label)
    for term in terms:
        add(f"{term}: {'PRESENTE' if term.casefold() in source.casefold() else 'NON TROVATO'}")

add("\n===== RICERCA COLLEGAMENTO PDF / REPORT =====")
for path in root.rglob("*.py"):
    if any(part in {".git", "__pycache__"} for part in path.parts):
        continue
    try:
        content = path.read_text(errors="ignore")
    except Exception:
        continue
    hits = [
        (line_no, line.strip())
        for line_no, line in enumerate(content.splitlines(), 1)
        if any(term in line.casefold()
               for term in ("fernand", "rank_poses", "score_pose", "get_pose_number"))
    ]
    if hits:
        add("\n" + str(path.relative_to(root)))
        for line_no, line in hits[:15]:
            add(f"  riga {line_no}: {line[:220]}")

add("\n===== DUPLICATI NELLA SOTTOCARTELLA =====")
duplicate_root = root / "DISCOVERY_1H"
for name in names:
    original = root / name
    duplicate = duplicate_root / name
    if original.is_file() and duplicate.is_file():
        status = "HASH IDENTICI" if digest(original) == digest(duplicate) else "HASH DIVERSI"
        add(f"{name}: {status}")

add("\n===== HASH FINALI =====")
for name in names:
    path = root / name
    if path.is_file():
        add(f"{name}: {digest(path)}")

add("\nFINE AUDIT")
out.write_text("\n".join(report) + "\n", encoding="utf-8")
print("\n".join(report))
print("\nREPORT SALVATO:", out)
PY

# Integrità del file diagnostico: compilazione e controllo marker.
if ! python -c 'from pathlib import Path; import sys; p=Path(sys.argv[1]); s=p.read_text(); compile(s,str(p),"exec"); assert s.rstrip().endswith("print(\"\\nREPORT SALVATO:\", out)")' "$TMP"; then
  echo "ERRORE: diagnostico incompleto o non valido. NON ESEGUITO."
  exit 1
fi

echo "INTEGRITA SCRIPT: OK"
python "$TMP" "$OUT"
echo
echo "AUDIT COMPLETATO"
echo "REPORT: $OUT"
