"""RDX Strategy Pro M5: analisi indipendente sul dataframe già acquisito da Discovery."""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from crypto_shadow.monitor import validate_frame, STEP
from rdx.engine.volume_intelligence import analyze_volume, persist_sample

EMA_PAIRS = ((3, 7), (9, 21), (50, 100), (150, 200))
EMA_PERIODS = tuple(x for pair in EMA_PAIRS for x in pair)

FIB_RETRACEMENTS = ((0.0, "0%"), (0.236, "23,6%"), (0.382, "38,2%"),
                    (0.5, "50%"), (0.618, "61,8%"), (0.786, "78,6%"), (1.0, "100%"))
FIB_INTERMEDIATE = ((0.1, "10%"), (0.2, "20%"), (0.3, "30%"), (0.4, "40%"),
                    (0.6, "60%"), (0.7, "70%"), (0.8, "80%"), (0.9, "90%"))
FIB_EXTENSIONS = ((1.272, "127,2%"), (1.618, "161,8%"))
PIVOT_LEFT = 3
PIVOT_RIGHT = 3


def _confirmed_pivots(frame: pd.DataFrame, left: int = PIVOT_LEFT,
                      right: int = PIVOT_RIGHT) -> list[dict[str, Any]]:
    """Pivot locali confermati solo dopo right barre chiuse; niente look-ahead."""
    highs = pd.to_numeric(frame["high"], errors="coerce").to_numpy(dtype=float)
    lows = pd.to_numeric(frame["low"], errors="coerce").to_numpy(dtype=float)
    found: list[dict[str, Any]] = []
    for i in range(left, len(frame) - right):
        hwin = highs[i-left:i+right+1]
        lwin = lows[i-left:i+right+1]
        is_high = highs[i] >= np.max(hwin) and np.count_nonzero(highs[i] == hwin) == 1
        is_low = lows[i] <= np.min(lwin) and np.count_nonzero(lows[i] == lwin) == 1
        if is_high:
            found.append({"index": i, "kind": "HIGH", "price": float(highs[i]),
                          "time": frame.index[i].isoformat()})
        if is_low:
            found.append({"index": i, "kind": "LOW", "price": float(lows[i]),
                          "time": frame.index[i].isoformat()})
    found.sort(key=lambda x: x["index"])
    alternating: list[dict[str, Any]] = []
    for pivot in found:
        if alternating and alternating[-1]["kind"] == pivot["kind"]:
            previous = alternating[-1]
            more_extreme = (pivot["price"] > previous["price"] if pivot["kind"] == "HIGH"
                            else pivot["price"] < previous["price"])
            if more_extreme:
                alternating[-1] = pivot
        else:
            alternating.append(pivot)
    return alternating


def _fibonacci_analysis(frame: pd.DataFrame) -> dict[str, Any]:
    pivots = _confirmed_pivots(frame)
    if len(pivots) < 2:
        return {"status": "INSUFFICIENT_CONFIRMED_SWINGS", "pivots": pivots,
                "direction": None, "levels": []}
    first, last = pivots[-2], pivots[-1]
    if first["kind"] == last["kind"]:
        return {"status": "NO_ALTERNATING_SWING", "pivots": pivots,
                "direction": None, "levels": []}
    bullish = first["kind"] == "LOW" and last["kind"] == "HIGH"
    low_pivot, high_pivot = (first, last) if bullish else (last, first)
    low_price, high_price = low_pivot["price"], high_pivot["price"]
    span = high_price - low_price
    if not math.isfinite(span) or span <= 0:
        return {"status": "INVALID_SWING_RANGE", "pivots": pivots,
                "direction": None, "levels": []}
    levels: list[dict[str, Any]] = []
    for ratio, label in FIB_RETRACEMENTS + FIB_INTERMEDIATE:
        price = high_price - span * ratio if bullish else low_price + span * ratio
        levels.append({"ratio": ratio, "label": label, "price": float(price),
                       "kind": "RETRACEMENT", "standard": (ratio, label) in FIB_RETRACEMENTS})
    for ratio, label in FIB_EXTENSIONS:
        price = high_price + span * (ratio - 1.0) if bullish else low_price - span * (ratio - 1.0)
        levels.append({"ratio": ratio, "label": label, "price": float(price),
                       "kind": "EXTENSION", "standard": True})
    levels.sort(key=lambda x: x["price"])
    return {
        "status": "CONFIRMED_SWING",
        "direction": "BULLISH_IMPULSE" if bullish else "BEARISH_IMPULSE",
        "low": {"price": low_price, "time": low_pivot["time"]},
        "high": {"price": high_price, "time": high_pivot["time"]},
        "swing_range": float(span), "pivots": pivots, "levels": levels,
    }


def _zone_context(frame: pd.DataFrame, price: float, atr_value: float,
                  fib: dict[str, Any]) -> dict[str, Any]:
    prior = frame.iloc[:-1].tail(48)
    if prior.empty:
        prior = frame.tail(1)
    current = frame.iloc[-1]
    floor = float(prior["low"].min())
    ceiling = float(prior["high"].max())
    width = max(ceiling - floor, 1e-12)
    position = min(1.0, max(0.0, (price - floor) / width))
    tolerance = max((atr_value if math.isfinite(atr_value) else 0.0) * 0.35,
                    abs(price) * 0.001)
    false_up = float(current["high"]) > ceiling and price <= ceiling
    false_down = float(current["low"]) < floor and price >= floor
    breakout_up = price > ceiling
    breakout_down = price < floor
    congestion = math.isfinite(atr_value) and atr_value > 0 and width <= atr_value * 8.0
    if false_up:
        market_state = "FALSE_BREAKOUT_UP"
    elif false_down:
        market_state = "FALSE_BREAKOUT_DOWN"
    elif breakout_up:
        market_state = "BREAKOUT_UP"
    elif breakout_down:
        market_state = "BREAKOUT_DOWN"
    elif congestion:
        market_state = "CONGESTION"
    else:
        market_state = "RANGE_OR_TREND"
    nearest = None
    if fib.get("status") == "CONFIRMED_SWING":
        nearest = min(fib["levels"], key=lambda x: abs(price - x["price"]))
        if abs(price - nearest["price"]) > tolerance:
            nearest = None
    near_support = abs(price - floor) <= tolerance
    near_resistance = abs(price - ceiling) <= tolerance
    if nearest:
        zone = f"prossimità Fibonacci {nearest['label']}"
    elif false_up:
        zone = "falso breakout rialzista"
    elif false_down:
        zone = "falso breakout ribassista"
    elif breakout_up:
        zone = "breakout sopra la resistenza recente"
    elif breakout_down:
        zone = "breakdown sotto il supporto recente"
    elif near_support:
        zone = "area di supporto / minimo del range recente"
    elif near_resistance:
        zone = "area di resistenza / massimo del range recente"
    elif congestion:
        zone = "area di congestione / compressione"
    elif position <= 0.25:
        zone = "fascia bassa del range recente"
    elif position >= 0.75:
        zone = "fascia alta del range recente"
    else:
        zone = "fascia centrale del range recente"
    return {
        "zone": zone, "market_state": market_state,
        "range_low": floor, "range_high": ceiling,
        "range_position_pct": position * 100.0,
        "nearest_fibonacci": (None if nearest is None else
            {"label": nearest["label"], "price": nearest["price"],
             "distance": abs(price-nearest["price"])}),
        "comment": (f"Incrocio in {zone}; posizione {position*100:.1f}% del range delle 48 barre precedenti."
                    + (f" Livello vicino: {nearest['label']} a {nearest['price']:.8g}." if nearest else "")),
    }


def _historical_crossovers(frame: pd.DataFrame, series: dict[int, pd.Series],
                           atr_series: pd.Series) -> list[dict[str, Any]]:
    raw_events: list[dict[str, Any]] = []
    for fast_span, slow_span in EMA_PAIRS:
        fast = series[fast_span].to_numpy(dtype=float)
        slow = series[slow_span].to_numpy(dtype=float)
        for i in range(1, len(frame)):
            prev_diff, curr_diff = fast[i-1] - slow[i-1], fast[i] - slow[i]
            direction = "CROSS_UP" if prev_diff <= 0 < curr_diff else (
                "CROSS_DOWN" if prev_diff >= 0 > curr_diff else None)
            if direction:
                raw_events.append({"index": i, "pair": f"{fast_span}/{slow_span}",
                                   "direction": direction})
    raw_events.sort(key=lambda x: x["index"])
    events: list[dict[str, Any]] = []
    # La ricostruzione storica più costosa è limitata agli ultimi 32 eventi visualizzati.
    for item in raw_events[-32:]:
        i = item["index"]
        historical = frame.iloc[:i+1]
        fib_at_event = _fibonacci_analysis(historical)
        event_price = float(historical["close"].iloc[-1])
        atr_value = float(atr_series.iloc[i])
        zone = _zone_context(historical.tail(48), event_price, atr_value, fib_at_event)
        events.append({
            "time_utc": frame.index[i].isoformat(),
            "pair": item["pair"], "direction": item["direction"], "price": event_price,
            "zone": zone["zone"], "comment": zone["comment"],
            "range_low": zone["range_low"], "range_high": zone["range_high"],
            "nearest_fibonacci": zone["nearest_fibonacci"],
        })
    return events


def _warmup_status(bars: int, span: int) -> str:
    if bars < span:
        return "INSUFFICIENT_WARMUP"
    if bars < 3 * span:
        return "WARMUP_IN_PROGRESS"
    return "WARMUP_COMPLETE_NOT_SIGNAL_CERTIFICATION"


def analyze_rdx(symbol: str, frame: pd.DataFrame, label: str | None = None,
                now: datetime | None = None) -> dict[str, Any]:
    """Analizza solo barre M5 chiuse. Non acquisisce dati e non conosce ticker fissi."""
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("selected_symbol_required")
    f = validate_frame(frame, symbol.strip())
    clock = pd.Timestamp(now or datetime.now(timezone.utc))
    if clock.tzinfo is None:
        clock = clock.tz_localize("UTC")
    else:
        clock = clock.tz_convert("UTC")
    f = f.loc[f.index + STEP <= clock].copy()
    if len(f) < 3:
        raise ValueError("insufficient_closed_bars_for_rdx")

    close = pd.to_numeric(f["close"], errors="coerce")
    ema_data: dict[str, Any] = {}
    series: dict[int, pd.Series] = {}
    for span in EMA_PERIODS:
        values = close.ewm(span=span, adjust=False, min_periods=1).mean()
        series[span] = values
        ema_data[str(span)] = {
            "value": float(values.iloc[-1]),
            "bars_available": int(len(f)),
            "warmup_required_for_stability": int(3 * span),
            "quality": _warmup_status(len(f), span),
        }

    pair_results: dict[str, Any] = {}
    for fast_span, slow_span in EMA_PAIRS:
        fast, slow = series[fast_span], series[slow_span]
        previous_fast, previous_slow = float(fast.iloc[-2]), float(slow.iloc[-2])
        current_fast, current_slow = float(fast.iloc[-1]), float(slow.iloc[-1])
        if previous_fast <= previous_slow and current_fast > current_slow:
            cross = "CROSS_UP"
        elif previous_fast >= previous_slow and current_fast < current_slow:
            cross = "CROSS_DOWN"
        else:
            cross = "NONE"
        vote = "BULLISH" if current_fast > current_slow else "BEARISH" if current_fast < current_slow else "NEUTRAL"
        pair_results[f"{fast_span}/{slow_span}"] = {
            "fast": current_fast, "slow": current_slow, "vote": vote,
            "cross": cross,
            "quality": _warmup_status(len(f), slow_span),
        }

    bullish = sum(x["vote"] == "BULLISH" for x in pair_results.values())
    bearish = sum(x["vote"] == "BEARISH" for x in pair_results.values())
    direction = "BULLISH" if bullish > bearish else "BEARISH" if bearish > bullish else "MIXED"

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    rsi = (100 - 100 / (1 + rs)).fillna(100.0)
    macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    macd_signal = macd.ewm(span=9, adjust=False).mean()
    high, low = f["high"], f["low"]
    tr = pd.concat([high-low, (high-close.shift()).abs(), (low-close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1/14, adjust=False).mean()
    fib = _fibonacci_analysis(f)
    current_zone = _zone_context(f, float(close.iloc[-1]), float(atr.iloc[-1]), fib)
    cross_events = _historical_crossovers(f, series, atr)
    volume_mean = pd.to_numeric(f["volume"], errors="coerce").rolling(20, min_periods=5).mean()
    volume_ratio = (float(f["volume"].iloc[-1]) / float(volume_mean.iloc[-1])
                    if pd.notna(volume_mean.iloc[-1]) and float(volume_mean.iloc[-1]) > 0 else None)

    result = {
        "symbol": symbol.strip(), "label": label or symbol.strip(),
        "provider": "Yahoo Finance via yfinance (dataframe Discovery già acquisito)",
        "timeframe": "M5", "bars_closed": int(len(f)),
        "first_bar_utc": f.index[0].isoformat(),
        "last_bar_open_utc": f.index[-1].isoformat(),
        "last_close": float(close.iloc[-1]),
        "direction": direction, "bullish_pairs": bullish,
        "bearish_pairs": bearish, "pairs": pair_results,
        "ema": ema_data,
        "rsi14": float(rsi.iloc[-1]),
        "macd": float(macd.iloc[-1]),
        "macd_signal": float(macd_signal.iloc[-1]),
        "atr14": float(atr.iloc[-1]),
        "volume_ratio_20": volume_ratio,
        "fibonacci": fib,
        "current_zone": current_zone,
        "crossover_history": cross_events,
        "bar_policy": "ONLY_CLOSED_M5_BARS",
        "acquisition_count_by_rdx": 0,
    }
    # Indicatori volumetrici sul medesimo dataframe M5 chiuso; nessun side-effect DB nei test.
    result["volume_intelligence"] = analyze_volume(f)
    return result


def format_report(result: dict[str, Any]) -> str:
    lines = [
        f"RDX STRATEGY PRO · {result['label']} ({result['symbol']})",
        "Timeframe: M5 · solo barre chiuse · nessuna acquisizione aggiuntiva",
        f"Ultima barra UTC: {result['last_bar_open_utc']}",
        f"Barre analizzate: {result['bars_closed']}",
        f"Chiusura: {result['last_close']:.6g}",
        f"Quadro EMA: {result['direction']} · voti rialzisti {result['bullish_pairs']}/4 · ribassisti {result['bearish_pairs']}/4",
        "",
        "INCROCI EMA",
    ]
    for key, value in result["pairs"].items():
        lines.append(f"EMA {key}: {value['vote']} · {value['cross']} · qualità {value['quality']} · valori {value['fast']:.6g}/{value['slow']:.6g}")
    lines.extend(["", "QUALITÀ DELLE MEDIE"])
    for span in EMA_PERIODS:
        item = result["ema"][str(span)]
        lines.append(f"EMA {span}: {item['value']:.6g} · {item['quality']} · barre {item['bars_available']}/{item['warmup_required_for_stability']} richieste per stabilità")
    lines.extend([
        "", f"RSI(14): {result['rsi14']:.2f}",
        f"MACD: {result['macd']:.6g} · Signal: {result['macd_signal']:.6g}",
        f"ATR(14): {result['atr14']:.6g}",
        f"Volume relativo (media 20): {result['volume_ratio_20']:.2f}x" if result.get("volume_ratio_20") is not None else "Volume relativo: non disponibile",
        "", "VOLUME INTELLIGENCE · PARTECIPAZIONE",
        f"Partecipazione: {result['volume_intelligence']['participation']} · RVOL20 {result['volume_intelligence']['rvol20']:.2f}x" if result['volume_intelligence'].get('rvol20') is not None else f"Partecipazione: {result['volume_intelligence']['participation']} · RVOL20 non disponibile",
        f"Anomalia volume: {result['volume_intelligence']['volume_anomaly']} · Z-score50 {result['volume_intelligence']['volume_zscore50']:.2f}" if result['volume_intelligence'].get('volume_zscore50') is not None else f"Anomalia volume: {result['volume_intelligence']['volume_anomaly']}",
        f"CMF20: {result['volume_intelligence']['cmf20']:.3f} · MFI14: {result['volume_intelligence']['mfi14']:.1f}" if result['volume_intelligence'].get('cmf20') is not None and result['volume_intelligence'].get('mfi14') is not None else "CMF20/MFI14: storico insufficiente",
        f"OBV: {result['volume_intelligence']['obv']:.4g} · variazione 5 barre: {result['volume_intelligence']['obv_change_5']:.4g}" if result['volume_intelligence'].get('obv') is not None else "OBV: non disponibile",
        f"Volumi rialzisti/ribassisti (20): {result['volume_intelligence']['up_volume20']:.4g} / {result['volume_intelligence']['down_volume20']:.4g}",
        f"VWAP sessione: {result['volume_intelligence']['vwap_session']:.8g} · {result['volume_intelligence']['vwap_position']}" if result['volume_intelligence'].get('vwap_session') is not None else "VWAP sessione: non disponibile",
        f"Campione archiviato: {result['sample_archive']['bars_stored']} barre · SHA256 {result['sample_archive']['frame_sha256']}" if result.get("sample_archive") else "Campione: non archiviato (test o analisi non persistente).",
        "Lettura volumetrica OHLCV: proxy statistici, non order-flow bid/ask.",
        f"Zona tecnica attuale: {result['current_zone']['zone']} · stato {result['current_zone']['market_state']}",
        f"Range recente: {result['current_zone']['range_low']:.8g} – {result['current_zone']['range_high']:.8g}",
        "", "FIBONACCI · SWING CONFERMATO",
    ])
    fib = result.get("fibonacci", {})
    if fib.get("status") == "CONFIRMED_SWING":
        lines.append(f"Impulso: {fib['direction']} · minimo {fib['low']['price']:.8g} · massimo {fib['high']['price']:.8g}")
        lines.append(f"Intervallo: {fib['low']['time']} → {fib['high']['time']}")
        for level in fib["levels"]:
            suffix = "standard" if level["standard"] else "intermedio"
            lines.append(f"{level['kind']} {level['label']}: {level['price']:.8g} · {suffix}")
    else:
        lines.append("Livelli non calcolati: servono almeno due swing alternati e confermati.")
    lines.extend(["", "CRONOLOGIA INCROCI EMA · CONTESTO STORICO"])
    if result.get("crossover_history"):
        for event in result["crossover_history"]:
            direction = "rialzista" if event["direction"] == "CROSS_UP" else "ribassista"
            lines.append(f"{event['time_utc']} · EMA {event['pair']} {direction} · prezzo {event['price']:.8g}")
            lines.append(f"  Zona: {event['zone']}. {event['comment']}")
    else:
        lines.append("Nessun incrocio EMA rilevato nel campione disponibile.")
    lines.extend(["", "Analisi tecnica informativa; non costituisce un ordine né una previsione certa."])
    return "\n".join(lines)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_rdx_artifacts(symbol: str, frame: pd.DataFrame, label: str | None = None,
                        download_root: str | Path | None = None,
                        archive: bool = False) -> dict[str, Any]:
    """Produce report JSON/TXT e PNG; persiste solo se richiesto dal callback Discovery."""
    result = analyze_rdx(symbol, frame, label)
    if archive:
        closed = validate_frame(frame, symbol.strip())
        closed = closed.loc[closed.index <= pd.Timestamp(result["last_bar_open_utc"])].copy()
        result["sample_archive"] = persist_sample(symbol.strip(), closed)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_symbol = re.sub(r"[^A-Za-z0-9._-]+", "_", symbol.strip())[:80] or "strumento"
    base = Path(download_root) if download_root else Path.home() / "storage" / "shared" / "Download"
    out = base / "SIMULAZIONARIO_RDX"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"RDX_{safe_symbol}_M5_{stamp}"
    suffix = 1
    while any((out / f"{stem}{'' if suffix == 1 else '_' + str(suffix)}{ext}").exists()
              for ext in (".png", ".txt", ".json", ".sha256.txt")):
        suffix += 1
    if suffix > 1:
        stem = f"{stem}_{suffix}"
    png_path, txt_path, json_path = out / f"{stem}.png", out / f"{stem}.txt", out / f"{stem}.json"

    # Grafico, legenda e commenti derivano tutti dallo stesso dataframe M5 chiuso.
    import mplfinance as mpf
    plot_df = validate_frame(frame, symbol.strip())
    plot_df = plot_df.loc[plot_df.index <= pd.Timestamp(result["last_bar_open_utc"])].copy()
    plot_df = plot_df.rename(columns={"open":"Open", "high":"High", "low":"Low", "close":"Close", "volume":"Volume"})
    addplots = []
    for span in EMA_PERIODS:
        if len(plot_df) >= span:
            addplots.append(mpf.make_addplot(plot_df["Close"].ewm(span=span, adjust=False).mean(), panel=0, width=0.8))
    fib = result.get("fibonacci", {})
    fib_levels = fib.get("levels", []) if fib.get("status") == "CONFIRMED_SWING" else []
    fib_prices = [float(level["price"]) for level in fib_levels if level["standard"]]
    ema_legend = "\n".join(
        f"EMA {span}: {result['ema'][str(span)]['value']:.8g}" for span in EMA_PERIODS
    )
    fib_legend = (f"PREZZO RIF. {result['last_close']:.8g}\nEMA · valori ricalcolati\n{ema_legend}\n"
        "FIBONACCI · prezzi esatti\n" +
        (f"Swing LOW {fib['low']['price']:.8g} · HIGH {fib['high']['price']:.8g}\n" + "\n".join(
            f"{level['label']:>6}  {level['price']:.8g}" for level in fib_levels
        ) if fib_levels else "Swing confermato non disponibile"))
    hlines = ({"hlines": fib_prices, "colors": "#8A6D3B", "linestyle": "--", "linewidths": 0.65}
              if fib_prices else None)
    fig, axes = mpf.plot(
        plot_df, type="candle", volume=True, addplot=addplots or None,
        hlines=hlines,
        title=f"RDX Strategy Pro M5 · {label or symbol}",
        ylabel="Prezzo", ylabel_lower="Volume",
        datetime_format="%d/%m %H:%M", xrotation=15,
        figsize=(17, 12), style="charles", tight_layout=False,
        returnfig=True, warn_too_much_data=10000,
    )
    vi = result.get("volume_intelligence", {})
    volume_note = (f"VOLUME · {vi.get('participation','N/D')} · RVOL20 {vi.get('rvol20'):.2f}x" if vi.get("rvol20") is not None else f"VOLUME · {vi.get('participation','N/D')} · RVOL20 N/D")
    axes[1].text(0.99, 0.96, volume_note, transform=axes[1].transAxes,
                 ha="right", va="top", fontsize=7,
                 bbox={"boxstyle":"round,pad=0.25", "facecolor":"white", "alpha":0.85, "edgecolor":"#999999"})
    axes[0].text(0.995, 0.985, fib_legend, transform=axes[0].transAxes,
                 ha="right", va="top", fontsize=6.5,
                 bbox={"boxstyle":"round,pad=0.35", "facecolor":"white", "alpha":0.88, "edgecolor":"#999999"})
    events = result.get("crossover_history", [])
    footer_lines = ["CRONOLOGIA INCROCI · zona e contesto della candela dell'evento"]
    for event in events[-8:]:
        direction = "rialzista" if event["direction"] == "CROSS_UP" else "ribassista"
        footer_lines.append(f"{event['time_utc']} · EMA {event['pair']} {direction} · {event['price']:.8g} · {event['zone']}")
        footer_lines.append(event["comment"])
    if not events:
        footer_lines.append("Nessun incrocio rilevato nel campione disponibile.")
    fig.subplots_adjust(left=0.07, right=0.97, top=0.92, bottom=0.27, hspace=0.08)
    fig.text(0.07, 0.025, "\n".join(footer_lines), ha="left", va="bottom", fontsize=7.2,
             color="#334455", wrap=True)
    fig.savefig(png_path, dpi=160, bbox_inches="tight")
    import matplotlib.pyplot as plt
    plt.close(fig)

    report_text = format_report(result)
    txt_path.write_text(report_text + "\n", encoding="utf-8")
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    checksums = {"png": _sha256(png_path), "txt": _sha256(txt_path), "json": _sha256(json_path)}
    manifest_path = out / f"{stem}.sha256.txt"
    manifest_path.write_text(
        "\n".join(f"{checksums[key]}  {path.name}" for key, path in
                    (("png", png_path), ("txt", txt_path), ("json", json_path))) + "\n",
        encoding="utf-8",
    )
    artifacts = {
        "png_path": str(png_path), "txt_path": str(txt_path), "json_path": str(json_path),
        "manifest_path": str(manifest_path), "report": report_text,
        "sha256": checksums,
        "result": result,
    }
    return artifacts
