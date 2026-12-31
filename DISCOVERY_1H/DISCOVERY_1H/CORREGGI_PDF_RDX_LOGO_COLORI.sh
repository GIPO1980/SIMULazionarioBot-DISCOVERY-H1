#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

cd "$HOME/SIMULazionarioSMARTbot_TEST_PR84" || exit 1

FILE="rdx_strategy_pro.py"
STAMP="$(date +%Y%m%dT%H%M%S)"
BACKUP="BACKUP_RDX_LOGO_COLORI_${STAMP}"

echo "=== BACKUP ==="
mkdir -p "$BACKUP"
cp -p "$FILE" "$BACKUP/"
sha256sum "$FILE" | tee "$BACKUP/SHA256_ORIGINALE.txt"

echo
echo "=== PATCH CONTROLLATA ==="
python - <<'PY'
from pathlib import Path
import re

p = Path("rdx_strategy_pro.py")
s = p.read_text(encoding="utf-8")
original = s

# Prevalenza lenta: area grafica e campione legenda.
for old, new in (
    ('color="#F1C4C4"', 'color="#B9DDF2"'),
    ('color="#D58B8B"', 'color="#B9DDF2"'),
):
    count = s.count(old)
    if count != 1:
        raise SystemExit(
            f"ERRORE: attesa una sola occorrenza di {old}, trovate {count}. "
            "Nessuna modifica salvata."
        )
    s = s.replace(old, new, 1)

# Copertina: composizione del PNG trasparente sul fondo reale della pagina.
pattern = re.compile(
    r'    # LOGO UFFICIALE ACADEMY - PNG TRASPARENTE\n'
    r'.*?'
    r'    paragraph\(\n        "RDX STRATEGY PRO",',
    re.S,
)

replacement = '''    # LOGO UFFICIALE ACADEMY - PNG COMPOSTO SUL FONDO DELLA COPERTINA
    from PIL import Image as PILImage

    logo_path = (
        Path(__file__).resolve().parent
        / "assets"
        / "SIMULAZIONARIO_LOGO_COMPLETO.png"
    )
    if not logo_path.is_file():
        raise FileNotFoundError(f"Logo Academy non trovato: {logo_path}")

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        logo_png = Path(tmp.name)

    try:
        with PILImage.open(logo_path) as source:
            rgba = source.convert("RGBA")
            background = PILImage.new(
                "RGBA", rgba.size, (246, 248, 250, 255)
            )
            background.alpha_composite(rgba)
            background.convert("RGB").save(logo_png, format="PNG")

        pdf.drawImage(
            str(logo_png),
            100,
            page_h - 260,
            width=page_w - 200,
            height=170,
            preserveAspectRatio=True,
            anchor="c",
        )
    except Exception:
        logo_png.unlink(missing_ok=True)
        raise

    paragraph(
        "RDX STRATEGY PRO",'''

s, n = pattern.subn(lambda _: replacement, s, count=1)
if n != 1:
    raise SystemExit(
        "ERRORE: blocco copertina non riconosciuto. "
        "Nessuna modifica salvata."
    )

if s == original:
    raise SystemExit("ERRORE: nessuna modifica applicata.")

p.write_text(s, encoding="utf-8")
print("Patch applicata.")
print("Prevalenza lenta area: #B9DDF2")
print("Prevalenza lenta legenda: #B9DDF2")
print("Logo Academy: PNG composto sul fondo della copertina.")
PY

echo
echo "=== COMPILAZIONE PYTHON ==="
python -m py_compile "$FILE"

echo
echo "=== VERIFICA COLORI E LOGHI ==="
grep -nE 'BFE6C7|B9DDF2|F1C4C4|D58B8B|SIMULAZIONARIO_LOGO_(COMPLETO|SMART)|bbox_to_anchor|figimage' "$FILE"

if grep -qE 'F1C4C4|D58B8B' "$FILE"; then
    echo "ERRORE: sono rimasti colori rossi."
    exit 1
fi

if [[ "$(grep -c 'color="#B9DDF2"' "$FILE")" -ne 2 ]]; then
    echo "ERRORE: verifica celeste non superata."
    exit 1
fi

echo
echo "=== VERIFICA ASSET ==="
test -s assets/SIMULAZIONARIO_LOGO_COMPLETO.png
test -s assets/SIMULAZIONARIO_LOGO_SMART.png
sha256sum assets/SIMULAZIONARIO_LOGO_COMPLETO.png
sha256sum assets/SIMULAZIONARIO_LOGO_SMART.png

echo
echo "=== SHA256 GENERATORE AGGIORNATO ==="
sha256sum "$FILE"

echo
echo "=== BACKUP ==="
echo "$BACKUP"
sha256sum "$BACKUP/$FILE"

echo
echo "ESITO: PATCH E COMPILAZIONE OK."
echo "PDF NON GENERATO."
echo "Discovery, Yahoo e calcoli M5 non modificati."
