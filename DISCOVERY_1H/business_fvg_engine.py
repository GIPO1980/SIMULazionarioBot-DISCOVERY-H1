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
