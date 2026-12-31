from pathlib import Path
import re
import hashlib
import sys

ROOT = Path.home() / "DISCOVERY_1H"
SCRIPT = ROOT / "ESTRAI_SOLO_FVG_BUSINESS.py"
REPORT = ROOT / "ESTRAZIONE_FVG_BUSINESS.txt"

SKIP = {
    ".git", "__pycache__", ".pytest_cache",
    ".venv", "venv", "node_modules"
}

EXTENSIONS = {
    ".py", ".md", ".txt", ".json", ".yaml", ".yml"
}

PATTERN = re.compile(
    r"\bFVG\b|fair[\s_-]*value[\s_-]*gap|"
    r"bullish[\s_-]*fvg|bearish[\s_-]*fvg|"
    r"imbalance|inefficien|three[\s_-]*candle|"
    r"three[\s_-]*bar|mitigat|unfilled[\s_-]*gap|"
    r"gap[\s_-]*zone|fvg[\s_-]*(zone|high|low|"
    r"top|bottom|status|state|data|signal)|"
    r"(detect|find|identify|calculate|analy[sz]e)"
    r".{0,35}(fvg|fair[\s_-]*value[\s_-]*gap)",
    re.I
)

def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def collect_files():
    found = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if any(part in SKIP or part.startswith("BACKUP_")
               for part in rel.parts):
            continue
        if p in (SCRIPT, REPORT):
            continue
        if p.suffix.lower() not in EXTENSIONS:
            continue
        found.append(p)
    return sorted(found)

def main():
    if not ROOT.is_dir():
        print("ERRORE: directory DISCOVERY_1H non trovata.")
        return 2

    files = collect_files()
    output = [
        "ESTRAZIONE MIRATA FVG - BUSINESS",
        "MODALITA: SOLA LETTURA DEI SORGENTI",
        f"ROOT: {ROOT}",
        f"FILE ESAMINATI: {len(files)}",
        ""
    ]

    total_hits = 0
    matched_files = 0

    for path in files:
        try:
            lines = path.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        except OSError:
            continue

        indexes = [
            i for i, line in enumerate(lines)
            if PATTERN.search(line)
        ]

        if not indexes:
            continue

        matched_files += 1
        total_hits += len(indexes)

        output += [
            "",
            "=" * 76,
            f"FILE: {path.relative_to(ROOT)}",
            f"SHA256: {sha256(path)}",
            f"CORRISPONDENZE: {len(indexes)}",
            "-" * 76
        ]

        # Unisce le righe vicine per non ripetere il contesto.
        ranges = []
        for i in indexes:
            start = max(0, i - 2)
            end = min(len(lines) - 1, i + 2)

            if ranges and start <= ranges[-1][1] + 1:
                ranges[-1] = (ranges[-1][0], max(end, ranges[-1][1]))
            else:
                ranges.append((start, end))

        shown = 0
        for start, end in ranges:
            output.append(f"[RIGHE {start+1}-{end+1}]")
            for n in range(start, end + 1):
                output.append(f"{n+1}: {lines[n][:220]}")
                shown += 1
                if shown >= 180:
                    output.append("... LIMITE DI VISUALIZZAZIONE FILE ...")
                    break
            if shown >= 180:
                break

    output += [
        "",
        "=" * 76,
        "RIEPILOGO",
        f"FILE CON RIFERIMENTI FVG: {matched_files}",
        f"CORRISPONDENZE TROVATE: {total_hits}",
        "",
        "NOTA:",
        "Una corrispondenza testuale non prova da sola che il modulo",
        "sia attivo o che l'algoritmo FVG sia completo.",
        "Occorre verificare funzioni, chiamanti e dati effettivi.",
        "",
        "NESSUN SORGENTE MODIFICATO."
    ]

    content = "\n".join(output)
    REPORT.write_text(content, encoding="utf-8")

    print("\n" + content)
    print("\n" + "=" * 76)
    print(f"REPORT SALVATO: {REPORT}")
    print(f"BYTE REPORT: {REPORT.stat().st_size}")
    print(f"SHA256 REPORT: {sha256(REPORT)}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
