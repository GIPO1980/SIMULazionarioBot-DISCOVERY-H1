from pathlib import Path
import hashlib
import re
import sys

ROOT = Path.home() / "DISCOVERY_1H"
REPORT = ROOT / "AUDIT_ABBINAMENTO_PALETTE_BUSINESS.txt"

FILES = [
    ROOT / "rdx_strategy_pro.py",
    ROOT / "business_visual_style.py",
    ROOT / "business_structure_engine.py",
    ROOT / "business_pose_scoring.py",
    ROOT / "business_fernand_oroscopo.py",
]

PATTERNS = {
    "GENERAZIONE PDF": re.compile(
        r"Paragraph|drawString|drawCentredString|drawRightString|"
        r"drawOn|SimpleDocTemplate|BaseDocTemplate|reportlab|"
        r"KeepTogether|Table\("
    ),
    "COLORI E STILI": re.compile(
        r"setFillColor|setStrokeColor|textColor|"
        r"HexColor|Color\(|colors\.|"
        r"ParagraphStyle|BUSINESS.*COLOR|"
        r"BULLISH|BEARISH|NEUTRAL|"
        r"VERDE|ROSSO|GIALLO",
        re.I
    ),
    "INDICATORI E INTERPRETAZIONI": re.compile(
        r"EMA|RSI|MACD|ATR|FIBONACCI|"
        r"TRENDLINE|TREND_LINE|BULLISH|BEARISH|"
        r"RIALZ|RIBASS|NEUTR|CONFERM|"
        r"SUPPORT|RESIST|BREAKOUT|RETEST",
        re.I
    ),
    "TESTI DEL REPORT": re.compile(
        r"story|comment|interpret|analys|"
        r"descri|segnal|evidenz|scenario|"
        r"conclusion|summary",
        re.I
    ),
}

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    if not ROOT.is_dir():
        raise SystemExit(f"ERRORE: directory assente: {ROOT}")

    output = []
    output.append("AUDIT ABBINAMENTO PALETTE BUSINESS")
    output.append("MODALITA: SOLA LETTURA")
    output.append(f"ROOT: {ROOT}")
    output.append("")

    for path in FILES:
        output.append("=" * 90)
        output.append(f"FILE: {path}")
        if not path.is_file():
            output.append("STATO: ASSENTE")
            continue

        lines = path.read_text(
            encoding="utf-8", errors="replace"
        ).splitlines()

        output.append(f"STATO: PRESENTE")
        output.append(f"BYTE: {path.stat().st_size}")
        output.append(f"SHA256: {sha(path)}")
        output.append(f"RIGHE: {len(lines)}")

        for category, pattern in PATTERNS.items():
            hits = [
                i for i, line in enumerate(lines)
                if pattern.search(line)
            ]
            output.append("")
            output.append(f"--- {category}: {len(hits)} corrispondenze ---")

            if not hits:
                output.append("NESSUNA CORRISPONDENZA")
                continue

            selected = set()
            for i in hits:
                for j in range(max(0, i - 2), min(len(lines), i + 3)):
                    selected.add(j)

            previous = -2
            for i in sorted(selected):
                if i > previous + 1:
                    output.append("...")
                output.append(f"{i+1:5d}: {lines[i]}")
                previous = i

    output.append("")
    output.append("=" * 90)
    output.append("CONTROLLO PDF NETFLIX")

    pdf_dir = (
        Path.home() / "storage/shared/Download/SIMULAZIONARIO_RDX"
    )
    pdfs = sorted(
        pdf_dir.glob("RDX_NFLX_H1_*_REPORT_COMPLETO.pdf"),
        key=lambda p: p.stat().st_mtime,
        reverse=True
    ) if pdf_dir.is_dir() else []

    if not pdfs:
        output.append("PDF NETFLIX H1 NON TROVATO")
    else:
        pdf = pdfs[0]
        output.append(f"PDF: {pdf}")
        output.append(f"BYTE: {pdf.stat().st_size}")
        output.append(f"SHA256: {sha(pdf)}")

        try:
            from pypdf import PdfReader
            reader = PdfReader(str(pdf))
            output.append(f"PAGINE: {len(reader.pages)}")
            for n, page in enumerate(reader.pages, 1):
                if n <= 3 or n > len(reader.pages) - 3:
                    txt = (page.extract_text() or "").replace("\n", " ")
                    output.append(
                        f"PAGINA {n}: {txt[:900]}"
                    )
        except Exception as exc:
            output.append(f"LETTURA PDF NON RIUSCITA: {exc}")

    REPORT.write_text("\n".join(output), encoding="utf-8")
    print("AUDIT COMPLETATO — NESSUN FILE SORGENTE MODIFICATO")
    print(f"RAPPORTO: {REPORT}")
    print(f"BYTE RAPPORTO: {REPORT.stat().st_size}")
    print(f"SHA256 RAPPORTO: {sha(REPORT)}")

if __name__ == "__main__":
    main()
