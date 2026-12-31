#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
cd "$ROOT"

echo "=================================================="
echo " TEST FONT MATPLOTLIB - DISCOVERY H1"
echo "=================================================="

# PREFLIGHT
test -d "$ROOT"
python -c 'import matplotlib; print("MATPLOTLIB:", matplotlib.__version__)'
python -c 'from matplotlib import font_manager; print("FONT MANAGER: OK")'
python -c 'import reportlab; print("REPORTLAB: OK")'

OUT="$ROOT/TEST_FONT_H1_$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "$OUT"

BACKUP="$OUT/BACKUP"
mkdir -p "$BACKUP"

echo
echo "[1/5] CONFIGURAZIONE FONT"

python - <<'PY' | tee "$OUT/font_diagnosi.txt"
import matplotlib
from matplotlib import font_manager

print("Matplotlib:", matplotlib.__version__)
print("Cache:", matplotlib.get_cachedir())

for name in (
    "DejaVu Sans",
    "DejaVu Sans Mono",
    "STIXGeneral",
    "STIXNonUnicode",
    "Computer Modern",
):
    try:
        prop = font_manager.FontProperties(family=name)
        path = font_manager.findfont(prop, fallback_to_default=False)
        print(name, "->", path)
    except Exception as exc:
        print(name, "-> NON DISPONIBILE:", exc)

print("\nPesi registrati:")
for entry in font_manager.fontManager.ttflist:
    if entry.name in ("DejaVu Sans", "DejaVu Sans Mono"):
        print(entry.name, entry.style, entry.weight)
PY

echo
echo "[2/5] RICERCA DELLE RICHIESTE NEL PROGETTO"

grep -RniE \
  --include='*.py' \
  --exclude-dir='.git' \
  --exclude-dir='__pycache__' \
  'medium|semibold' "$ROOT" \
  > "$OUT/richieste_pesi.txt" || true

cat "$OUT/richieste_pesi.txt"

echo
echo "[3/5] PDF DI PROVA CON FALLBACK LOCALE"

cat > "$OUT/render_test.py" <<'PY'
import warnings
import matplotlib
matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.backends.backend_pdf import PdfPages

output = __file__.replace("render_test.py", "TEST_FONT_H1.pdf")

fig, ax = plt.subplots(figsize=(11, 5))
ax.plot([1, 2, 3, 4], [1, 4, 2, 5], linewidth=2)

ax.set_title(
    "DISCOVERY H1 - DejaVu Sans",
    fontproperties=FontProperties(
        family="DejaVu Sans", weight="normal"
    )
)

ax.text(
    0.05, 0.85,
    "medium -> normal",
    transform=ax.transAxes,
    fontproperties=FontProperties(
        family="DejaVu Sans", weight="normal"
    )
)

ax.text(
    0.05, 0.70,
    "semibold -> bold",
    transform=ax.transAxes,
    fontproperties=FontProperties(
        family="DejaVu Sans", weight="bold"
    )
)

ax.set_xlabel("Barre H1")
ax.set_ylabel("Valore")
ax.grid(True)

with PdfPages(output) as pdf:
    pdf.savefig(fig, bbox_inches="tight")

plt.close(fig)

print("PDF_TEST_OK:", output)
PY

python "$OUT/render_test.py"

echo
echo "[4/5] VERIFICA PDF E SHA256"

PDF="$OUT/TEST_FONT_H1.pdf"
test -s "$PDF"

python - "$PDF" <<'PY'
import sys
from pathlib import Path

p = Path(sys.argv[1])
assert p.read_bytes()[:5] == b"%PDF-"
assert p.stat().st_size > 1000
print("PDF_VALIDO:", p.stat().st_size, "byte")
PY

sha256sum "$PDF" | tee "$OUT/SHA256.txt"

echo
echo "[5/5] RISULTATO"

echo "TEST_FONT_H1_COMPLETATO"
echo "Cartella: $OUT"
echo "Diagnosi: $OUT/font_diagnosi.txt"
echo "Richieste pesi: $OUT/richieste_pesi.txt"
echo "PDF prova: $PDF"
echo
echo "NESSUN FILE DEL MOTORE RDX MODIFICATO."
