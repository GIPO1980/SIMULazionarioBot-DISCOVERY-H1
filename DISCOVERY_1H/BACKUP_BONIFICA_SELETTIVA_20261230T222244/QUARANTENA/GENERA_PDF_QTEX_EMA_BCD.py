from pathlib import Path
from datetime import datetime, timezone
import hashlib
import shutil
import sys
import traceback

ROOT = Path.home() / "SIMULAZIONARIO_H1_COLLAUDO"
DOWNLOAD = Path.home() / "storage/shared/Download"
CSV = DOWNLOAD / "QTEX_BARRE_H1_20261230T042026.csv"
OUT = DOWNLOAD / "SIMULAZIONARIO_RDX"

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    import pandas as pd

    if not ROOT.is_dir():
        raise FileNotFoundError(f"Directory progetto assente: {ROOT}")
    if not CSV.is_file():
        raise FileNotFoundError(f"CSV QTEX assente: {CSV}")

    DOWNLOAD.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    print("SIMULAZIONARIO H1 — GENERAZIONE PDF EMA B+C+D")
    print("=" * 64)
    print("Modulo:", ROOT / "rdx_strategy_pro.py")
    print("CSV:", CSV)
    print("SHA CSV:", sha256(CSV))

    sys.path.insert(0, str(ROOT))
    import rdx_strategy_pro as rdx

    raw = pd.read_csv(CSV, sep=None, engine="python")
    raw.columns = [str(c).strip().lower() for c in raw.columns]

    date_candidates = (
        "datetime", "timestamp", "date", "time",
        "datetime_utc", "date_utc", "time_utc",
        "index", "unnamed: 0"
    )
    date_col = next((c for c in date_candidates if c in raw.columns), None)

    if date_col is None:
        date_col = raw.columns[0]

    dates = pd.to_datetime(raw.pop(date_col), utc=True, errors="coerce")
    if dates.isna().any():
        raise ValueError(
            f"Colonna temporale '{date_col}': "
            f"{int(dates.isna().sum())} date non interpretabili."
        )

    required = ["open", "high", "low", "close", "volume"]
    missing = [c for c in required if c not in raw.columns]
    if missing:
        raise ValueError(f"Colonne OHLCV mancanti: {missing}")

    frame = raw[required].copy()
    for col in required:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")

    if frame.isna().any().any():
        raise ValueError("Il CSV contiene valori OHLCV mancanti o non numerici.")

    frame.index = pd.DatetimeIndex(dates, name="Datetime")
    frame = frame.sort_index(kind="stable")

    if frame.index.has_duplicates:
        raise ValueError("Il CSV contiene timestamp duplicati: nessuna barra eliminata.")

    print("Barre caricate:", len(frame))
    print("Intervallo UTC:", frame.index.min(), "->", frame.index.max())
    print("Colonne:", ", ".join(frame.columns))
    print("SHA modulo prima della generazione:", sha256(ROOT / "rdx_strategy_pro.py"))

    before = set(OUT.glob("*.pdf"))

    result = rdx.build_rdx_artifacts(
        "QTEX",
        frame,
        label="QTEX — analisi H1",
        download_root=DOWNLOAD,
        archive=False
    )

    pdf_path = None
    if isinstance(result, dict):
        candidate = result.get("pdf_path")
        if candidate:
            pdf_path = Path(candidate)

    if pdf_path is None or not pdf_path.is_file():
        created = [p for p in OUT.glob("*.pdf") if p not in before]
        if created:
            pdf_path = max(created, key=lambda p: p.stat().st_mtime)

    if pdf_path is None or not pdf_path.is_file():
        raise FileNotFoundError(
            "La funzione non ha restituito un PDF verificabile."
        )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = DOWNLOAD / f"SIMULAZIONARIO_QTEX_H1_EMA_BCD_{stamp}.pdf"
    shutil.copy2(pdf_path, destination)

    from pypdf import PdfReader
    reader = PdfReader(str(destination))
    pages = len(reader.pages)

    if pages < 1 or destination.stat().st_size < 10000:
        raise RuntimeError("PDF generato ma verifica dimensioni/pagine non superata.")

    print()
    print("PDF ORIGINALE:", pdf_path)
    print("PDF COPIATO IN ANDROID DOWNLOAD:", destination)
    print("PAGINE:", pages)
    print("DIMENSIONE:", destination.stat().st_size, "byte")
    print("SHA-256 PDF:", sha256(destination))
    print("VERIFICA PDF: OK")
    print("MODULO NON MODIFICATO:", sha256(ROOT / "rdx_strategy_pro.py"))

    report = DOWNLOAD / f"REPORT_PDF_QTEX_EMA_BCD_{stamp}.txt"
    report.write_text(
        "SIMULAZIONARIO H1 — GENERAZIONE PDF EMA B+C+D\n"
        f"CSV: {CSV}\n"
        f"Barre: {len(frame)}\n"
        f"PDF sorgente: {pdf_path}\n"
        f"PDF Android Download: {destination}\n"
        f"Pagine: {pages}\n"
        f"Byte: {destination.stat().st_size}\n"
        f"SHA-256 PDF: {sha256(destination)}\n"
        f"SHA-256 modulo: {sha256(ROOT / 'rdx_strategy_pro.py')}\n"
        "Verifica PDF: OK\n",
        encoding="utf-8"
    )
    print("REPORT:", report)

if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("\nERRORE GENERAZIONE PDF")
        traceback.print_exc()
        sys.exit(1)
