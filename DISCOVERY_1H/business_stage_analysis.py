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
