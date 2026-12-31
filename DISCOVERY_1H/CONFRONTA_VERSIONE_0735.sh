#!/data/data/com.termux/files/usr/bin/bash
set -Eeuo pipefail

ROOT="$HOME/DISCOVERY_1H"
test -d "$ROOT"
test -f "$ROOT/rdx_strategy_pro.py"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$HOME/CONFRONTO_DISCOVERY_H1_0735_$STAMP"
mkdir -p "$OUT"

echo "=================================================="
echo " CONFRONTO DISCOVERY H1 - VERSIONE ORE 07:35"
echo "=================================================="
echo "PROGETTO ATTUALE: $ROOT"
echo "REPORT: $OUT"

cat > "$OUT/audit.py" <<'PY'
import os, sys, hashlib, zipfile
from pathlib import Path
from datetime import datetime

home = Path.home()
root = home / "DISCOVERY_1H"
out = Path(sys.argv[1])

skip = {
    ".git", ".cache", "__pycache__", "node_modules",
    ".venv", "venv", "site-packages"
}
keywords = (
    "discovery", "backup", "rollback", "snapshot",
    "archiv", "collaudo", "h1"
)

def sha(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()

print("\n[1] RICERCA COPIE E ARCHIVI")
candidates = []
for base in (home, home / "storage" / "shared" / "Download"):
    if not base.exists():
        continue
    for current, dirs, files in os.walk(base):
        dirs[:] = [
            d for d in dirs
            if d not in skip
            and not (Path(current) / d).is_relative_to(root)
        ]
        p = Path(current)
        if p != root and any(k in p.name.lower() for k in keywords):
            candidates.append(p)
        for name in files:
            f = p / name
            low = name.lower()
            if low.endswith((".zip", ".tar", ".tgz")) and any(
                k in low for k in keywords
            ):
                candidates.append(f)

seen = set()
candidates = [p for p in candidates if not (
    str(p) in seen or seen.add(str(p))
)]

with (out / "CANDIDATI.txt").open("w") as report:
    for p in candidates:
        try:
            st = p.stat()
            line = (
                f"{p}\n"
                f"  tipo={'DIR' if p.is_dir() else 'ARCHIVIO'}"
                f"  modifica={datetime.fromtimestamp(st.st_mtime).isoformat()}"
                f"  byte={st.st_size}\n"
            )
            report.write(line)
            print(line, end="")
        except OSError as e:
            report.write(f"{p} ERRORE {e}\n")

print("\n[2] INVENTARIO E CONFRONTO DELLE COPIE DIRECTORY")
current = {}
for base, dirs, files in os.walk(root):
    dirs[:] = [d for d in dirs if d not in skip]
    for name in files:
        p = Path(base) / name
        rel = p.relative_to(root).as_posix()
        try:
            current[rel] = sha(p)
        except OSError:
            pass

with (out / "CONFRONTO_DIRECTORY.txt").open("w") as report:
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        old = {}
        for base, dirs, files in os.walk(candidate):
            dirs[:] = [d for d in dirs if d not in skip]
            for name in files:
                p = Path(base) / name
                try:
                    rel = p.relative_to(candidate).as_posix()
                    old[rel] = sha(p)
                except OSError:
                    pass

        common = set(current) & set(old)
        same = sum(current[k] == old[k] for k in common)
        changed = sum(current[k] != old[k] for k in common)
        only_old = set(old) - set(current)
        only_new = set(current) - set(old)

        report.write(f"\nCOPIA: {candidate}\n")
        report.write(
            f"File copia={len(old)} comuni={len(common)} "
            f"identici={same} diversi={changed} "
            f"solo_copia={len(only_old)} solo_attuale={len(only_new)}\n"
        )
        for k in sorted(only_old):
            report.write(f"  SOLO_COPIA {k}\n")
        for k in sorted(only_new):
            report.write(f"  SOLO_ATTUALE {k}\n")
        for k in sorted(common):
            if current[k] != old[k]:
                report.write(f"  MODIFICATO {k}\n")

print("\n[3] INDICE DEGLI ARCHIVI ZIP")
with (out / "ARCHIVI_ZIP.txt").open("w") as report:
    for p in candidates:
        if not p.is_file() or p.suffix.lower() != ".zip":
            continue
        report.write(f"\nARCHIVIO: {p}\n")
        try:
            with zipfile.ZipFile(p) as z:
                for item in z.infolist():
                    report.write(
                        f"{item.filename} | {item.file_size} byte "
                        f"| {item.date_time}\n"
                    )
        except Exception as e:
            report.write(f"ERRORE LETTURA: {e}\n")

print("\n[4] RIEPILOGO")
print("File attuali inventariati:", len(current))
print("Candidati trovati:", len(candidates))
print("Report:", out)
PY

python "$OUT/audit.py" "$OUT"

echo
echo "[5] TRACCE GIT"
if git -C "$ROOT" rev-parse --git-dir >/dev/null 2>&1; then
    git -C "$ROOT" log --all \
      --since="2026-12-30 06:30" \
      --until="2026-12-30 08:30" \
      --date=iso \
      --format='%H | %ad | %D | %s' \
      > "$OUT/GIT_LOG_0735.txt" || true

    git -C "$ROOT" reflog --all \
      --date=iso \
      > "$OUT/GIT_REFLOG.txt" || true

    git -C "$ROOT" fsck --full --no-reflogs --unreachable \
      > "$OUT/GIT_UNREACHABLE.txt" 2>&1 || true

    echo "Cronologia Git:"
    cat "$OUT/GIT_LOG_0735.txt"
    echo "Reflog: $OUT/GIT_REFLOG.txt"
    echo "Oggetti non raggiungibili: $OUT/GIT_UNREACHABLE.txt"
else
    echo "NESSUN REPOSITORY GIT LOCALE"
fi

echo
echo "=================================================="
echo " CONFRONTO COMPLETATO - SOLA LETTURA"
echo "=================================================="
echo "REPORT COMPLETO: $OUT"
echo "NESSUN FILE ORIGINALE MODIFICATO."
