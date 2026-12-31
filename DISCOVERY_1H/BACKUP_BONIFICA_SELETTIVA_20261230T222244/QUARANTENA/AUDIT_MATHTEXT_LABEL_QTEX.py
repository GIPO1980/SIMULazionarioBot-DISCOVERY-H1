import os
import sys
import glob
import hashlib
import logging
import traceback
import warnings
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path.home() / "SIMULAZIONARIO_H1_COLLAUDO"
OUT = Path.home() / "storage/shared/Download"
STAMP = datetime.now().strftime("%Y%m%dT%H%M%S")
REPORT = OUT / f"AUDIT_MATHTEXT_LABEL_QTEX_{STAMP}.txt"
JOB = ROOT / f"AUDIT_MATHTEXT_TEMP_{STAMP}"

sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))

lines = []
events = []
active_artist = [None]
errors = []

def out(*values):
    lines.append(" ".join(str(v) for v in values))

def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def record_mathtext(text, prop, ismath, dpi):
    artist = active_artist[0]
    entry = {
        "testo_passato_a_MathText": str(text),
        "ismath": repr(ismath),
        "dpi": dpi,
        "tipo_artista": type(artist).__name__ if artist else "NON_ASSOCIATO",
        "testo_artista": "",
        "asse": "NON_ASSOCIATO",
        "figura": "NON_ASSOCIATA",
    }

    if artist is not None:
        try:
            entry["testo_artista"] = artist.get_text()
        except Exception:
            pass

        try:
            ax = artist.axes
            if ax is not None:
                fig = ax.figure
                index = fig.axes.index(ax) + 1
                entry["figura"] = (
                    f"Figura {fig.number}, asse {index}, "
                    f"dimensioni {fig.get_size_inches().tolist()}"
                )

                if artist is ax.xaxis.label:
                    entry["asse"] = "ETICHETTA ASSE X"
                elif artist is ax.yaxis.label:
                    entry["asse"] = "ETICHETTA ASSE Y"
                elif artist is ax.title:
                    entry["asse"] = "TITOLO ASSE"
                else:
                    entry["asse"] = (
                        f"Altro testo asse {index}; "
                        f"titolo={ax.get_title()!r}; "
                        f"xlabel={ax.get_xlabel()!r}; "
                        f"ylabel={ax.get_ylabel()!r}"
                    )
        except Exception as exc:
            entry["asse"] = f"Errore associazione: {exc}"

    try:
        entry["fontfamily"] = prop.get_family()
        entry["fontweight"] = prop.get_weight()
        entry["fontstyle"] = prop.get_style()
        entry["fontsize"] = prop.get_size_in_points()
        entry["fontname"] = prop.get_name()
    except Exception as exc:
        entry["errore_proprieta_font"] = str(exc)

    events.append(entry)

def main():
    JOB.mkdir(parents=True, exist_ok=True)

    out("SIMULAZIONARIO — AUDIT MATHTEXT / ETICHETTE QTEX")
    out("=" * 76)
    out("Ora UTC:", datetime.now(timezone.utc).isoformat())
    out("Progetto:", ROOT)
    out("Cartella temporanea:", JOB)
    out()

    modules = [
        ROOT / "rdx_strategy_pro.py",
        ROOT / "numeric_format_H1.py",
        ROOT / "discovery_H1_data.py",
    ]

    before = {}
    for p in modules:
        if not p.is_file():
            raise RuntimeError(f"Modulo mancante: {p}")
        before[p.name] = sha(p)
        out("SHA PRIMA", p.name, before[p.name])

    csv_files = sorted(
        glob.glob(str(OUT / "QTEX_BARRE_H1_*.csv")),
        key=os.path.getmtime
    )
    if not csv_files:
        raise RuntimeError("CSV QTEX non trovato in Download.")

    csv_path = Path(csv_files[-1])
    out()
    out("CSV riutilizzato:", csv_path)
    out("SHA CSV:", sha(csv_path))

    import pandas as pd
    frame = pd.read_csv(csv_path)

    if "Datetime" not in frame.columns:
        raise RuntimeError(
            "Nel CSV non è presente la colonna Datetime."
        )

    # Ricostruzione dell'indice temporale richiesto da RDX.
    timestamps = pd.to_datetime(
        frame["Datetime"],
        utc=True,
        errors="raise"
    )
    frame = frame.drop(columns=["Datetime"])
    frame.index = pd.DatetimeIndex(timestamps, name="Datetime")

    rename = {
        "open": "Open",
        "high": "High",
        "low": "Low",
        "close": "Close",
        "volume": "Volume",
    }
    frame = frame.rename(columns=rename)

    required = ["Open", "High", "Low", "Close", "Volume"]
    missing = [c for c in required if c not in frame.columns]
    if missing:
        raise RuntimeError(f"Colonne OHLCV mancanti: {missing}")

    if not isinstance(frame.index, pd.DatetimeIndex):
        raise RuntimeError("Indice temporale non valido.")
    if frame.index.has_duplicates:
        raise RuntimeError("Indice temporale con duplicati.")
    if not frame.index.is_monotonic_increasing:
        frame = frame.sort_index()

    out("Barre:", len(frame))
    out("Indice:", type(frame.index).__name__)
    out("Prima barra:", frame.index[0])
    out("Ultima barra:", frame.index[-1])
    out("Colonne:", list(frame.columns))

    import matplotlib
    matplotlib.use("Agg")

    import matplotlib.text as mpl_text

    out()
    out("CONFIGURAZIONE MATPLOTLIB")
    out("Versione:", matplotlib.__version__)

    for key in (
        "font.family",
        "font.sans-serif",
        "font.weight",
        "mathtext.fontset",
        "mathtext.default",
        "mathtext.fallback",
        "text.usetex",
    ):
        try:
            out(key, "=", repr(matplotlib.rcParams[key]))
        except Exception as exc:
            out(key, "=", f"NON DISPONIBILE: {exc}")

    original_layout = mpl_text.Text._get_layout
    original_metrics = mpl_text._get_text_metrics_with_cache

    def traced_layout(self, renderer):
        previous = active_artist[0]
        active_artist[0] = self
        try:
            return original_layout(self, renderer)
        finally:
            active_artist[0] = previous

    def traced_metrics(*args, **kwargs):
        # Firma Matplotlib 3.11:
        # renderer, text, prop, ismath=..., dpi=...

        if len(args) >= 3:
            text_value = args[1]
            prop = args[2]
        else:
            text_value = kwargs.get("s", kwargs.get("text", ""))
            prop = kwargs.get("prop")

        ismath = kwargs.get(
            "ismath",
            args[3] if len(args) > 3 else False
        )

        dpi = kwargs.get(
            "dpi",
            args[4] if len(args) > 4 else None
        )

        record_mathtext(text_value, prop, ismath, dpi)

        # Passaggio originale senza alterare gli argomenti
        return original_metrics(*args, **kwargs)

    mpl_text.Text._get_layout = traced_layout
    mpl_text._get_text_metrics_with_cache = traced_metrics

    class Capture(logging.Handler):
        def emit(self, record):
            msg = self.format(record)
            if "findfont" in msg.lower() or "font weight" in msg.lower():
                events.append({
                    "warning_font": msg,
                    "logger": record.name,
                    "file": record.pathname,
                    "linea": record.lineno,
                })

    handler = Capture()
    handler.setLevel(logging.WARNING)
    logging.getLogger("matplotlib").addHandler(handler)

    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")

            import rdx_strategy_pro as rdx

            out()
            out("Modulo RDX:", rdx.__file__)
            if Path(rdx.__file__).resolve().parent != ROOT.resolve():
                raise RuntimeError("Import RDX da directory inattesa.")

            out()
            out("GENERAZIONE PDF TEMPORANEO")

            artifacts = rdx.build_rdx_artifacts(
                "QTEX",
                frame,
                label="QTEX",
                download_root=str(JOB),
                archive=False,
            )

            if not isinstance(artifacts, dict):
                raise RuntimeError("Risultato generatore non valido.")

            pdf_value = artifacts.get("pdf_path")
            if not pdf_value:
                raise RuntimeError("pdf_path assente dal risultato.")

            pdf = Path(pdf_value)
            if not pdf.is_file():
                raise RuntimeError(f"PDF non trovato: {pdf}")

            out("PDF:", pdf)
            out("Dimensione:", pdf.stat().st_size)
            out("SHA256:", sha(pdf))

            from pypdf import PdfReader
            reader = PdfReader(str(pdf), strict=True)
            out("Pagine PDF:", len(reader.pages))

            out()
            out("WARNING PYTHON")
            if not caught:
                out("Nessun warning Python.")
            for w in caught:
                out(
                    type(w.message).__name__,
                    str(w.message),
                    "file=", w.filename,
                    "riga=", w.lineno
                )

    finally:
        mpl_text.Text._get_layout = original_layout
        mpl_text._get_text_metrics_with_cache = original_metrics
        logging.getLogger("matplotlib").removeHandler(handler)

    out()
    out("TESTI ED ETICHETTE INTERCETTATI — MATHTEXT E TESTO NORMALE")
    out("=" * 76)

    if not events:
        out("Nessun evento MathText o warning font intercettato.")
    else:
        for i, item in enumerate(events, 1):
            out()
            out(f"EVENTO {i}")
            for key, value in item.items():
                out(f"{key}:", repr(value))

    out()
    out("SHA MODULI DOPO LA PROVA")
    for p in modules:
        after = sha(p)
        out(p.name, after)
        if before[p.name] != after:
            errors.append(f"SHA modificato: {p.name}")

    out()
    if errors:
        out("ESITO: ERRORI")
        for e in errors:
            out("-", e)
    else:
        out("ESITO: AUDIT COMPLETATO")
        out("I tre moduli del progetto sono rimasti invariati.")

try:
    main()
except Exception:
    lines.append("")
    lines.append("ERRORE AUDIT:")
    lines.append(traceback.format_exc())
finally:
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print("\nREPORT:", REPORT)
    print("SHA REPORT:", sha(REPORT))
