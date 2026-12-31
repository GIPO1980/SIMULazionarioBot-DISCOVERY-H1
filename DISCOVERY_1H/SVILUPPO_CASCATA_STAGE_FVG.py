from pathlib import Path
import os, sys, json, hashlib, shutil, traceback, importlib.util
from datetime import datetime, timezone

ROOT = Path.home() / "DISCOVERY_1H"
DOWNLOAD = Path.home() / "storage/shared/Download/SIMULAZIONARIO_RDX"
CSV_H1 = DOWNLOAD / "NFLX_BARRE_H1_20261230T203502Z.csv"
OUT = ROOT / "COLLAUDO_STAGE_FVG"
REPORT = OUT / "REPORT_STAGE_FVG.txt"
BACKUP = ROOT / ("BACKUP_STAGE_FVG_" + datetime.now().strftime("%Y%m%dT%H%M%S"))
FILES = ["business_stage_analysis.py", "business_fvg_engine.py"]

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

def stop(msg):
    print("\nPRE-FLIGHT BLOCCATO:", msg)
    print("Nessuna modifica effettuata.")
    raise SystemExit(2)

print("=" * 68)
print("BUSINESS - SVILUPPO A CASCATA STAGE ANALYSIS + FVG")
print("Percorso:", ROOT)
print("=" * 68)

if not ROOT.is_dir():
    stop("Cartella ~/DISCOVERY_1H non trovata.")
if Path.cwd().resolve() != ROOT.resolve():
    stop("Eseguire lo script dalla cartella ~/DISCOVERY_1H.")
for name in ("rdx_strategy_pro.py", "business_structure_engine.py",
             "business_fernand_oroscopo.py", "business_pose_scoring.py"):
    if not (ROOT / name).is_file():
        stop("Modulo protetto mancante: " + name)

try:
    import pandas as pd
    import numpy as np
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
except Exception as e:
    stop("Dipendenza Python non disponibile: " + repr(e))

# Inventario di protezione: i file esistenti non vengono modificati.
protected = [
    "rdx_strategy_pro.py",
    "business_structure_engine.py",
    "business_fernand_oroscopo.py",
    "business_pose_scoring.py",
    "business_visual_style.py",
    "rdx_H1_structure.py",
    "TB_MATTINO.png",
    "TB_MATTINO.webp",
]
protected_hashes = {}
for rel in protected:
    p = ROOT / rel
    if p.is_file():
        protected_hashes[rel] = sha(p)

pose_dirs = list(ROOT.rglob("ZODIAC_PREVIEW"))
pose_hashes = {}
for d in pose_dirs:
    for p in d.rglob("*"):
        if p.is_file() and p.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg"):
            pose_hashes[str(p.relative_to(ROOT))] = sha(p)

unique_pose_hashes = set(pose_hashes.values())
if len(unique_pose_hashes) < 12:
    stop("Non sono state verificate almeno 12 pose originali distinte. "
         "Nessun file è stato modificato.")

if not CSV_H1.is_file():
    stop("CSV H1 Netflix già acquisito non trovato: " + str(CSV_H1))

try:
    h1 = pd.read_csv(CSV_H1)
except Exception as e:
    stop("CSV H1 illeggibile: " + repr(e))

if len(h1) < 100:
    stop("CSV H1 con meno di 100 barre.")
cols = {str(c).strip().lower(): c for c in h1.columns}
time_col = next((cols[k] for k in ("datetime", "timestamp", "date", "time") if k in cols), None)
if time_col is None:
    stop("Colonna temporale non riconosciuta nel CSV.")
for k in ("open", "high", "low", "close", "volume"):
    if k not in cols:
        stop("Colonna mancante nel CSV: " + k)

# Verifica dati senza modificarli.
h1[time_col] = pd.to_datetime(h1[time_col], utc=True, errors="coerce")
for k in ("open", "high", "low", "close", "volume"):
    h1[cols[k]] = pd.to_numeric(h1[cols[k]], errors="coerce")
h1 = h1.dropna(subset=[time_col, cols["open"], cols["high"],
                       cols["low"], cols["close"]]).sort_values(time_col)
if h1[time_col].duplicated().any():
    stop("Il CSV contiene timestamp duplicati.")
if (h1[cols["high"]] < h1[cols["low"]]).any():
    stop("OHLC non coerenti: massimo inferiore al minimo.")

print("PRE-FLIGHT OK")
print("Barre H1 verificate:", len(h1))
print("Pose originali distinte:", len(unique_pose_hashes))
print("File protetti inventariati:", len(protected_hashes))
print("Matplotlib:", matplotlib.__version__)
print("Nota: Stage userà input settimanale esplicito; non verrà spacciato "
      "un aggregato H1 per un feed settimanale autentico.")

STAGE_CODE = r'''
"""Motore autonomo Stage Analysis BUSINESS. Nessun download e nessuna dipendenza RDX."""
from __future__ import annotations
import numpy as np
import pandas as pd

REQUIRED = ("open", "high", "low", "close", "volume")

def _validate(frame):
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("È richiesto un DataFrame pandas.")
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise ValueError("Colonne mancanti: " + ", ".join(missing))
    if len(frame) < 35:
        raise ValueError("Servono almeno 35 barre settimanali chiuse.")
    f = frame.copy(deep=True)
    f = f.sort_index()
    if f.index.has_duplicates:
        raise ValueError("Indice temporale duplicato.")
    for c in REQUIRED:
        f[c] = pd.to_numeric(f[c], errors="coerce")
    if f[list(REQUIRED)].isna().any().any():
        raise ValueError("OHLCV contiene valori mancanti o non numerici.")
    if (f["high"] < f["low"]).any():
        raise ValueError("OHLC non coerenti.")
    if (f["volume"] < 0).any():
        raise ValueError("Volume negativo.")
    return f

def analyze_stage(weekly, benchmark=None, market=None, config=None):
    """Analizza solo le barre settimanali chiuse fornite dal chiamante.

    benchmark: DataFrame settimanale del benchmark, se disponibile.
    market: dizionario opzionale con stato del mercato generale.
    """
    cfg = {"ma_period": 30, "slope_period": 4,
           "flat_slope_pct": 0.35, "trend_slope_pct": 0.50,
           "near_ma_pct": 3.0, "breakout_lookback": 13}
    if config:
        cfg.update(config)
    f = _validate(weekly)
    f["ma30"] = f["close"].rolling(int(cfg["ma_period"])).mean()
    f["ma30_slope_pct"] = (
        f["ma30"].pct_change(int(cfg["slope_period"])) * 100.0
    )
    f["volume_avg10"] = f["volume"].rolling(10).mean()
    f["range_high13"] = f["high"].shift(1).rolling(
        int(cfg["breakout_lookback"])).max()
    f["range_low13"] = f["low"].shift(1).rolling(
        int(cfg["breakout_lookback"])).min()

    last = f.iloc[-1]
    if pd.isna(last["ma30"]) or pd.isna(last["ma30_slope_pct"]):
        raise ValueError("Storico insufficiente per MA30 e pendenza.")

    close = float(last["close"])
    ma = float(last["ma30"])
    slope = float(last["ma30_slope_pct"])
    distance = (close / ma - 1.0) * 100.0 if ma else np.nan
    near = abs(distance) <= float(cfg["near_ma_pct"])
    flat = abs(slope) <= float(cfg["flat_slope_pct"])
    up = slope >= float(cfg["trend_slope_pct"])
    down = slope <= -float(cfg["trend_slope_pct"])
    above = close > ma
    below = close < ma

    # Stage 1/3 richiedono un contesto laterale e non vengono dedotti
    # da una singola candela o da un semplice incrocio.
    prior = f.iloc[-27:-1]
    prior_return = ((float(prior["close"].iloc[-1]) /
                     float(prior["close"].iloc[0])) - 1.0) * 100.0
    range_pct = ((float(prior["high"].max()) /
                  float(prior["low"].min())) - 1.0) * 100.0
    vol_ratio = (float(last["volume"]) / float(last["volume_avg10"])
                 if pd.notna(last["volume_avg10"]) and last["volume_avg10"] > 0
                 else None)
    breakout = (pd.notna(last["range_high13"]) and
                close > float(last["range_high13"]))
    breakdown = (pd.notna(last["range_low13"]) and
                 close < float(last["range_low13"]))

    stage = "IN_ATTESA_DI_CONFERMA"
    confidence = "BASSA"
    reason = "Le condizioni non consentono una classificazione sufficientemente chiara."

    if above and up:
        stage, confidence = "STAGE_2", "MEDIA"
        reason = "Prezzo sopra la media a 30 settimane e media con pendenza positiva."
        if breakout and vol_ratio is not None and vol_ratio >= 1.20:
            confidence = "ALTA"
            reason += " Rottura dei massimi precedenti accompagnata da volume superiore alla media."
    elif below and down:
        stage, confidence = "STAGE_4", "MEDIA"
        reason = "Prezzo sotto la media a 30 settimane e media con pendenza negativa."
        if breakdown and vol_ratio is not None and vol_ratio >= 1.20:
            confidence = "ALTA"
            reason += " Rottura dei minimi precedenti accompagnata da volume superiore alla media."
    elif near and flat and range_pct <= 18.0:
        if prior_return > 8.0:
            stage, confidence = "STAGE_3", "MEDIA"
            reason = "Dopo una precedente fase positiva, prezzo e media si appiattiscono: possibile distribuzione."
        elif abs(prior_return) <= 12.0:
            stage, confidence = "STAGE_1", "MEDIA"
            reason = "Prezzo vicino alla media piatta e struttura laterale: possibile fase di accumulazione."
    elif near or (above and not up) or (below and not down):
        reason = "Fase di transizione: servono ulteriori chiusure settimanali per confermare la direzione."

    rs = {"available": False, "relative_performance_pct": None,
          "description": "Forza relativa non disponibile: benchmark settimanale non fornito."}
    if benchmark is not None:
        b = _validate(benchmark)
        aligned = pd.concat([f["close"].rename("asset"),
                             b["close"].rename("benchmark")], axis=1).dropna()
        if len(aligned) >= 27:
            asset_perf = (aligned["asset"].iloc[-1] /
                          aligned["asset"].iloc[-27] - 1.0) * 100.0
            bench_perf = (aligned["benchmark"].iloc[-1] /
                          aligned["benchmark"].iloc[-27] - 1.0) * 100.0
            diff = float(asset_perf - bench_perf)
            rs = {"available": True, "relative_performance_pct": diff,
                  "description": ("Forza relativa superiore al benchmark."
                                  if diff > 0 else
                                  "Forza relativa inferiore al benchmark.")}

    market_info = market or {
        "available": False,
        "description": "Filtro del mercato generale non disponibile: indice di riferimento non fornito."
    }
    descriptions = {
        "STAGE_1": {
            "what": "Possibile costruzione di una base laterale.",
            "indicators": "Prezzo vicino alla media a 30 settimane e pendenza contenuta.",
            "meaning": "La precedente pressione direzionale può essersi esaurita; l'accumulazione non è dimostrata dalla sola lateralità.",
            "watch": "Volumi nelle fasi di rialzo, tenuta dei supporti e rottura confermata dei massimi della base.",
            "avoid": "Anticipare il breakout o interpretare ogni rimbalzo come inizio di un trend.",
        },
        "STAGE_2": {
            "what": "Fase potenziale di avanzamento del trend.",
            "indicators": "Prezzo sopra la media a 30 settimane e media inclinata verso l'alto.",
            "meaning": "La struttura è coerente con una fase rialzista; la qualità dipende da continuità, volumi e forza relativa.",
            "watch": "Tenuta della media, massimi/minimi crescenti, volumi sulle rotture e comportamento del benchmark.",
            "avoid": "Inseguire prezzi estesi o considerare ogni pullback un'inversione.",
        },
        "STAGE_3": {
            "what": "Possibile transizione da avanzamento a distribuzione.",
            "indicators": "Dopo un precedente movimento positivo, prezzo e media si appiattiscono.",
            "meaning": "Il trend precedente può perdere slancio, ma la distribuzione richiede conferme.",
            "watch": "Perdita della media, minimi decrescenti, fallimenti dei breakout e volume nelle discese.",
            "avoid": "Dare per certa l'inversione prima della rottura della struttura.",
        },
        "STAGE_4": {
            "what": "Fase potenziale di declino.",
            "indicators": "Prezzo sotto la media a 30 settimane e media inclinata verso il basso.",
            "meaning": "La struttura è coerente con debolezza persistente; i rimbalzi possono restare correttivi.",
            "watch": "Resistenze, mancati recuperi della media, minimi decrescenti e forza relativa.",
            "avoid": "Confondere un rimbalzo tecnico con una nuova fase rialzista.",
        },
        "IN_ATTESA_DI_CONFERMA": {
            "what": "Configurazione transitoria o non sufficientemente definita.",
            "indicators": "Prezzo, media e pendenza non presentano una combinazione univoca.",
            "meaning": "Forzare una classificazione aumenterebbe il rischio di letture fuorvianti.",
            "watch": "Nuove chiusure settimanali, pendenza della media e rottura della struttura.",
            "avoid": "Attribuire uno Stage definitivo a segnali isolati.",
        },
    }
    return {
        "stage": stage, "confidence": confidence, "reason": reason,
        "as_of": str(f.index[-1]), "close": close, "ma30": ma,
        "distance_from_ma_pct": float(distance),
        "ma30_slope_pct": slope, "volume_ratio": vol_ratio,
        "breakout": bool(breakout), "breakdown": bool(breakdown),
        "relative_strength": rs, "market_context": market_info,
        "descriptions": descriptions[stage],
        "methodology": "Euristica configurabile ispirata alla Stage Analysis; non è una classificazione canonica automatica di Weinstein.",
        "weekly_bars_used": len(f),
    }

def plot_stage_chart(weekly, result, output_path, max_bars=80):
    import matplotlib.pyplot as plt
    f = _validate(weekly).tail(max_bars).copy()
    f["ma30"] = f["close"].rolling(30).mean()
    fig, ax = plt.subplots(figsize=(13, 7))
    x = np.arange(len(f))
    for i, (_, r) in enumerate(f.iterrows()):
        up = r["close"] >= r["open"]
        color = "#16A34A" if up else "#B91C1C"
        ax.vlines(i, r["low"], r["high"], color=color, linewidth=1)
        bottom = min(r["open"], r["close"])
        height = max(abs(r["close"] - r["open"]), abs(r["close"]) * 0.00015)
        ax.add_patch(plt.Rectangle((i - .30, bottom), .60, height,
                                   facecolor=color, edgecolor=color, alpha=.85))
    ax.plot(x, f["ma30"], color="#EAB308", linewidth=2.2, label="Media 30 settimane")
    ax.set_title("BUSINESS · STAGE ANALYSIS · " + result["stage"])
    ax.set_ylabel("Prezzo")
    ax.grid(alpha=.18)
    ax.legend(loc="best")
    ticks = np.linspace(0, len(f)-1, min(8, len(f)), dtype=int)
    ax.set_xticks(ticks)
    ax.set_xticklabels([str(f.index[i])[:10] for i in ticks], rotation=25, ha="right")
    fig.tight_layout()
    fig.savefig(output_path, dpi=160, bbox_inches="tight")
    plt.close(fig)
    return str(output_path)
'''

FVG_CODE = r'''
"""Motore autonomo Fair Value Gap BUSINESS. Nessun download e nessuna dipendenza RDX."""
from __future__ import annotations
import numpy as np
import pandas as pd

REQUIRED = ("open", "high", "low", "close", "volume")

def _validate(frame):
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("È richiesto un DataFrame pandas.")
    missing = [c for c in REQUIRED if c not in frame.columns]
    if missing:
        raise ValueError("Colonne mancanti: " + ", ".join(missing))
    if len(frame) < 3:
        raise ValueError("Servono almeno tre barre chiuse.")
    f = frame.copy(deep=True).sort_index()
    if f.index.has_duplicates:
        raise ValueError("Timestamp duplicati.")
    for c in REQUIRED:
        f[c] = pd.to_numeric(f[c], errors="coerce")
    if f[list(REQUIRED)].isna().any().any():
        raise ValueError("OHLCV contiene valori mancanti o non numerici.")
    if (f["high"] < f["low"]).any():
        raise ValueError("OHLC non coerenti.")
    return f

def analyze_fvg(frame, min_gap_pct=0.0, max_zones=100):
    """Rileva FVG a tre barre. L'ultima barra fornita deve essere chiusa.

    Bullish: low della terza barra > high della prima.
    Bearish: high della terza barra < low della prima.
    La mitigazione usa le ombre; l'invalidazione usa la chiusura oltre il bordo opposto.
    """
    f = _validate(frame)
    zones = []
    for i in range(2, len(f)):
        first, third = f.iloc[i-2], f.iloc[i]
        direction = None
        if float(third["low"]) > float(first["high"]):
            direction = "BULLISH"
            lower, upper = float(first["high"]), float(third["low"])
        elif float(third["high"]) < float(first["low"]):
            direction = "BEARISH"
            lower, upper = float(third["high"]), float(first["low"])
        if direction is None:
            continue
        width = upper - lower
        midpoint = (upper + lower) / 2.0
        gap_pct = width / midpoint * 100.0 if midpoint else 0.0
        if gap_pct < float(min_gap_pct):
            continue

        fill = 0.0
        status = "APERTO"
        invalidated_at = None
        # Solo barre successive alla terza candela aggiornano lo stato.
        for j in range(i + 1, len(f)):
            bar = f.iloc[j]
            if direction == "BULLISH":
                penetration = min(max(upper - float(bar["low"]), 0.0), width)
                fill = max(fill, penetration / width * 100.0)
                invalid = float(bar["close"]) < lower
                full = float(bar["low"]) <= lower
            else:
                penetration = min(max(float(bar["high"]) - lower, 0.0), width)
                fill = max(fill, penetration / width * 100.0)
                invalid = float(bar["close"]) > upper
                full = float(bar["high"]) >= upper
            if invalid:
                status = "INVALIDATO"
                invalidated_at = str(f.index[j])
                break
            if full:
                status = "COMPLETAMENTE_MITIGATO"
                break
            if fill > 0:
                status = "PARZIALMENTE_MITIGATO"

        current = float(f["close"].iloc[-1])
        if direction == "BULLISH":
            distance = max(current - upper, 0.0) if current > upper else (
                max(lower - current, 0.0) if current < lower else 0.0)
        else:
            distance = max(lower - current, 0.0) if current < lower else (
                max(current - upper, 0.0) if current > upper else 0.0)
        distance_pct = distance / current * 100.0 if current else None
        zones.append({
            "direction": direction, "lower": lower, "upper": upper,
            "width": width, "midpoint": midpoint, "gap_pct": gap_pct,
            "formed_at": str(f.index[i]), "status": status,
            "mitigation_pct": min(fill, 100.0),
            "invalidated_at": invalidated_at,
            "current_price": current, "distance": distance,
            "distance_pct": distance_pct,
        })
    zones.sort(key=lambda z: z["formed_at"])
    # Le zone sono mantenute anche se mitigate/invalidate per trasparenza storica.
    return {"zones": zones[-int(max_zones):], "count": len(zones),
            "as_of": str(f.index[-1]), "current_price": float(f["close"].iloc[-1]),
            "timeframe_note": "Timeframe determinato dai dati forniti; nessun download effettuato."}

def plot_fvg_chart(frame, result, output_path, max_bars=180):
    import matplotlib.pyplot as plt
    f = _validate(frame).tail(max_bars).copy()
    fig, ax = plt.subplots(figsize=(14, 8))
    x = np.arange(len(f))
    for i, (_, r) in enumerate(f.iterrows()):
        up = r["close"] >= r["open"]
        color = "#16A34A" if up else "#B91C1C"
        ax.vlines(i, r["low"], r["high"], color=color, linewidth=1)
        bottom = min(r["open"], r["close"])
        height = max(abs(r["close"] - r["open"]), abs(r["close"]) * .00015)
        ax.add_patch(plt.Rectangle((i-.30, bottom), .60, height,
                                   facecolor=color, edgecolor=color, alpha=.85))
    start = max(0, len(frame) - len(f))
    for z in result["zones"]:
        try:
            formed = pd.Timestamp(z["formed_at"])
            loc = frame.index.get_loc(formed)
            if isinstance(loc, slice):
                loc = loc.start
            xpos = int(loc) - start
        except Exception:
            continue
        if xpos < 0 or xpos >= len(f):
            continue
        bullish = z["direction"] == "BULLISH"
        color = "#16A34A" if bullish else "#B91C1C"
        alpha = .16 if z["status"] == "APERTO" else .08
        linestyle = "--" if z["status"] == "INVALIDATO" else "-"
        ax.add_patch(plt.Rectangle(
            (xpos, z["lower"]), len(f)-1-xpos, z["upper"]-z["lower"],
            facecolor=color, edgecolor=color, linewidth=1.5,
            linestyle=linestyle, alpha=alpha, zorder=1))
        ax.hlines([z["lower"], z["upper"]], xpos, len(f)-1,
                  colors=color, linestyles=linestyle, linewidth=.9, alpha=.9)
        ax.text(len(f)-1, z["upper"],
                f' {z["direction"]} sup. {z["upper"]:.3f}',
                color=color, fontsize=7, va="bottom", ha="left")
        ax.text(len(f)-1, z["lower"],
                f' {z["lower"]:.3f} inf. {z["status"]}',
                color=color, fontsize=7, va="top", ha="left")
    current = result["current_price"]
    ax.axhline(current, color="#EAB308", linewidth=1.5, linestyle=":",
               label=f"Prezzo corrente {current:.3f}")
    ax.set_title("BUSINESS · FAIR VALUE GAP · Zone e livelli di prezzo")
    ax.set_ylabel("Prezzo")
    ax.grid(alpha=.18)
    ax.legend(loc="best")
    ticks = np.linspace(0, len(f)-1, min(9, len(f)), dtype=int)
    ax.set_xticks(ticks)
    ax.set_xticklabels([str(f.index[i])[:16] for i in ticks],
                       rotation=25, ha="right")
    fig.tight_layout()
    fig.savefig(output_path, dpi=170, bbox_inches="tight")
    plt.close(fig)
    return str(output_path)
'''

# Il backup viene creato solo dopo il superamento completo del preflight.
OUT.mkdir(exist_ok=True)
BACKUP.mkdir()
for name in FILES:
    p = ROOT / name
    if p.exists():
        shutil.copy2(p, BACKUP / name)

created = []
try:
    (ROOT / FILES[0]).write_text(STAGE_CODE.strip() + "\n", encoding="utf-8")
    created.append(ROOT / FILES[0])
    (ROOT / FILES[1]).write_text(FVG_CODE.strip() + "\n", encoding="utf-8")
    created.append(ROOT / FILES[1])

    import py_compile
    for p in created:
        py_compile.compile(str(p), doraise=True)

    # Import effettivo dei moduli installati.
    sys.path.insert(0, str(ROOT))
    import business_stage_analysis as stage
    import business_fvg_engine as fvg

    import numpy as np
    import pandas as pd

    # Serie sintetica settimanale per verificare l'intero motore Stage.
    idx = pd.date_range("2024-01-05", periods=100, freq="W-FRI", tz="UTC")
    close = np.linspace(80, 140, len(idx)) + np.sin(np.arange(len(idx))) * 1.2
    weekly = pd.DataFrame({
        "open": close * .995, "high": close * 1.012,
        "low": close * .988, "close": close,
        "volume": np.full(len(idx), 1_000_000.0)
    }, index=idx)
    stage_result = stage.analyze_stage(weekly)
    assert stage_result["stage"] in (
        "STAGE_1", "STAGE_2", "STAGE_3", "STAGE_4",
        "IN_ATTESA_DI_CONFERMA")
    assert "descriptions" in stage_result
    stage_png = OUT / "COLLAUDO_STAGE_SINTETICO.png"
    stage.plot_stage_chart(weekly, stage_result, stage_png)
    assert stage_png.is_file() and stage_png.stat().st_size > 1000

    # Serie sintetica per tutti gli stati FVG: aperto, parziale,
    # completamente mitigato e invalidato.
    def mk(rows):
        ix = pd.date_range("2026-01-01", periods=len(rows), freq="h", tz="UTC")
        return pd.DataFrame(rows, columns=["open","high","low","close","volume"], index=ix)

    bullish_open = mk([
        [99,100,98,99,100], [99,101,99,100,100],
        [104,106,103,105,120], [105,107,104,106,100],
    ])
    bullish_partial = mk([
        [99,100,98,99,100], [99,101,99,100,100],
        [104,106,103,105,120], [104,105,102,103,100],
    ])
    bullish_full = mk([
        [99,100,98,99,100], [99,101,99,100,100],
        [104,106,103,105,120], [100,102,99,101,100],
    ])
    bullish_invalid = mk([
        [99,100,98,99,100], [99,101,99,100,100],
        [104,106,103,105,120], [98,100,97,98,100],
    ])
    assert fvg.analyze_fvg(bullish_open)["zones"][0]["status"] == "APERTO"
    assert fvg.analyze_fvg(bullish_partial)["zones"][0]["status"] == "PARZIALMENTE_MITIGATO"
    assert fvg.analyze_fvg(bullish_full)["zones"][0]["status"] == "COMPLETAMENTE_MITIGATO"
    assert fvg.analyze_fvg(bullish_invalid)["zones"][0]["status"] == "INVALIDATO"

    bearish = mk([
        [106,108,105,107,100], [105,107,104,106,100],
        [99,101,98,100,120], [100,102,99,101,100],
    ])
    assert fvg.analyze_fvg(bearish)["zones"][0]["direction"] == "BEARISH"

    # Verifica che il motore non modifichi i dati ricevuti.
    original = bullish_open.copy(deep=True)
    fvg.analyze_fvg(bullish_open)
    pd.testing.assert_frame_equal(bullish_open, original)

    # Collaudo su CSV H1 reale già acquisito: nessun accesso a Yahoo.
    real = pd.read_csv(CSV_H1)
    c = {str(x).strip().lower(): x for x in real.columns}
    tc = next(c[k] for k in ("datetime","timestamp","date","time") if k in c)
    real[tc] = pd.to_datetime(real[tc], utc=True, errors="coerce")
    real = real.rename(columns={c[k]: k for k in ("open","high","low","close","volume")})
    real = real.dropna(subset=[tc,"open","high","low","close"]).set_index(tc).sort_index()
    real = real[["open","high","low","close","volume"]].apply(pd.to_numeric, errors="coerce").dropna()
    real_result = fvg.analyze_fvg(real)
    assert real_result["as_of"] == str(real.index[-1])

    fvg_png = OUT / "COLLAUDO_FVG_NETFLIX_H1.png"
    fvg.plot_fvg_chart(real, real_result, fvg_png)
    assert fvg_png.is_file() and fvg_png.stat().st_size > 1000

    # Nessun feed settimanale autonomo è stato trovato in questo preflight.
    # Non si etichetta l'aggregazione H1 come feed settimanale autentico.
    weekly_real_status = "NON ESEGUITO: feed settimanale autentico non individuato; test Stage sintetico superato."

    # Verifica che gli asset e i moduli protetti non siano cambiati.
    for rel, expected in protected_hashes.items():
        p = ROOT / rel
        if not p.is_file() or sha(p) != expected:
            raise RuntimeError("File protetto alterato: " + rel)
    for rel, expected in pose_hashes.items():
        p = ROOT / rel
        if not p.is_file() or sha(p) != expected:
            raise RuntimeError("Posa Fernan alterata: " + rel)

    report = [
        "BUSINESS - REPORT SVILUPPO STAGE ANALYSIS + FVG",
        "Data UTC: " + datetime.now(timezone.utc).isoformat(),
        "Esito installazione: COMPLETATA",
        "Stage Analysis: test sintetico OK",
        "FVG: test bullish/bearish e quattro stati OK",
        "FVG Netflix H1 reale: OK",
        "Stage su dati settimanali reali: " + weekly_real_status,
        "Grafico Stage sintetico: " + str(stage_png),
        "Grafico FVG Netflix H1: " + str(fvg_png),
        "Zone FVG trovate su Netflix H1: " + str(real_result["count"]),
        "Ultima barra H1: " + str(real_result["as_of"]),
        "Backup: " + str(BACKUP),
        "Moduli installati:",
    ]
    for p in created:
        report.append(p.name + " SHA256 " + sha(p))
    report += ["File protetti verificati: " + str(len(protected_hashes)),
               "Pose originali verificate: " + str(len(pose_hashes)),
               "Nessuna modifica a RDX, PDF, Telegram, GitHub, Render o M15."]
    REPORT.write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    print("\nCOLLAUDO COMPLETATO. Consultare:", REPORT)

except Exception:
    print("\nERRORE DURANTE INSTALLAZIONE/COLLAUDO:")
    traceback.print_exc()
    print("Avvio rollback...")
    for name in FILES:
        target = ROOT / name
        saved = BACKUP / name
        if saved.exists():
            shutil.copy2(saved, target)
        elif target.exists():
            target.unlink()
    # Elimina bytecode dei moduli appena compilati.
    cache = ROOT / "__pycache__"
    if cache.exists():
        for p in cache.glob("business_*analysis*.pyc"):
            try: p.unlink()
            except OSError: pass
        for p in cache.glob("business_fvg_engine*.pyc"):
            try: p.unlink()
            except OSError: pass
    print("ROLLBACK ESEGUITO. Backup:", BACKUP)
    raise SystemExit(1)
