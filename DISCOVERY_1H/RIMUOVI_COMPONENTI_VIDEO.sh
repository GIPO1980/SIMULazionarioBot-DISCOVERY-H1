#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
cd "$ROOT"

FILES=(
  "assets/animation/tools/build_combo.py"
  "DISCOVERY_1H/assets/animation/tools/build_combo.py"
)

echo "=================================================="
echo " RIMOZIONE COMPONENTI VIDEO - DISCOVERY_1H"
echo "=================================================="

# PREFLIGHT
test "$PWD" = "$ROOT"

for f in "${FILES[@]}"; do
    if [ ! -f "$ROOT/$f" ]; then
        echo "ERRORE: file non trovato: $f"
        exit 1
    fi
done

echo "[1/6] PREFLIGHT OK"

# Controllo riferimenti esterni ai due file
echo "[2/6] CONTROLLO RIFERIMENTI"

for f in "${FILES[@]}"; do
    base="$(basename "$f")"
    refs="$(grep -RIl \
      --exclude="$base" \
      --exclude-dir=.git \
      --exclude-dir=__pycache__ \
      --exclude-dir=BACKUP \
      --exclude-dir=TEST_FONT_H1_* \
      --exclude='RIMUOVI_COMPONENTI_VIDEO.sh' \
      -E 'build_combo|assets/animation/tools' \
      "$ROOT" 2>/dev/null || true)"

    if [ -n "$refs" ]; then
        echo "RIFERIMENTI TROVATI:"
        echo "$refs"
        echo "STOP: nessun file è stato eliminato."
        exit 2
    fi
done

echo "NESSUN RIFERIMENTO ESTERNO TROVATO"

# Backup
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP="$ROOT/BACKUP_RIMOZIONE_VIDEO_$STAMP"
mkdir -p "$BACKUP"

rollback() {
    rc=$?
    if [ "$rc" -ne 0 ]; then
        echo
        echo "ERRORE: avvio rollback..."
        for f in "${FILES[@]}"; do
            if [ -f "$BACKUP/$f" ]; then
                mkdir -p "$(dirname "$ROOT/$f")"
                cp -p "$BACKUP/$f" "$ROOT/$f"
            fi
        done
        echo "ROLLBACK COMPLETATO"
    fi
}
trap rollback EXIT

echo "[3/6] BACKUP"

for f in "${FILES[@]}"; do
    mkdir -p "$BACKUP/$(dirname "$f")"
    cp -p "$ROOT/$f" "$BACKUP/$f"
done

(
  cd "$BACKUP"
  sha256sum "${FILES[@]}" > SHA256_ORIGINALI.txt
)

cat "$BACKUP/SHA256_ORIGINALI.txt"

# Verifica backup
echo "[4/6] VERIFICA BACKUP"

(
  cd "$BACKUP"
  sha256sum -c SHA256_ORIGINALI.txt
)

# Eliminazione esatta dei due file
echo "[5/6] ELIMINAZIONE"

for f in "${FILES[@]}"; do
    rm -- "$ROOT/$f"
done

for f in "${FILES[@]}"; do
    if [ -e "$ROOT/$f" ]; then
        echo "ERRORE: file ancora presente: $f"
        exit 3
    fi
done

# Test moduli centrali
echo "[6/6] TEST PYTHON"

python -m py_compile \
    "$ROOT/rdx_strategy_pro.py" \
    "$ROOT/discovery_h1_data.py"

echo
echo "RIMOZIONE_VIDEO_OK"
echo "BACKUP: $BACKUP"
echo "SHA256:"
cat "$BACKUP/SHA256_ORIGINALI.txt"
echo
echo "MOTORI RDX E DISCOVERY NON MODIFICATI."
trap - EXIT
