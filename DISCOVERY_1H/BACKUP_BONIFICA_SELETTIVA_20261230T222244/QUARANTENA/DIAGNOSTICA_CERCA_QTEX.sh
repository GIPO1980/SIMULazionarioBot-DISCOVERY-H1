#!/data/data/com.termux/files/usr/bin/bash
set -u

cd "$HOME/DISCOVERY_1H" || exit 1

echo "===== 1. FILE DATI LOCALI ====="
find . -maxdepth 5 -type f \
  \( -iname '*.csv' -o -iname '*.parquet' \
     -o -iname '*.pkl' -o -iname '*.pickle' \
     -o -iname '*.feather' -o -iname '*.db' \) \
  -not -path '*/.git/*' \
  -not -path '*/__pycache__/*' \
  -not -path '*/BACKUP*/*' \
  -print

echo "===== 2. RIFERIMENTI QTEX E NETFLIX ====="
grep -RInE --include='*.py' --include='*.json' \
  --include='*.txt' --include='*.log' \
  --exclude-dir=.git --exclude-dir=__pycache__ \
  --exclude-dir=BACKUP \
  'QTEX|NFLX|3478|fetch_h1' . 2>/dev/null || true

echo "===== 3. GESTIONE COMANDO CERCA ====="
grep -RInE --include='*.py' \
  --exclude-dir=.git --exclude-dir=__pycache__ \
  '[/]cerca|command.*cerca|def.*cerca' . \
  2>/dev/null || true

echo "===== 4. FUNZIONI RDX ====="
grep -nE '^def (analyze|generate|create|build|render)' \
  rdx_strategy_pro.py

echo "===== 5. DIRECTORY REPORT ====="
find . -maxdepth 4 -type d \
  \( -iname '*report*' -o -iname '*output*' \
     -o -iname '*cache*' -o -iname '*data*' \) \
  -not -path '*/.git/*' -print

echo "===== DIAGNOSTICA COMPLETATA ====="
