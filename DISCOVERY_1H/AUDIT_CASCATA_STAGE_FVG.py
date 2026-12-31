from pathlib import Path
import ast
import hashlib
import re
import sys

ROOT = Path.home() / "DISCOVERY_1H"
OUT = ROOT / "AUDIT_CASCATA_STAGE_FVG.txt"

EXCLUDED = {
    ".git", "__pycache__", ".venv", "venv",
    "BACKUP", "backups", "node_modules"
}

TERMS = (
    "weekly", "1wk", "1w", "week", "settiman",
    "interval", "timeframe", "discovery",
    "market_data_hub", "fetch", "download",
    "get_data", "ohlcv", "dataframe", "bars",
    "pdf", "reportlab", "build_story",
    "canvas", "drawimage", "pagebreak",
    "fvg", "fair value gap", "mitigation",
    "stage analysis", "weinstein"
)

def sha256(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def excluded(path):
    return any(part in EXCLUDED or part.startswith("BACKUP_")
               for part in path.parts)

def add(report, value=""):
    report.append(str(value))

def inspect_python(path, report):
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source)
    except Exception as exc:
        add(report, f"ERRORE LETTURA/PARSING: {exc}")
        return

    lines = source.splitlines()
    hits = []

    for n, line in enumerate(lines, 1):
        low = line.lower()
        if any(term in low for term in TERMS):
            hits.append((n, line.strip()[:240]))

    if hits:
        add(report, f"\nFILE: {path.relative_to(ROOT)}")
        add(report, f"SHA256: {sha256(path)}")
        add(report, "RIGHE RILEVANTI:")
        for n, line in hits[:100]:
            add(report, f"  {n}: {line}")

    functions = []
    imports = []

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            name = node.name.lower()
            if any(k in name for k in (
                "fetch", "load", "get_data", "download",
                "weekly", "history", "analyze", "report",
                "pdf", "discovery", "market"
            )):
                functions.append(
                    f"{node.name}({', '.join(args)}) - riga {node.lineno}"
                )

        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            try:
                imports.append(ast.unparse(node))
            except Exception:
                pass

    if functions:
        add(report, "FUNZIONI CANDIDATE:")
        for item in functions[:60]:
            add(report, "  " + item)

    if imports and any(k in " ".join(imports).lower()
                       for k in ("discovery", "market", "reportlab", "pdf")):
        add(report, "IMPORT RILEVANTI:")
        for item in imports[:50]:
            if any(k in item.lower() for k in (
                "discovery", "market", "reportlab", "pdf"
            )):
                add(report, "  " + item)

def main():
    if not ROOT.is_dir():
        print(f"ERRORE: directory non trovata: {ROOT}")
        return 2

    report = []
    add(report, "AUDIT CASCATA STAGE ANALYSIS + FVG")
    add(report, "MODALITA: SOLA LETTURA")
    add(report, f"ROOT: {ROOT}")
    add(report, "NESSUN TICKER PREFISSATO")
    add(report, "NESSUN DOWNLOAD")
    add(report, "NESSUNA MODIFICA AI MODULI")
    add(report, "\n=== MODULI PYTHON ===")

    py_files = sorted(
        p for p in ROOT.rglob("*.py")
        if not excluded(p)
    )

    for path in py_files:
        inspect_python(path, report)

    add(report, "\n=== DATI DISPONIBILI: INVENTARIO ANONIMIZZATO ===")
    data_files = []
    for pattern in ("*.csv", "*.parquet", "*.feather", "*.json"):
        data_files.extend(ROOT.rglob(pattern))

    for path in sorted(set(data_files)):
        if excluded(path):
            continue
        try:
            size = path.stat().st_size
            suffix = path.suffix.lower()
            # Non stampa il nome del file, che potrebbe contenere un ticker.
            add(report, f"FORMATO={suffix} | BYTE={size} | PERCORSO RELATIVO PRESENTE")
            if suffix == ".csv":
                with path.open("r", encoding="utf-8-sig",
                               errors="replace") as f:
                    header = f.readline().strip()[:300]
                add(report, f"  COLONNE: {header}")
        except Exception as exc:
            add(report, f"ERRORE INVENTARIO: {exc}")

    add(report, "\n=== MODULI OBIETTIVO ===")
    for name in (
        "business_stage_analysis.py",
        "business_fvg_engine.py",
        "business_structure_engine.py",
        "business_pose_scoring.py",
        "business_fernand_oroscopo.py",
        "rdx_strategy_pro.py",
    ):
        p = ROOT / name
        add(report, f"{name}: {'PRESENTE' if p.is_file() else 'ASSENTE'}")
        if p.is_file():
            add(report, f"  SHA256: {sha256(p)}")

    text = "\n".join(report)
    OUT.write_text(text, encoding="utf-8")
    print(text)
    print(f"\nAUDIT SALVATO: {OUT}")
    print(f"BYTE: {OUT.stat().st_size}")
    print(f"SHA256: {sha256(OUT)}")
    print("\nESITO: RICOGNIZIONE COMPLETATA. NESSUN FILE DEL PROGETTO MODIFICATO.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
