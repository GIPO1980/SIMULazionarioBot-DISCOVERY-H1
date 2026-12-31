#!/data/data/com.termux/files/usr/bin/bash
set -eu

ROOT="$HOME/DISCOVERY_1H"
BASE="$ROOT/BACKUP_BUSINESS_INTEGRAZIONE_20261230T073550"
OLD="$BASE/rdx_strategy_pro.py"
OUT="$HOME/VERIFICA_BASE_0735_$(date -u +%Y%m%dT%H%M%SZ).txt"

exec > >(tee "$OUT") 2>&1

echo "=================================================="
echo " VERIFICA VERSIONE BUSINESS ORE 07:35"
echo " SOLA LETTURA"
echo "=================================================="

echo
echo "1. FILE DI RIFERIMENTO"
if [ ! -f "$OLD" ]; then
    echo "ERRORE: file delle 07:35 non trovato"
    exit 1
fi

ls -lh "$OLD" "$ROOT/rdx_strategy_pro.py"
sha256sum "$OLD" "$ROOT/rdx_strategy_pro.py"

echo
echo "2. DIFFERENZE RDX TRA LE DUE VERSIONI"
diff -u "$OLD" "$ROOT/rdx_strategy_pro.py" \
  | grep -Ei -C 3 \
  'fernan|oroscopo|zodiac|pose|palette|color|score|trendline|fibonacci|ema|rsi|macd' \
  | head -300 || true

echo
echo "3. RIFERIMENTI FERNAN NELLA VERSIONE 07:35"
grep -niE -C 3 \
 'fernan|oroscopo|zodiac|pose|business_pose_scoring|segno del giorno|tabaccaio' \
 "$OLD" | head -300 || true

echo
echo "4. MODULI E RISORSE FERNAN NEL PROGETTO H1"
find "$ROOT" \
 -type d \( -name __pycache__ -o -name .git -o -name .pytest_cache \) -prune \
 -o -type f \( \
 -iname '*fernan*' -o \
 -iname '*oroscop*' -o \
 -iname '*zodiac*' -o \
 -iname '*pose*' \
 \) -print | sort

echo
echo "5. FILE PYTHON CON LOGICA DI SCORING"
grep -rilE \
 'business_pose_scoring|zodiac|oroscopo|fernan' \
 "$ROOT" --include='*.py' \
 --exclude-dir=.git --exclude-dir=__pycache__ \
 | sort || true

echo
echo "6. STRUTTURA DEL BACKUP DELLE 07:35"
find "$BASE" -maxdepth 3 -type f \
 -printf '%P | %s byte\n' | sort

echo
echo "=================================================="
echo " VERIFICA TERMINATA - NESSUNA MODIFICA"
echo "REPORT: $OUT"
echo "=================================================="
