from pathlib import Path
import hashlib
import sys

ROOT = Path.home() / "DISCOVERY_1H"

TARGETS = [
    ("crypto_shadow/monitor.py", 1, 180),
    ("gap_scanner.py", 1, 240),
    ("tests/test_gap_scanner.py", 1, 220),
    ("docs/CRYPTO_SHADOW_MONITOR.md", 1, 100),
]

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    print("ESTRAZIONE SORGENTI FVG BUSINESS")
    print("SOLA LETTURA - NESSUNA MODIFICA")
    print("ROOT:", ROOT)

    for relative, first, last in TARGETS:
        path = ROOT / relative

        print("\n" + "=" * 78)
        print("FILE:", relative)

        if not path.is_file():
            print("NON TROVATO")
            continue

        lines = path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()

        print("BYTE:", path.stat().st_size)
        print("SHA256:", sha(path))
        print(f"RIGHE DISPONIBILI: {len(lines)}")
        print("-" * 78)

        for i in range(first - 1, min(last, len(lines))):
            print(f"{i+1}: {lines[i]}")

    print("\n" + "=" * 78)
    print("FINE ESTRAZIONE")
    print("NESSUN SORGENTE MODIFICATO")

if __name__ == "__main__":
    sys.exit(main())
