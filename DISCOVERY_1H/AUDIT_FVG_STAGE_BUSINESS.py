from pathlib import Path
import re
import hashlib

ROOT = Path.home() / "DISCOVERY_1H"
REPORT = ROOT / "AUDIT_FVG_STAGE_BUSINESS.txt"

PATTERNS = {
    "FVG E FAIR VALUE GAP": re.compile(
        r"\bFVG\b|fair[\s_-]*value[\s_-]*gap|"
        r"imbalance|inefficien|three[\s_-]*candle",
        re.I
    ),
    "GAP E ZONE PREZZO": re.compile(
        r"gap|unfilled|mitigation|order[\s_-]*block|"
        r"demand[\s_-]*zone|supply[\s_-]*zone",
        re.I
    ),
    "GRAFICI E VISUALIZZAZIONE": re.compile(
        r"matplotlib|mplfinance|plotly|"
        r"fill_between|Rectangle|add_patch|"
        r"candlestick|PdfImage|drawImage",
        re.I
    ),
    "STAGE E MEDIA SETTIMANALE": re.compile(
        r"stage[\s_-]*analysis|weinstein|"
        r"30[\s_-]*week|30[\s_-]*weeks|"
        r"weekly[\s_-]*ma|media[\s_-]*30",
        re.I
    ),
}

SKIP = {
    ".git", "__pycache__", ".pytest_cache",
    ".venv", "venv", "node_modules"
}

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    output = [
        "AUDIT FVG E GRAFICA BUSINESS",
        "MODALITA: SOLA LETTURA",
        f"ROOT: {ROOT}",
        ""
    ]

    files = []
    for p in ROOT.rglob("*"):
        if not p.is_file():
            continue
        if any(part in SKIP or part.startswith("BACKUP_")
               for part in p.parts):
            continue
        if p.suffix.lower() not in {
            ".py", ".md", ".txt", ".json", ".yaml", ".yml"
        }:
            continue
        files.append(p)

    output.append(f"FILE ANALIZZATI: {len(files)}")

    for name, pattern in PATTERNS.items():
        output += ["", "=" * 75, name]
        count = 0

        for p in files:
            try:
                lines = p.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
            except OSError:
                continue

            hits = [
                (i, line) for i, line in enumerate(lines)
                if pattern.search(line)
            ]

            if not hits:
                continue

            count += len(hits)
            output.append(f"\nFILE: {p.relative_to(ROOT)}")
            output.append(f"SHA256: {sha(p)}")

            for i, line in hits[:35]:
                output.append(f"{i+1}: {line[:240]}")

        output.append(f"\nTOTALE CORRISPONDENZE: {count}")

    output += ["", "=" * 75, "STATO MODULO WEINSTEIN"]

    target = ROOT / "business_stage_analysis.py"
    output.append(
        "PRESENTE" if target.is_file() else "NON INSTALLATO"
    )

    output += [
        "",
        "FINE AUDIT",
        "NESSUN FILE SORGENTE MODIFICATO"
    ]

    REPORT.write_text("\n".join(output), encoding="utf-8")
    print("AUDIT COMPLETATO")
    print(f"REPORT: {REPORT}")
    print(f"BYTE: {REPORT.stat().st_size}")
    print(f"SHA256: {sha(REPORT)}")

if __name__ == "__main__":
    main()
