from __future__ import annotations

import pandas as pd
import numpy as np


PATTERNS = [
    (4, "Higher Low", "bullish"),
    (5, "Lower High", "bearish"),
    (6, "Sideways Chop", "neutral"),
    (9, "Yesterday's Range", "both"),
    (10, "Bullish Break & Retest", "bullish"),
    (11, "Bearish Break & Retest", "bearish"),
    (12, "Failed Breakout", "both"),
    (17, "Opening Range Breakout", "bullish"),
    (18, "Opening Range Breakdown", "bearish"),
    (19, "Wick vs. Close", "both"),
]


def _prepare(frame):
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("È richiesto un DataFrame OHLCV.")
    f = frame.copy()
    f.columns = [str(c).lower().replace(" ", "_") for c in f.columns]
    aliases = {
        "adj_close": "close",
        "vol": "volume",
    }
    for old, new in aliases.items():
        if old in f.columns and new not in f.columns:
            f[new] = f[old]
    required = ("open", "high", "low", "close", "volume")
    missing = [c for c in required if c not in f.columns]
    if missing:
        raise ValueError("Colonne mancanti: " + ", ".join(missing))
    f = f.loc[:, list(required)].apply(pd.to_numeric, errors="coerce")
    f = f.replace([np.inf, -np.inf], np.nan).dropna()
    f = f[~f.index.duplicated(keep="last")].sort_index()
    return f


def _result(code, name, direction, status, explanation, evidence=None):
    return {
        "code": code,
        "name": name,
        "direction": direction,
        "status": status,
        "explanation": explanation,
        "evidence": evidence or {},
    }


def analyze_H1_patterns(frame):
    """
    Analisi esclusivamente su barre H1 già disponibili.
    Nessun download, nessun dato futuro, nessun look-ahead.
    """
    f = _prepare(frame)
    if len(f) < 30:
        return {
            "timeframe": "H1",
            "bars": len(f),
            "patterns": [
                _result(c, n, d, "awaiting_confirmation",
                        "Storico H1 insufficiente per una valutazione prudente.")
                for c, n, d in PATTERNS
            ],
            "support_resistance": [],
            "trendlines": [],
        }

    recent = f.tail(100)
    last = recent.iloc[-1]
    prev = recent.iloc[-2]
    close = float(last.close)
    tolerance = max(close * 0.0015, 1e-8)

    # Pivot confermati: il massimo/minimo deve essere seguito
    # da due barre complete che non lo superino.
    highs, lows = [], []
    for i in range(2, len(recent) - 2):
        h = float(recent.high.iloc[i])
        l = float(recent.low.iloc[i])
        if h >= float(recent.high.iloc[i-2:i+3].max()):
            highs.append((i, h))
        if l <= float(recent.low.iloc[i-2:i+3].min()):
            lows.append((i, l))

    patterns = []

    # Higher Low
    if len(lows) >= 2:
        a, b = lows[-2], lows[-1]
        higher = b[1] > a[1]
        patterns.append(_result(
            4, "Higher Low", "bullish",
            "detected" if higher else "awaiting_confirmation",
            "Un minimo crescente segnala pressione d'acquisto; serve conferma successiva.",
            {"previous_low": a[1], "latest_low": b[1]}
        ))
    else:
        patterns.append(_result(4, "Higher Low", "bullish",
                                "awaiting_confirmation", "Pivot minimi insufficienti."))

    # Lower High
    if len(highs) >= 2:
        a, b = highs[-2], highs[-1]
        lower = b[1] < a[1]
        patterns.append(_result(
            5, "Lower High", "bearish",
            "detected" if lower else "awaiting_confirmation",
            "Un massimo decrescente segnala pressione venditrice.",
            {"previous_high": a[1], "latest_high": b[1]}
        ))
    else:
        patterns.append(_result(5, "Lower High", "bearish",
                                "awaiting_confirmation", "Pivot massimi insufficienti."))

    # Sideways Chop
    width = float(recent.high.tail(20).max() - recent.low.tail(20).min())
    avg_range = float((recent.high - recent.low).tail(20).mean())
    sideways = width <= max(close * 0.012, avg_range * 8)
    patterns.append(_result(
        6, "Sideways Chop", "neutral",
        "detected" if sideways else "awaiting_confirmation",
        "Mercato laterale: prezzo compresso in un intervallo ristretto.",
        {"range_high": float(recent.high.tail(20).max()),
         "range_low": float(recent.low.tail(20).min())}
    ))

    # Yesterday's Range: solo se l'indice consente di identificare
    # date di sessione distinte; nessuna sessione oraria viene inventata.
    idx = pd.to_datetime(f.index)
    yesterday = None
    if len(idx) and hasattr(idx, "date"):
        dates = pd.Series(idx.date, index=f.index)
        unique_dates = list(dict.fromkeys(dates.tolist()))
        if len(unique_dates) >= 2:
            yesterday = f.loc[dates == unique_dates[-2]]
    if yesterday is not None and len(yesterday):
        yh, yl = float(yesterday.high.max()), float(yesterday.low.min())
        status = "detected" if yl <= close <= yh else "awaiting_confirmation"
        patterns.append(_result(
            9, "Yesterday's Range", "both", status,
            "Confronto del prezzo con massimo e minimo della precedente data presente nei dati.",
            {"previous_range_high": yh, "previous_range_low": yl,
             "last_close": close}
        ))
    else:
        patterns.append(_result(
            9, "Yesterday's Range", "both", "awaiting_confirmation",
            "Non sono disponibili due date distinte identificabili."
        ))

    # Break & Retest: breakout di un range precedente e ritorno
    # sul livello nelle barre successive, solo se già osservate.
    base = recent.iloc[-21:-5]
    test = recent.iloc[-5:]
    resistance = float(base.high.max())
    support = float(base.low.min())
    bullish_break = float(test.close.max()) > resistance
    bearish_break = float(test.close.min()) < support
    bullish_retest = bullish_break and abs(close - resistance) <= tolerance
    bearish_retest = bearish_break and abs(close - support) <= tolerance

    patterns.append(_result(
        10, "Bullish Break & Retest", "bullish",
        "detected" if bullish_retest else
        ("awaiting_confirmation" if bullish_break else "awaiting_confirmation"),
        "Rottura della resistenza seguita da ritorno sul livello.",
        {"resistance": resistance, "last_close": close}
    ))
    patterns.append(_result(
        11, "Bearish Break & Retest", "bearish",
        "detected" if bearish_retest else "awaiting_confirmation",
        "Rottura del supporto seguita da ritorno sul livello.",
        {"support": support, "last_close": close}
    ))

    # Failed Breakout
    failed_up = (
        float(recent.high.iloc[-5:].max()) > resistance
        and close < resistance
    )
    failed_down = (
        float(recent.low.iloc[-5:].min()) < support
        and close > support
    )
    patterns.append(_result(
        12, "Failed Breakout", "both",
        "detected" if failed_up or failed_down else "awaiting_confirmation",
        "La rottura non è stata mantenuta in chiusura.",
        {"failed_up": bool(failed_up), "failed_down": bool(failed_down)}
    ))

    # Opening Range: non viene inventato un orario di apertura.
    # Si usa la prima barra della data solo come riferimento osservabile.
    first_bar = None
    if len(idx):
        today = idx[-1].date()
        same_day = f.loc[[x.date() == today for x in idx]]
        if len(same_day) >= 3:
            first_bar = same_day.iloc[0]
            opening_high = float(first_bar.high)
            opening_low = float(first_bar.low)
            or_break = close > opening_high
            or_breakdown = close < opening_low
        else:
            opening_high = opening_low = None
            or_break = or_breakdown = False
    else:
        opening_high = opening_low = None
        or_break = or_breakdown = False

    patterns.append(_result(
        17, "Opening Range Breakout", "bullish",
        "detected" if or_break else "awaiting_confirmation",
        "Prezzo sopra il massimo della prima barra della data corrente; riferimento prudenziale, non sessione ufficiale.",
        {"opening_high": opening_high, "last_close": close}
    ))
    patterns.append(_result(
        18, "Opening Range Breakdown", "bearish",
        "detected" if or_breakdown else "awaiting_confirmation",
        "Prezzo sotto il minimo della prima barra della data corrente; riferimento prudenziale, non sessione ufficiale.",
        {"opening_low": opening_low, "last_close": close}
    ))

    # Wick vs Close
    candle_range = max(float(last.high - last.low), 1e-12)
    upper_wick = float(last.high - max(last.open, last.close))
    lower_wick = float(min(last.open, last.close) - last.low)
    rejection_up = upper_wick / candle_range >= 0.55 and last.close < last.open
    rejection_down = lower_wick / candle_range >= 0.55 and last.close > last.open
    patterns.append(_result(
        19, "Wick vs. Close", "both",
        "detected" if rejection_up or rejection_down else "awaiting_confirmation",
        "Confronto tra estensione dell'ombra e posizione della chiusura.",
        {"upper_wick_ratio": upper_wick / candle_range,
         "lower_wick_ratio": lower_wick / candle_range}
    ))

    # Livelli S/R da pivot effettivi, raggruppati per prossimità.
    levels = []
    for i, price in highs:
        levels.append({"price": price, "type": "resistance",
                       "pivot_bar": str(recent.index[i])})
    for i, price in lows:
        levels.append({"price": price, "type": "support",
                       "pivot_bar": str(recent.index[i])})

    # Trendline tra gli ultimi due pivot confermati della stessa famiglia.
    trendlines = []
    if len(highs) >= 2:
        a, b = highs[-2], highs[-1]
        trendlines.append({
            "type": "resistance",
            "start": {"bar": str(recent.index[a[0]]), "price": a[1]},
            "end": {"bar": str(recent.index[b[0]]), "price": b[1]},
        })
    if len(lows) >= 2:
        a, b = lows[-2], lows[-1]
        trendlines.append({
            "type": "support",
            "start": {"bar": str(recent.index[a[0]]), "price": a[1]},
            "end": {"bar": str(recent.index[b[0]]), "price": b[1]},
        })

    return {
        "timeframe": "H1",
        "bars": len(f),
        "last_close": close,
        "patterns": patterns,
        "support_resistance": levels,
        "trendlines": trendlines,
    }


# Alias storico: il percorso Discovery importa la funzione H1.
