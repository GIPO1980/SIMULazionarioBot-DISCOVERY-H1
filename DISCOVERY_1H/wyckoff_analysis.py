"""Point & Figure configurabile e lettura quantitativa Wyckoff.
Le etichette di accumulazione/distribuzione sono euristiche, non pattern certificati.
"""
from __future__ import annotations
import numpy as np
import pandas as pd


def _build_columns(close: pd.Series, box: float, reversal: int = 3):
    """Colonne P&F X/O da close; ogni colonna conserva gli indici temporali."""
    values = pd.to_numeric(close, errors="coerce").dropna()
    levels = np.floor(values.to_numpy(dtype=float) / box).astype(int)
    columns = []
    direction = None
    anchor = int(levels[0])
    top = bottom = anchor
    start = 0
    for i, raw in enumerate(levels[1:], start=1):
        level = int(raw)
        if direction is None:
            if level >= anchor + 1:
                direction, top, bottom, start = "X", level, anchor, max(0, i - 1)
            elif level <= anchor - 1:
                direction, top, bottom, start = "O", anchor, level, max(0, i - 1)
            continue
        if direction == "X":
            if level > top:
                top = level
            elif level <= top - reversal:
                columns.append({"direction": "X", "top": top, "bottom": bottom,
                                "start_index": start, "end_index": i - 1})
                direction, top, bottom, start = "O", top - 1, level, i
        else:
            if level < bottom:
                bottom = level
            elif level >= bottom + reversal:
                columns.append({"direction": "O", "top": top, "bottom": bottom,
                                "start_index": start, "end_index": i - 1})
                direction, top, bottom, start = "X", bottom + 1, level, i
    if direction is not None:
        columns.append({"direction": direction, "top": top, "bottom": bottom,
                        "start_index": start, "end_index": len(levels) - 1})
    return columns


def _status(ok: bool, yes: str, no: str) -> str:
    return f"CONFERMA: {yes}" if bool(ok) else f"NON CONFERMATO: {no}"


def evaluate_wyckoff_7(df: pd.DataFrame, benchmark_df: pd.DataFrame | None = None,
                       symbol: str = "", settings: dict | None = None) -> dict:
    """Sette test LONG e sette SHORT, con parametri P&F configurabili."""
    settings = settings or {}
    close = pd.to_numeric(df["Close"], errors="coerce").dropna()
    volume = pd.to_numeric(df["Volume"], errors="coerce").reindex(close.index).fillna(0)
    high = pd.to_numeric(df["High"], errors="coerce").reindex(close.index)
    low = pd.to_numeric(df["Low"], errors="coerce").reindex(close.index)
    price = float(close.iloc[-1])
    atr_series = (high - low).rolling(14).mean()
    atr = float(atr_series.iloc[-1]) if pd.notna(atr_series.iloc[-1]) else price * .01
    atr = max(atr, price * .001)
    mode = str(settings.get("box_size_mode", "atr")).lower()
    box = float(settings.get("box_size", 0) or 0) if mode == "fixed" else atr * float(settings.get("atr_multiplier", .5))
    box = max(box, price * float(settings.get("min_box_pct", .005)))
    reversal = max(1, int(settings.get("reversal_boxes", 3)))
    range_lookback = max(20, int(settings.get("range_lookback", 60)))
    pnf_close = close.tail(260)
    cols = _build_columns(pnf_close, box, reversal)
    last = cols[-1] if cols else {"direction": "N", "top": int(price / box), "bottom": int(price / box), "start_index": 0, "end_index": 0}
    xcols = [c for c in cols if c["direction"] == "X"]
    ocols = [c for c in cols if c["direction"] == "O"]
    prev_x = xcols[-2] if len(xcols) >= 2 else None
    prev_o = ocols[-2] if len(ocols) >= 2 else None
    bullish_breakout = bool(last["direction"] == "X" and prev_x and last["top"] > prev_x["top"])
    bearish_breakdown = bool(last["direction"] == "O" and prev_o and last["bottom"] < prev_o["bottom"])
    bullish_structure = bool(len(xcols) >= 2 and len(ocols) >= 2 and xcols[-1]["top"] > xcols[-2]["top"] and ocols[-1]["bottom"] > ocols[-2]["bottom"])
    bearish_structure = bool(len(xcols) >= 2 and len(ocols) >= 2 and xcols[-1]["top"] < xcols[-2]["top"] and ocols[-1]["bottom"] < ocols[-2]["bottom"])
    ema20 = float(close.ewm(span=20, adjust=False).mean().iloc[-1])
    ema50 = float(close.ewm(span=50, adjust=False).mean().iloc[-1])
    long_trend = price > ema20 > ema50
    short_trend = price < ema20 < ema50
    symbol_ret = float(close.iloc[-1] / close.iloc[-64] - 1) if len(close) >= 64 else 0.0
    benchmark_ret = 0.0
    benchmark_available = benchmark_df is not None and "Close" in benchmark_df and len(benchmark_df) >= 64
    if benchmark_available:
        bc = pd.to_numeric(benchmark_df["Close"], errors="coerce").dropna()
        if len(bc) >= 64 and float(bc.iloc[-64]) > 0:
            benchmark_ret = float(bc.iloc[-1] / bc.iloc[-64] - 1)
        else:
            benchmark_available = False
    relative_strength = symbol_ret - benchmark_ret if benchmark_available else 0.0
    vol_mean = float(volume.tail(20).mean())
    vol_recent = float(volume.tail(5).mean())
    price_change_5 = float(close.iloc[-1] / close.iloc[-6] - 1) if len(close) >= 6 and close.iloc[-6] else 0.0
    volume_bull = vol_mean > 0 and vol_recent > vol_mean and price_change_5 > 0
    volume_bear = vol_mean > 0 and vol_recent > vol_mean and price_change_5 < 0

    # Conteggio verticale: altezza della colonna di breakout * reversal.
    # Conteggio orizzontale: larghezza della congestione recente * reversal.
    column_height = max(1, int(last["top"] - last["bottom"] + 1))
    horizontal_cols = cols[-max(3, min(20, range_lookback // 5)):]
    horizontal_width = max(1, len(horizontal_cols))
    vertical_distance = column_height * reversal * box
    horizontal_distance = horizontal_width * reversal * box
    latest_x = xcols[-1] if xcols else last
    latest_o = ocols[-1] if ocols else last
    vertical_long = (float(latest_x["bottom"]) * box + max(1, int(latest_x["top"] - latest_x["bottom"] + 1)) * reversal * box) if xcols else price + vertical_distance
    vertical_short = (float(latest_o["top"]) * box - max(1, int(latest_o["top"] - latest_o["bottom"] + 1)) * reversal * box) if ocols else price - vertical_distance
    horizontal_long = float(low.tail(range_lookback).min()) + horizontal_distance
    horizontal_short = float(high.tail(range_lookback).max()) - horizontal_distance
    count_method = str(settings.get("count_method", "both")).lower()
    target_long = vertical_long if count_method == "vertical" else horizontal_long if count_method == "horizontal" else min(vertical_long, horizontal_long)
    target_short = vertical_short if count_method == "vertical" else horizontal_short if count_method == "horizontal" else max(vertical_short, horizontal_short)
    long_rr = (target_long - price) / (1.5 * atr)
    short_rr = (price - target_short) / (1.5 * atr)

    # Livelli P&F: massimi delle ultime X e minimi delle ultime O.
    pnf_resistance = float(xcols[-1]["top"] * box) if xcols else None
    pnf_support = float(ocols[-1]["bottom"] * box) if ocols else None

    # Contesto Wyckoff euristico su trading range, spring/upthrust e volume/risultato.
    recent_high = float(high.tail(range_lookback).max())
    recent_low = float(low.tail(range_lookback).min())
    range_width = max(recent_high - recent_low, atr)
    near_low = price <= recent_low + .30 * range_width
    near_high = price >= recent_high - .30 * range_width
    spring = bool(float(low.iloc[-1]) < recent_low + .05 * range_width and price > recent_low and vol_recent >= vol_mean)
    upthrust = bool(float(high.iloc[-1]) > recent_high - .05 * range_width and price < recent_high and vol_recent >= vol_mean)
    volume_ratio = vol_recent / vol_mean if vol_mean > 0 else 0.0
    if spring or (near_low and price > ema20 and volume_ratio >= 1.0):
        phase, phase_score = "Possibile accumulazione", "evidenza moderata"
    elif upthrust or (near_high and price < ema20 and volume_ratio >= 1.0):
        phase, phase_score = "Possibile distribuzione", "evidenza moderata"
    elif near_low or near_high:
        phase, phase_score = "Trading range: fase non conclusiva", "evidenza debole"
    else:
        phase, phase_score = "Trend / markup-markdown, non range", "evidenza descrittiva"
    wyckoff_context = {
        "phase": phase, "evidence": phase_score, "spring": spring, "upthrust": upthrust,
        "range_low": round(recent_low, 6), "range_high": round(recent_high, 6),
        "volume_ratio_5_vs_20": round(volume_ratio, 3),
        "interpretation": "Euristica su posizione nel range, reazione prezzo-volume e falsi breakout; non certifica PS/SC/ST/PSY/BC.",
    }

    rs_note = "benchmark non disponibile: nessuna conferma" if not benchmark_available else f"forza relativa {relative_strength:+.1%} vs benchmark"
    # 9 leggi/principi Wyckoff quantificati (euristici) + Point & Figure
    long = [
        ("1", "Legge 1 - Domanda/Offerta (trend EMA)", _status(long_trend, "prezzo > EMA20 > EMA50", "allineamento rialzista assente")),
        ("2", "Legge 2 - Causa/Effetto (colonna P&F X)", _status(last["direction"] == "X", "colonna X attiva", "ultima colonna non è X")),
        ("3", "Legge 3 - Effort vs Result (breakout P&F)", _status(bullish_breakout, "superato il massimo della precedente colonna X", "nessun breakout sopra la precedente colonna X")),
        ("4", "Legge 4 - Sequenza struttural e (HH/HL P&F)", _status(bullish_structure, "massimi X e minimi O crescenti", "sequenza P&F crescente non completa")),
        ("5", "Legge 5 - Forza relativa vs benchmark", _status(benchmark_available and relative_strength > 0, rs_note, rs_note)),
        ("6", "Legge 6 - Volume conferma prezzo", _status(volume_bull, "volume 5 sedute sopra media 20 con prezzo in rialzo", "volume/prezzo non confermano acquisti")),
        ("7", "Legge 7 - Conteggio P&F e R/R >= 3", _status(target_long > price and long_rr >= 3, f"target {target_long:.3f}, R/R {long_rr:.2f}", f"target {target_long:.3f}, R/R {long_rr:.2f} sotto 3")),
        ("8", "Legge 8 - Spring / accumulazione", _status(spring or (near_low and volume_ratio >= 1.0), "possibile spring o accumulazione vicino ai minimi", "nessun segnale di spring/accumulazione")),
        ("9", "Legge 9 - Posizione nel range e fase", _status(phase.startswith("Possibile accumulazione") or (near_low and long_trend), f"fase: {phase}", f"fase: {phase}")),
    ]
    short = [
        ("1", "Legge 1 - Domanda/Offerta (trend EMA)", _status(short_trend, "prezzo < EMA20 < EMA50", "allineamento ribassista assente")),
        ("2", "Legge 2 - Causa/Effetto (colonna P&F O)", _status(last["direction"] == "O", "colonna O attiva", "ultima colonna non è O")),
        ("3", "Legge 3 - Effort vs Result (breakdown P&F)", _status(bearish_breakdown, "rotto il minimo della precedente colonna O", "nessun breakdown sotto la precedente colonna O")),
        ("4", "Legge 4 - Sequenza strutturale (LH/LL P&F)", _status(bearish_structure, "massimi X e minimi O decrescenti", "sequenza P&F decrescente non completa")),
        ("5", "Legge 5 - Debolezza relativa vs benchmark", _status(benchmark_available and relative_strength < 0, rs_note, rs_note)),
        ("6", "Legge 6 - Volume conferma prezzo", _status(volume_bear, "volume 5 sedute sopra media 20 con prezzo in ribasso", "volume/prezzo non confermano vendite")),
        ("7", "Legge 7 - Conteggio P&F e R/R >= 3", _status(target_short < price and short_rr >= 3, f"target {target_short:.3f}, R/R {short_rr:.2f}", f"target {target_short:.3f}, R/R {short_rr:.2f} sotto 3")),
        ("8", "Legge 8 - Upthrust / distribuzione", _status(upthrust or (near_high and volume_ratio >= 1.0), "possibile upthrust o distribuzione vicino ai massimi", "nessun segnale di upthrust/distribuzione")),
        ("9", "Legge 9 - Posizione nel range e fase", _status(phase.startswith("Possibile distribuzione") or (near_high and short_trend), f"fase: {phase}", f"fase: {phase}")),
    ]

    # Confidence score 0-100 per ranking (più alto = più leggi confermate)
    def _confidence(tests):
        confirmed = sum(1 for t in tests if t[2].startswith("CONFERMA"))
        return round(100.0 * confirmed / max(1, len(tests)), 1)

    long_conf = _confidence(long)
    short_conf = _confidence(short)

    return {
        "long": long, "short": short,
        "long_confidence": long_conf,
        "short_confidence": short_conf,
        "best_side": "LONG" if long_conf >= short_conf else "SHORT",
        "best_confidence": max(long_conf, short_conf),
        "point_figure": {
            "box_size": round(box, 6), "box_size_mode": mode, "reversal_boxes": reversal,
            "last_column": last["direction"], "columns_count": len(cols),
            "columns": cols[-80:], "price_levels": pnf_close.to_numpy(dtype=float)[-260:].tolist(),
            "dates": [pd.Timestamp(x).isoformat() for x in pnf_close.index[-260:]],
            "target_long": round(target_long, 3), "target_short": round(target_short, 3),
            "vertical_target_long": round(vertical_long, 3), "vertical_target_short": round(vertical_short, 3),
            "horizontal_target_long": round(horizontal_long, 3), "horizontal_target_short": round(horizontal_short, 3),
            "count_method": count_method, "support": round(pnf_support, 3) if pnf_support is not None else None,
            "resistance": round(pnf_resistance, 3) if pnf_resistance is not None else None,
            "breakout": bullish_breakout, "breakdown": bearish_breakdown,
            "primary_trend": "rialzista" if long_trend else "ribassista" if short_trend else "laterale/misto",
            "benchmark": "^STOXX50E" if str(symbol).endswith(".MI") else "SPY",
            "relative_strength_vs_benchmark": round(relative_strength, 6) if benchmark_available else None,
            "wyckoff_context": wyckoff_context,
        },
    }
