"""RDX Strategy Pro H1: analisi del dataframe già acquisito da Discovery."""
from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

from numeric_format_H1 import format_number as _format_number_H1
from typing import Any

import numpy as np
import pandas as pd

from discovery_h1_validation import validate_frame, STEP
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
        "comment": (f"Incrocio in {zone}; posizione {_format_number_H1(position * 100)}% del range delle 48 barre precedenti."
                    + (f" Livello vicino: {nearest['label']} a {_format_number_H1(nearest['price'])}." if nearest else "")),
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
    """Analizza solo barre H1 chiuse. Non acquisisce dati e non conosce ticker fissi."""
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
        "timeframe": "H1", "bars_closed": int(len(f)),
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
        "bar_policy": "ONLY_CLOSED_H1_BARS",
        "acquisition_count_by_rdx": 0,
    }
    # Indicatori volumetrici sul medesimo dataframe H1 chiuso; nessun side-effect DB nei test.
    result["volume_intelligence"] = analyze_volume(f)
    return result


def format_report(result: dict[str, Any]) -> str:
    """Rapporto testuale RDX in italiano, senza codici tecnici superflui."""
    def it(value, mapping=None):
        raw = str(value if value is not None else "non disponibile")
        if mapping and raw in mapping:
            return mapping[raw]
        return raw.replace("_", " ").lower()

    def number(value, digits=6):
        try:
            return _format_number_H1(value)
        except (TypeError, ValueError):
            return "non disponibile"

    direction_map = {"BULLISH": "rialzista", "BEARISH": "ribassista", "MIXED": "misto"}
    cross_map = {"NONE": "nessun nuovo incrocio", "CROSS_UP": "incrocio rialzista", "CROSS_DOWN": "incrocio ribassista"}
    quality_map = {
        "INSUFFICIENT_WARMUP": "storico insufficiente",
        "WARMUP_IN_PROGRESS": "calcolo in completamento",
        "WARMUP_COMPLETE_NOT_SIGNAL_CERTIFICATION": "storico sufficiente per la media, non certifica un segnale",
        "WARMUP_COMPLETE": "calcolo completato",
    }
    vi = result.get("volume_intelligence") or {}
    zone = result.get("current_zone") or {}
    lines = [
        f"RDX STRATEGY PRO · {result.get('label', result.get('symbol', 'strumento'))} ({result.get('symbol', 'N/D')})",
        "Timeframe: quindici minuti (H1) · solo barre chiuse · nessuna acquisizione aggiuntiva",
        f"Ultima barra UTC: {result.get('last_bar_open_utc', 'non disponibile')}",
        f"Barre analizzate: {result.get('bars_closed', 'non disponibile')}",
        f"Ultima chiusura: {number(result.get('last_close'))}",
        f"Quadro delle medie esponenziali: {it(result.get('direction'), direction_map)} · {result.get('bullish_pairs', 0)} coppie rialziste e {result.get('bearish_pairs', 0)} ribassiste su quattro",
        "", "INCROCI DELLE MEDIE ESPONENZIALI",
    ]
    for key, value in (result.get("pairs") or {}).items():
        lines.append(
            f"EMA {key}: {it(value.get('vote'), direction_map)} · "
            f"{it(value.get('cross'), cross_map)} · qualità {it(value.get('quality'), quality_map)} · "
            f"valori {number(value.get('fast'))}/{number(value.get('slow'))}"
        )
    lines.extend(["", "QUALITÀ E DISPONIBILITÀ DELLE MEDIE"])
    for span in EMA_PERIODS:
        item = (result.get("ema") or {}).get(str(span), {})
        lines.append(
            f"EMA {span}: {number(item.get('value'))} · {it(item.get('quality'), quality_map)} · "
            f"barre disponibili {item.get('bars_available', 'N/D')} su "
            f"{item.get('warmup_required_for_stability', 'N/D')} richieste per stabilità"
        )
    lines.extend([
        "", f"RSI a quattordici periodi: {number(result.get('rsi14'), 4)}",
        f"MACD: {number(result.get('macd'))} · linea di segnale: {number(result.get('macd_signal'))}",
        f"ATR a quattordici periodi: {number(result.get('atr14'))}",
        f"Volume relativo alla media di venti barre: {number(result.get('volume_ratio_20'), 4)} volte" if result.get("volume_ratio_20") is not None else "Volume relativo: non disponibile",
        "", "VOLUMI E PARTECIPAZIONE",
        f"Partecipazione: {it(vi.get('participation'))} · volume relativo a venti barre: {number(vi.get('rvol20'), 4)} volte" if vi.get("rvol20") is not None else f"Partecipazione: {it(vi.get('participation'))} · volume relativo non disponibile",
        f"Anomalia dei volumi: {it(vi.get('volume_anomaly'))} · scostamento statistico: {number(vi.get('volume_zscore50'), 4)}" if vi.get("volume_zscore50") is not None else f"Anomalia dei volumi: {it(vi.get('volume_anomaly'))}",
        f"Flusso Chaikin a venti periodi: {number(vi.get('cmf20'), 4)} · indice di flusso monetario a quattordici periodi: {number(vi.get('mfi14'), 4)}" if vi.get("cmf20") is not None and vi.get("mfi14") is not None else "Flusso Chaikin e indice di flusso monetario: storico insufficiente o dato non disponibile",
        f"Volume cumulativo: {number(vi.get('obv'))} · variazione su cinque barre: {number(vi.get('obv_change_5'))}" if vi.get("obv") is not None else "Volume cumulativo: non disponibile",
        f"Volumi su barre rialziste/ribassiste (20): {number(vi.get('up_volume20'))} / {number(vi.get('down_volume20'))}",
        f"Prezzo medio ponderato per i volumi della sessione: {number(vi.get('vwap_session'))} · posizione {it(vi.get('vwap_position'))}" if vi.get("vwap_session") is not None else "Prezzo medio ponderato per i volumi della sessione: non disponibile",
        f"Campione archiviato: {result['sample_archive'].get('bars_stored', 'N/D')} barre · impronta SHA-256 {result['sample_archive'].get('frame_sha256', 'N/D')}" if result.get("sample_archive") else "Campione non archiviato (test o analisi non persistente).",
        "Lettura dei volumi ricavata da OHLCV: è una stima statistica, non misura gli ordini bid/ask.",
        f"Zona tecnica attuale: {it(zone.get('zone'))} · contesto {it(zone.get('market_state'))}",
        f"Intervallo recente: {number(zone.get('range_low'))} – {number(zone.get('range_high'))}",
        "", "LIVELLI FIBONACCI · SWING CONFERMATO",
    ])
    fib = result.get("fibonacci") or {}
    if fib.get("status") == "CONFIRMED_SWING":
        lines.append(f"Movimento di riferimento: {it(fib.get('direction'), direction_map)} · minimo {number((fib.get('low') or {}).get('price'))} · massimo {number((fib.get('high') or {}).get('price'))}")
        lines.append(f"Intervallo temporale: {(fib.get('low') or {}).get('time', 'N/D')} → {(fib.get('high') or {}).get('time', 'N/D')}")
        for level in fib.get("levels", []):
            kind = it(level.get("kind"))
            label = level.get("label", "")
            suffix = "livello standard" if level.get("standard") else "livello intermedio"
            lines.append(f"{kind} {label}: {number(level.get('price'))} · {suffix}")
    else:
        lines.append("Livelli non calcolati: occorrono almeno due swing alternati e confermati.")
    lines.extend(["", "CRONOLOGIA DEGLI INCROCI · CONTESTO STORICO"])
    history = result.get("crossover_history") or []
    if history:
        for event in history:
            direction = "rialzista" if event.get("direction") == "CROSS_UP" else "ribassista"
            lines.append(f"{event.get('time_utc', 'N/D')} · incrocio EMA {event.get('pair', 'N/D')} {direction} · prezzo {number(event.get('price'))}")
            lines.append(f"  Area tecnica: {event.get('zone', 'N/D')}. {event.get('comment', '')}")
    else:
        lines.append("Nel campione disponibile non sono stati rilevati incroci EMA.")
    lines.extend(["", "Analisi tecnica a scopo informativo e didattico; non costituisce un ordine né una previsione certa."])
    return "\n".join(lines)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_rdx_artifacts(
    symbol: str,
    frame: pd.DataFrame,
    label: str | None = None,
    download_root: str | Path | None = None,
    archive: bool = False,
) -> dict[str, Any]:
    """
    RDX Strategy Pro:
    PDF unico A4 landscape, copertina, quattro grafici EMA,
    approfondimento Volume Intelligence, Fibonacci e sintesi.
    Utilizza esclusivamente il dataframe H1 già acquisito da Discovery.
    """
    import io
    import math
    import textwrap
    import tempfile
    import xml.sax.saxutils as saxutils

    import cairosvg
    import mplfinance as mpf
    import matplotlib.pyplot as plt
    import numpy as np
    import pandas as pd

    from matplotlib.lines import Line2D
    from matplotlib.patches import Rectangle
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Paragraph
    from reportlab.lib.utils import ImageReader

    # Una sola analisi: tutti gli elementi del documento dipendono
    # dallo stesso risultato e dallo stesso dataframe H1 chiuso.
    result = analyze_rdx(symbol, frame, label)
    # RDX H1 STRUCTURE: stesso dataframe già acquisito da Discovery.
    # Nessun download, nessuna nuova richiesta al provider.
    from rdx_H1_structure import analyze_H1_patterns

    _rdx_pattern_frame = validate_frame(frame, symbol.strip())
    _rdx_pattern_frame = _rdx_pattern_frame.loc[
        _rdx_pattern_frame.index
        <= pd.Timestamp(result["last_bar_open_utc"])
    ].copy()

    result["structure_H1"] = analyze_H1_patterns(_rdx_pattern_frame)

    # BUSINESS_H1_ENGINE_INTEGRATION_V3
    # Riutilizza il dataframe H1 chiuso già acquisito da Discovery.
    from business_structure_engine import analyze as analyze_business
    result["business_structure"] = analyze_business(
        _rdx_pattern_frame, left=3, right=3, lookback=160
    )

    if archive:
        closed_for_archive = validate_frame(frame, symbol.strip())
        closed_for_archive = closed_for_archive.loc[
            closed_for_archive.index <= pd.Timestamp(result["last_bar_open_utc"])
        ].copy()
        result["sample_archive"] = persist_sample(
            symbol.strip(), closed_for_archive
        )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_symbol = re.sub(r"[^A-Za-z0-9._-]+", "_", symbol.strip())[:80]
    safe_symbol = safe_symbol or "strumento"

    base = Path(download_root) if download_root else (
        Path.home() / "storage" / "shared" / "Download"
    )
    out = base / "SIMULAZIONARIO_RDX"
    out.mkdir(parents=True, exist_ok=True)

    stem = f"RDX_{safe_symbol}_H1_{stamp}"
    candidate = stem
    suffix = 1
    while any(out.glob(candidate + "*")):
        suffix += 1
        candidate = f"{stem}_{suffix}"
    stem = candidate

    # Formattazione numerica centralizzata: nessuna modifica ai dati grezzi.
    from numeric_format_H1 import format_number as _format_number_H1
    from numeric_format_H1 import format_number_html as _format_number_html_H1

    def fmt(value, decimals=3):
        return _format_number_H1(value)

    def fmt_html(value, color=None):
        if isinstance(value, bool):
            return "Sì" if value else "No"
        return _format_number_html_H1(value, color=color)

    def safe(value):
        return saxutils.escape(str(value))

    # ---------- Lettura narrativa dei segnali ----------

    vi = result.get("volume_intelligence", {})
    fib = result.get("fibonacci", {})
    pairs = result.get("pairs", {})
    price = float(result["last_close"])

    def volume_story():
        rvol = vi.get("rvol20")
        zscore = vi.get("volume_zscore50")
        obv_change = vi.get("obv_change_5")
        cmf = vi.get("cmf20")
        mfi = vi.get("mfi14")
        up = vi.get("up_volume20")
        down = vi.get("down_volume20")
        up_share = vi.get("up_volume_share20")
        down_share = vi.get("down_volume_share20")
        vwap = vi.get("vwap_session")
        vwap_pos = vi.get("vwap_position", "UNAVAILABLE")

        paragraphs = []

        if rvol is None:
            paragraphs.append(
                "La base statistica disponibile non consente ancora di "
                "misurare in modo affidabile la partecipazione rispetto "
                "alla media delle ultime venti barre."
            )
        elif rvol >= 2.0:
            paragraphs.append(
                f"Il volume dell'ultima barra è circa {fmt_html(rvol, 2)} volte "
                "la media recente. È una partecipazione elevata: il mercato "
                "sta scambiando con intensità superiore al proprio ritmo "
                "abituale. Questo dato, da solo, non stabilisce se prevalgano "
                "compratori o venditori."
            )
        elif rvol >= 1.2:
            paragraphs.append(
                f"La partecipazione è superiore alla norma: il volume è "
                f"circa {fmt_html(rvol, 2)} volte la media recente. Il movimento "
                "riceve una partecipazione maggiore del consueto, ma occorre "
                "verificare la direzione e la qualità della chiusura."
            )
        elif rvol <= 0.6:
            paragraphs.append(
                f"La partecipazione è contenuta: il volume è soltanto "
                f"{fmt_html(rvol, 2)} volte la media recente. Un movimento dei "
                "prezzi accompagnato da scambi ridotti può avere una "
                "conferma meno robusta."
            )
        else:
            paragraphs.append(
                f"La partecipazione è sostanzialmente ordinaria "
                f"(RVOL20 {fmt_html(rvol, 2)}). Non emerge, da questo indicatore, "
                "un'accelerazione eccezionale degli scambi."
            )

        if zscore is not None:
            if zscore >= 2.5:
                paragraphs.append(
                    f"Lo Z-score a cinquanta barre è {fmt_html(zscore, 2)}: "
                    "il volume si colloca in una fascia statisticamente "
                    "eccezionale rispetto alla propria distribuzione recente. "
                    "È un'anomalia da contestualizzare con la candela, "
                    "non una prova automatica di accumulazione."
                )
            elif zscore <= -1.5:
                paragraphs.append(
                    f"Lo Z-score a cinquanta barre è {fmt_html(zscore, 2)}: "
                    "si osserva una contrazione significativa degli scambi. "
                    "La minore partecipazione può rendere meno convincente "
                    "una rottura o un'accelerazione."
                )
            else:
                paragraphs.append(
                    f"Lo Z-score a cinquanta barre ({fmt_html(zscore, 2)}) "
                    "non segnala un'anomalia estrema."
                )

        flow = []
        if obv_change is not None:
            flow.append(
                "OBV in aumento" if obv_change > 0 else
                "OBV in diminuzione" if obv_change < 0 else
                "OBV sostanzialmente stabile"
            )
        if cmf is not None:
            flow.append(
                "CMF positivo" if cmf > 0 else
                "CMF negativo" if cmf < 0 else
                "CMF neutrale"
            )
        if mfi is not None:
            if mfi >= 80:
                flow.append("MFI in area molto elevata")
            elif mfi <= 20:
                flow.append("MFI in area molto depressa")
            elif mfi >= 50:
                flow.append("MFI sopra la soglia centrale")
            else:
                flow.append("MFI sotto la soglia centrale")

        if flow:
            paragraphs.append(
                "La lettura congiunta dei flussi OHLCV restituisce: "
                + ", ".join(flow)
                + ". La convergenza di questi strumenti rafforza la lettura "
                "solo quando è coerente con la struttura dei prezzi. "
                "Eventuali divergenze vanno considerate un campanello "
                "di attenzione, non ignorate."
            )

        if up is not None and down is not None:
            paragraphs.append(
                f"Nelle ultime venti barre il volume associato a chiusure "
                f"superiori alla barra precedente è {fmt_html(up)}; quello "
                f"associato a chiusure inferiori è {fmt_html(down)}."
            )
            if up_share is not None and down_share is not None:
                paragraphs.append(
                    f"Le rispettive quote sono {fmt_html(up_share * 100, 1)}% "
                    f"e {fmt_html(down_share * 100, 1)}%. "
                    "Sono classificazioni basate sulla variazione della "
                    "chiusura, non misure dirette degli ordini aggressivi."
                )

        if vwap is not None:
            paragraphs.append(
                f"Il prezzo si trova {safe(vwap_pos.replace('_', ' ').lower())} "
                f"rispetto alla VWAP della sessione ({fmt_html(vwap)}). "
                "La permanenza sopra la VWAP può sostenere la lettura "
                "positiva intraday; la perdita della VWAP può invece "
                "segnalare un indebolimento. Il riferimento si azzera "
                "a ogni nuova sessione."
            )

        paragraphs.append(
            "La faina osserva: un volume alto non è automaticamente "
            "rialzista. Se il prezzo sale ma OBV o CMF si deteriorano, "
            "la spinta merita cautela. Se il prezzo scende con volumi "
            "in contrazione, può mancare pressione di vendita, ma non "
            "è ancora una conferma di inversione."
        )
        paragraphs.append(
            "Limite metodologico: tutti gli indicatori volumetrici derivano "
            "da OHLCV. Non rappresentano il flusso bid/ask degli aggressori "
            "e non dimostrano assorbimento o attività istituzionale."
        )
        return paragraphs

    def fibonacci_story():
        if fib.get("status") != "CONFIRMED_SWING":
            return [
                "Non sono disponibili due swing alternati e confermati "
                "sufficienti per costruire un riferimento Fibonacci "
                "affidabile sul campione H1.",
                "La faina non traccia livelli immaginari: senza uno swing "
                "valido, Fibonacci viene dichiarato non disponibile. "
                "I livelli non devono essere ricavati da massimi o minimi "
                "scelti arbitrariamente."
            ]

        low = float(fib["low"]["price"])
        high = float(fib["high"]["price"])
        direction = fib.get("direction", "")
        levels = fib.get("levels", [])
        nearest = min(
            levels,
            key=lambda item: abs(float(item["price"]) - price),
            default=None,
        )

        story = [
            f"Lo swing di riferimento è classificato come "
            f"{safe(direction.replace('_', ' ').lower())}. "
            f"Il minimo confermato è {fmt_html(low)} e il massimo confermato "
            f"è {fmt_html(high)}. L'ampiezza dell'impulso è {fmt_html(high - low)}.",
            "I ritracciamenti misurano quanto il prezzo recupera o restituisce "
            "rispetto all'impulso identificato. Non sono supporti o resistenze "
            "garantiti: acquistano significato quando coincidono con "
            "reazioni del prezzo, struttura e partecipazione."
        ]

        if nearest:
            distance = abs(price - float(nearest["price"]))
            story.append(
                f"Il livello calcolato più vicino al prezzo corrente è "
                f"{safe(nearest['label'])}, a {fmt_html(nearest['price'])}; "
                f"la distanza è {fmt_html(distance)}. La vicinanza segnala "
                "un'area da osservare, non una reazione già avvenuta."
            )

        if direction == "BULLISH_IMPULSE":
            story.append(
                "Per un impulso rialzista, i ritracciamenti rappresentano "
                "aree nelle quali verificare se la correzione trova domanda. "
                "Una reazione accompagnata da recupero della struttura e "
                "partecipazione coerente renderebbe più credibile la ripresa. "
                "Una perdita dei livelli e dei minimi strutturali indebolirebbe "
                "invece la lettura dell'impulso."
            )
        else:
            story.append(
                "Per un impulso ribassista, i ritracciamenti rappresentano "
                "aree nelle quali verificare se il recupero incontra offerta. "
                "Una nuova pressione venditrice coerente con volumi e medie "
                "rafforzerebbe la continuità ribassista. Il superamento dei "
                "riferimenti strutturali indebolirebbe questa interpretazione."
            )

        story.append(
            "Le estensioni sono obiettivi teorici derivati dall'ampiezza "
            "dello swing, non previsioni. Devono essere lette insieme "
            "a resistenze, supporti, volatilità e comportamento effettivo "
            "del prezzo."
        )
        story.append(
            "La faina avverte: un livello Fibonacci isolato non basta. "
            "Cerchiamo una reazione leggibile, una candela coerente, "
            "conferma volumetrica e compatibilità con le EMA."
        )
        return story


    def business_story():
        """Canale accoppiato, swing Fibonacci e confluenza BUSINESS."""
        data = result.get("business_structure", {}) or {}
        if data.get("status") != "OK":
            return [
                "<b>BUSINESS · Struttura non certificabile sul campione</b>",
                "Il motore non ha trovato una coppia di trendline con "
                "pivot e geometria sufficienti. Non vengono inventati "
                "canali o livelli Fibonacci."
            ]

        channel = data["channel"]
        structure_names = {
            "PARALLEL": "parallelo",
            "DIVERGENT": "divergente (in espansione)",
            "CONVERGENT": "convergente (in contrazione)",
        }
        state_names = {
            "INSIDE_CHANNEL": "prezzo all'interno del canale",
            "BREAKOUT_UP": "prezzo sopra la trendline superiore",
            "BREAKOUT_DOWN": "prezzo sotto la trendline inferiore",
        }
        paragraphs = [
            "<b>BUSINESS · Doppia trendline strutturale H1</b>",
            "Le due linee sono selezionate come un unico canale: "
            "la superiore segue i massimi confermati e quella inferiore "
            "segue i minimi confermati.",
            "Classificazione: <b>" + safe(
                structure_names.get(channel["structure"], channel["structure"])
            ) + "</b>. Stato: <b>" + safe(
                state_names.get(channel["state"], channel["state"])
            ) + "</b>.",
            "Durata: " + str(channel["duration_bars"]) +
            " barre H1. Contenimento geometrico: " +
            fmt_html(channel["containment_pct"], 2) + "%.",
            "Trendline superiore: " +
            fmt_html(channel["upper"]["value"], 6) +
            " · tocchi: " + str(channel["upper"]["touch_count"]) +
            " · violazioni: " + str(channel["upper"]["violation_count"]) + ".",
            "Trendline inferiore: " +
            fmt_html(channel["lower"]["value"], 6) +
            " · tocchi: " + str(channel["lower"]["touch_count"]) +
            " · violazioni: " + str(channel["lower"]["violation_count"]) + ".",
        ]

        fib = data.get("fibonacci")
        if fib:
            paragraphs.append(
                "<b>Fibonacci strutturale BUSINESS · " +
                safe(fib["direction"]) + "</b>"
            )
            paragraphs.append(
                "Swing: minimo " + fmt_html(fib["swing_low"], 6) +
                " · massimo " + fmt_html(fib["swing_high"], 6) + "."
            )
            for ratio, value in fib["levels"].items():
                paragraphs.append(
                    "Livello " + safe(ratio) + ": <b>" +
                    fmt_html(value, 6) + "</b>."
                )
        else:
            paragraphs.append(
                "Fibonacci strutturale non disponibile: manca uno swing "
                "alternato confermato coerente con il periodo del canale."
            )

        conf = data.get("confluence")
        if conf:
            state = conf.get("state", "ABSENT")
            label = {
                "COMPLETE": "confluenza completa",
                "PARTIAL": "confluenza parziale",
                "ABSENT": "nessuna confluenza",
            }.get(state, state)
            paragraphs.append(
                "<b>Confluenza: " + safe(label) + "</b>. "
                "Sono confrontate la distanza Fibonacci-linea, "
                "prezzo-Fibonacci e prezzo-linea. "
                "La confluenza completa richiede il superamento "
                "di tutte e tre le verifiche."
            )
        paragraphs.append(
            "Il risultato è un'analisi geometrica della struttura H1, "
            "non una previsione né un segnale operativo autonomo."
        )
        return paragraphs

    def structure_story():
        """Spiegazione e interpretazione delle evidenze strutturali H1."""
        structure = result.get("structure_H1", {})
        patterns = structure.get("patterns", [])
        levels = structure.get("support_resistance", [])
        trendlines = structure.get("trendlines", [])

        status_it = {
            "detected": "rilevato",
            "awaiting_confirmation": "in attesa di conferma",
            "confirmed": "confermato",
            "invalidated": "invalidato",
        }

        explanations = {
            "Higher Low": (
                "Che cos'è: un minimo crescente rispetto al minimo "
                "strutturale precedente. Come funziona: confronta pivot "
                "minimi già confermati. Perché si monitora: può indicare "
                "una progressiva difesa dei prezzi da parte della domanda."
            ),
            "Lower High": (
                "Che cos'è: un massimo inferiore al precedente massimo "
                "strutturale. Come funziona: confronta pivot massimi "
                "confermati. Perché si monitora: può segnalare che "
                "l'offerta interviene a prezzi progressivamente inferiori."
            ),
            "Sideways Chop": (
                "Che cos'è: una fase di congestione laterale. "
                "Come funziona: misura l'ampiezza del range recente "
                "rispetto al prezzo e all'escursione media. Perché si "
                "monitora: aiuta a distinguere una tendenza da una "
                "fase priva di direzione netta."
            ),
            "Yesterday's Range": (
                "Che cos'è: il range della precedente data disponibile. "
                "Come funziona: confronta la chiusura corrente con il "
                "massimo e il minimo di quella data. Perché si monitora: "
                "questi estremi possono diventare riferimenti tecnici."
            ),
            "Bullish Break & Retest": (
                "Che cos'è: una rottura rialzista seguita dal ritorno "
                "verso la resistenza superata. Come funziona: verifica "
                "la rottura e la vicinanza del prezzo al livello. "
                "Perché si monitora: il vecchio ostacolo può trasformarsi "
                "in supporto, ma la tenuta va verificata."
            ),
            "Bearish Break & Retest": (
                "Che cos'è: una rottura ribassista seguita dal ritorno "
                "verso il supporto violato. Come funziona: verifica "
                "la rottura e il successivo riavvicinamento al livello. "
                "Perché si monitora: il vecchio supporto può trasformarsi "
                "in resistenza."
            ),
            "Failed Breakout": (
                "Che cos'è: un tentativo di rottura che non viene "
                "mantenuto. Come funziona: confronta l'estensione "
                "oltre il livello con la chiusura successiva. "
                "Perché si monitora: può evidenziare una falsa partenza "
                "e il rientro nel range."
            ),
            "Opening Range Breakout": (
                "Che cos'è: il superamento del riferimento iniziale "
                "della data corrente. Come funziona: confronta la "
                "chiusura con il massimo della prima barra disponibile. "
                "Perché si monitora: può segnalare un'accelerazione "
                "iniziale. Non equivale a una sessione ufficiale."
            ),
            "Opening Range Breakdown": (
                "Che cos'è: la violazione del riferimento inferiore "
                "iniziale della data corrente. Come funziona: confronta "
                "la chiusura con il minimo della prima barra disponibile. "
                "Perché si monitora: può indicare pressione venditrice "
                "iniziale. Non equivale a una sessione ufficiale."
            ),
            "Wick vs. Close": (
                "Che cos'è: il confronto tra ombre e corpo della candela. "
                "Come funziona: misura la quota dell'escursione non "
                "mantenuta in chiusura. Perché si monitora: un'ombra "
                "pronunciata può indicare rifiuto di un livello, "
                "ma deve essere letta nel contesto."
            ),
        }

        out = [
            "L'analisi utilizza esclusivamente le barre H1 già acquisite "
            "da Discovery e già chiuse. Non vengono richiesti nuovi dati. "
            "Un pattern rilevato non equivale automaticamente a una "
            "conferma operativa.",
            f"Campione strutturale: {structure.get('bars', 0)} barre H1. "
            f"Ultima chiusura disponibile: {fmt_html(structure.get('last_close'))}.",
            "<b>Le dieci configurazioni approvate</b>",
        ]

        status_priority = {"detected": 0, "awaiting_confirmation": 1, "confirmed": 2, "invalidated": 3}
        for item in sorted(patterns, key=lambda p: status_priority.get(str(p.get("status", "")), 4)):
            name = str(item.get("name", "Pattern"))
            status = str(item.get("status", "awaiting confirmation"))
            status_label = status_it.get(status, status)
            direction_raw = str(item.get("direction", "non definita"))
            direction = {"bullish": "rialzista", "bearish": "ribassista", "neutral": "neutrale"}.get(direction_raw, direction_raw)
            evidence = item.get("evidence") or {}

            heading = f"{name} · {status_label} · {direction}"
            if status == "confirmed":
                heading = "<b>" + safe(heading) + "</b>"
            else:
                heading = safe(heading)

            out.append(heading)
            out.append(explanations.get(
                name,
                "Configurazione strutturale H1: viene valutata "
                "sulla base delle barre chiuse disponibili."
            ))

            if evidence:
                details = []
                for key, value in evidence.items():
                    label = str(key).replace("_", " ")
                    if isinstance(value, (int, float)):
                        details.append(f"{label}: {fmt_html(value, 6)}")
                    else:
                        details.append(f"{label}: {safe(value)}")
                out.append(
                    "Evidenze misurate: " + "; ".join(details) + "."
                )

            out.append(
                "Interpretazione: lo stato riportato descrive "
                "l'evidenza osservata nel campione; non anticipa "
                "barre future e non presume conferme non presenti."
            )

        out.append("<b>Supporti e resistenze da pivot confermati</b>")
        if levels:
            nearest = sorted(
                levels,
                key=lambda x: abs(float(x["price"]) - float(price))
            )[:10]
            for level in nearest:
                kind = str(level.get("type", "livello")).upper()
                out.append(
                    f"{kind}: <b>{fmt_html(level.get('price'), 6)}</b> · "
                    f"pivot H1: {safe(level.get('pivot_bar', 'non disponibile'))}. "
                    "Validità: pivot riconosciuto con barre successive; "
                    "il livello non è una garanzia di reazione."
                )
        else:
            out.append(
                "Nessun pivot strutturale sufficiente per pubblicare "
                "supporti o resistenze confermati."
            )

        out.append("<b>Trendline strutturali H1</b>")
        if trendlines:
            for line in trendlines:
                start = line.get("start", {})
                end = line.get("end", {})
                out.append(
                    f"{safe(str(line.get('type', 'trendline')).upper())}: "
                    f"{fmt_html(start.get('price'), 6)} "
                    f"({safe(start.get('bar', ''))}) → "
                    f"{fmt_html(end.get('price'), 6)} "
                    f"({safe(end.get('bar', ''))}). "
                    "La linea collega due pivot confermati e non viene "
                    "estesa come previsione."
                )
        else:
            out.append(
                "Non sono disponibili due pivot confermati della stessa "
                "famiglia per tracciare una trendline."
            )

        # Concordanze e contraddizioni con gli indicatori esistenti.
        bullish_patterns = sum(
            1 for p in patterns
            if p.get("status") in ("detected", "awaiting_confirmation", "confirmed")
            and p.get("direction") == "bullish"
        )
        bearish_patterns = sum(
            1 for p in patterns
            if p.get("status") in ("detected", "awaiting_confirmation", "confirmed")
            and p.get("direction") == "bearish"
        )

        rsi_value = float(result.get("rsi14", 50))
        macd_value = float(result.get("macd", 0))
        signal_value = float(result.get("macd_signal", 0))
        ema_raw = str(result.get("direction", "MIXED"))
        ema_direction = {"BULLISH": "rialzista", "BEARISH": "ribassista", "MIXED": "mista"}.get(ema_raw, ema_raw)
        volume_ratio = result.get("volume_ratio_20")
        vi_data = result.get("volume_intelligence", {})

        out.append("<b>Conferme e contraddizioni tra struttura e indicatori</b>")
        out.append(
            f"Pattern direzionali rilevati: {bullish_patterns} rialzisti "
            f"e {bearish_patterns} ribassisti. Questi conteggi non "
            "attribuiscono automaticamente un peso uguale alle "
            "configurazioni."
        )

        if bullish_patterns > bearish_patterns:
            structural = "rialzista"
        elif bearish_patterns > bullish_patterns:
            structural = "ribassista"
        else:
            structural = "non prevalente"

        out.append(
            f"Struttura: prevalenza {structural}. "
            f"EMA: {safe(ema_direction)}. "
            "La concordanza tra struttura e medie rafforza la coerenza "
            "della lettura; una direzione opposta costituisce "
            "una contraddizione da evidenziare."
        )

        rsi_read = (
            "momentum sopra la soglia centrale"
            if rsi_value > 50 else
            "momentum sotto la soglia centrale"
            if rsi_value < 50 else
            "momentum sulla soglia centrale"
        )
        out.append(
            f"RSI(14): {fmt_html(rsi_value, 2)} · {rsi_read}. "
            "Il dato viene confrontato con la direzione dei pattern, "
            "senza trasformare automaticamente RSI elevato o depresso "
            "in un segnale contrario."
        )

        macd_read = (
            "MACD sopra la signal line"
            if macd_value > signal_value else
            "MACD sotto la signal line"
            if macd_value < signal_value else
            "MACD allineato alla signal line"
        )
        out.append(
            f"MACD: {macd_read} "
            f"({fmt_html(macd_value, 6)} / {fmt_html(signal_value, 6)}). "
            "Un momentum coerente costituisce una conferma; "
            "un momentum divergente richiede cautela."
        )

        vi_raw = str(vi_data.get("participation", "non disponibile"))
        vi_participation = {"HIGH": "alta", "NORMAL": "nella norma", "LOW": "bassa", "INCREASING": "in aumento", "DECREASING": "in diminuzione", "UNKNOWN": "non determinabile"}.get(vi_raw, vi_raw.replace("_", " ").lower())
        vi_rvol = vi_data.get("rvol20")
        vi_cmf = vi_data.get("cmf20")
        vi_obv = vi_data.get("obv_change_5")

        out.append(
            "Volumi: partecipazione "
            + safe(vi_participation)
            + (
                f", RVOL20 {fmt_html(vi_rvol, 2)}x"
                if vi_rvol is not None else ", RVOL20 non disponibile"
            )
            + (
                f", CMF20 {fmt_html(vi_cmf, 3)}"
                if vi_cmf is not None else ", CMF20 non disponibile"
            )
            + (
                f", variazione OBV a cinque barre {fmt_html(vi_obv, 4)}"
                if vi_obv is not None else ", OBV non disponibile"
            )
            + ". I volumi sono proxy OHLCV e non order-flow bid/ask."
        )

        if volume_ratio is None:
            out.append(
                "La partecipazione relativa non è disponibile: "
                "non viene attribuita una conferma volumetrica."
            )
        elif float(volume_ratio) >= 1.2:
            out.append(
                f"Volume relativo {fmt_html(volume_ratio, 2)}x: "
                "partecipazione superiore alla media recente. "
                "La direzione deve comunque essere verificata "
                "con la candela e gli altri indicatori."
            )
        else:
            out.append(
                f"Volume relativo {fmt_html(volume_ratio, 2)}x: "
                "non emerge una partecipazione nettamente superiore "
                "alla media recente."
            )

        out.append(
            "Conclusione strutturale: la valutazione finale deve "
            "considerare insieme pivot, trendline, supporti/resistenze, "
            "quattro coppie EMA, RSI, MACD e Volume Intelligence. "
            "Le contraddizioni restano visibili e non vengono eliminate "
            "per forzare un'unica direzione."
        )

        return out


    def pair_story(fast, slow):
        key = f"{fast}/{slow}"
        item = pairs[key]
        vote = item["vote"]
        cross = item["cross"]
        quality = item["quality"]

        if vote == "BULLISH":
            direction_text = (
                f"La EMA {fast} si trova sopra la EMA {slow}: "
                "la componente più rapida prevale su quella più lenta."
            )
        elif vote == "BEARISH":
            direction_text = (
                f"La EMA {fast} si trova sotto la EMA {slow}: "
                "la componente più lenta mantiene il controllo relativo."
            )
        else:
            direction_text = "Le due medie sono sostanzialmente allineate."

        if cross == "CROSS_UP":
            cross_text = (
                "L'ultima barra chiusa ha prodotto un incrocio rialzista. "
                "È un cambiamento recente, da verificare sulle barre successive."
            )
        elif cross == "CROSS_DOWN":
            cross_text = (
                "L'ultima barra chiusa ha prodotto un incrocio ribassista. "
                "È un segnale recente, da verificare per escludere un falso movimento."
            )
        else:
            cross_text = (
                "Sull'ultima barra non si è verificato un nuovo incrocio: "
                "la posizione relativa delle medie descrive uno stato, "
                "non un nuovo evento."
            )

        return (
            direction_text + " " + cross_text + " "
            + f"La qualità di stabilizzazione è {safe(quality)}. "
            + "Questa coppia va letta alla propria scala temporale: "
            + "un segnale rapido può anticipare un cambiamento, ma non "
            + "annulla automaticamente il quadro delle medie più lente."
        )

    # ---------- Dataframe chiuso e serie EMA ----------

    plot_df = validate_frame(frame, symbol.strip())
    plot_df = plot_df.loc[
        plot_df.index <= pd.Timestamp(result["last_bar_open_utc"])
    ].copy()

    if plot_df.empty:
        raise ValueError("RDX: nessuna barra H1 chiusa disponibile.")

    close = pd.to_numeric(plot_df["close"], errors="coerce")
    ema_series = {
        span: close.ewm(span=span, adjust=False, min_periods=1).mean()
        for span in EMA_PERIODS
    }

    # ---------- Creazione dei quattro grafici ----------

    pair_windows = ((3, 7), (9, 21), (50, 100), (150, 200))
    ema_colors = {
        3: "#1565C0",
        7: "#E67E22",
        9: "#6A3D9A",
        21: "#008C95",
        50: "#795548",
        100: "#C2185B",
        150: "#455A64",
        200: "#8A8F00",
    }

    chart_paths = []
    chart_hashes = {}

    for fast, slow in pair_windows:
        visible = min(slow, len(plot_df))
        view = plot_df.tail(visible).copy()

        # Le EMA sono calcolate sullo storico intero e tagliate solo qui.
        fast_values = ema_series[fast].tail(visible).to_numpy(dtype=float)
        slow_values = ema_series[slow].tail(visible).to_numpy(dtype=float)

        mpf_frame = view.rename(columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        })

        addplots = [
            mpf.make_addplot(
                pd.Series(fast_values, index=view.index),
                panel=0, color=ema_colors[fast], width=2.45,
            ),
            mpf.make_addplot(
                pd.Series(slow_values, index=view.index),
                panel=0, color=ema_colors[slow], width=2.65,
            ),
        ]

        fig, axes = mpf.plot(
            mpf_frame,
            type="candle",
            volume=True,
            addplot=addplots,
            title=f"RDX STRATEGY PRO · H1 · EMA {fast}/{slow}",
            ylabel="Prezzo",
            ylabel_lower="Volume",
            datetime_format="%d/%m %H:%M",
            xrotation=90,
            figsize=(15, 8.4),
            style="charles",
            tight_layout=False,
            returnfig=True,
            warn_too_much_data=10000,
        )

        price_ax = axes[0]
        volume_ax = axes[-1]
        x = np.arange(visible, dtype=float)

        # D — le due linee EMA restano in primo piano.
        # Le candele originali non vengono modificate.
        for ema_line in price_ax.lines:
            if len(ema_line.get_xdata()) == visible:
                ema_line.set_linewidth(2.6)
                ema_line.set_zorder(9)

        up_mask = fast_values >= slow_values
        down_mask = ~up_mask

        price_ax.fill_between(
            x, fast_values, slow_values,
            where=up_mask, interpolate=True,
            color="#BFE6C7", alpha=0.36, zorder=0,
        )
        price_ax.fill_between(
            x, fast_values, slow_values,
            where=down_mask, interpolate=True,
            color="#B9DDF2", alpha=0.36, zorder=0,
        )

        # B + C — evidenziazione della candela dell'incrocio.
        # Il segnale è ricavato dalle stesse EMA già calcolate.
        diff = fast_values - slow_values
        marker_positions = []

        for i in range(1, len(diff)):
            if (diff[i-1] <= 0 < diff[i]) or (diff[i-1] >= 0 > diff[i]):
                upward = diff[i] > 0
                signal_color = "#16834A" if upward else "#C43B3B"

                candle_open = float(view["open"].iloc[i])
                candle_close = float(view["close"].iloc[i])
                candle_high = float(view["high"].iloc[i])
                candle_low = float(view["low"].iloc[i])

                candle_range = max(
                    candle_high - candle_low,
                    abs(candle_close - candle_open),
                    1e-12,
                )

                # B — contorno trasparente intorno al corpo candela.
                pad = candle_range * 0.07
                body_bottom = min(candle_open, candle_close) - pad
                body_height = max(
                    abs(candle_close - candle_open),
                    candle_range * 0.035,
                ) + 2 * pad

                price_ax.add_patch(
                    Rectangle(
                        (i - 0.38, body_bottom),
                        0.76,
                        body_height,
                        facecolor="none",
                        edgecolor=signal_color,
                        linewidth=2.0,
                        zorder=12,
                        clip_on=False,
                    )
                )

                # C — marcatore sopra il massimo della candela.
                chart_range = max(
                    float(view["high"].max())
                    - float(view["low"].min()),
                    candle_range,
                )
                marker_y = candle_high + max(
                    candle_range * 0.28,
                    chart_range * 0.012,
                )
                marker_positions.append((i, marker_y))

                price_ax.scatter(
                    [i],
                    [marker_y],
                    marker="^" if upward else "v",
                    s=110,
                    color=signal_color,
                    edgecolors="white",
                    linewidths=1.1,
                    zorder=14,
                    clip_on=False,
                )

        # Spazio superiore per evitare il taglio dei marcatori.
        price_ax.margins(y=0.12)

        price_ax.yaxis.tick_right()
        price_ax.yaxis.set_label_position("right")
        price_ax.tick_params(axis="y", labelright=True, labelleft=False)
        price_ax.grid(True, alpha=0.18)
        volume_ax.tick_params(axis="x", labelrotation=90, labelsize=7)

        handles = [
            Line2D([0], [0], color=ema_colors[fast], lw=2,
                   label=f"EMA {fast}"),
            Line2D([0], [0], color=ema_colors[slow], lw=2,
                   label=f"EMA {slow}"),
            Line2D([0], [0], color="#78B987", lw=7, alpha=0.55,
                   label="Prevalenza veloce"),
            Line2D([0], [0], color="#B9DDF2", lw=7, alpha=0.55,
                   label="Prevalenza lenta"),
        ]
        fig.legend(
            handles=handles,
            loc="upper center",
            bbox_to_anchor=(0.60, 0.97),
            ncol=4,
            frameon=False,
            fontsize=10,
        )
        fig.subplots_adjust(
            left=0.055, right=0.94, top=0.88,
            bottom=0.20, hspace=0.08,
        )

        # FILIGRANA SMART - SENZA SCRITTA ACADEMY
        smart_path = Path(__file__).resolve().parent / "assets" / "SIMULAZIONARIO_LOGO_SMART.png"
        if not smart_path.is_file():
            raise FileNotFoundError(f"Filigrana SMART non trovata: {smart_path}")

        from PIL import Image as PILImage

        with PILImage.open(smart_path) as source:
            watermark = source.convert("RGBA")

            watermark.thumbnail((104, 104), PILImage.Resampling.LANCZOS)
            watermark.putalpha(
                watermark.getchannel("A").point(lambda value: int(value * 0.18))
            )

        fig.figimage(
            np.asarray(watermark),
            xo=24,
            yo=max(0, int(fig.bbox.height) - 128),
            zorder=10,
        )

        png = out / f"{stem}_EMA_{fast}_{slow}.png"
        fig.savefig(png, dpi=170, bbox_inches="tight")
        plt.close(fig)

        if not png.exists() or png.stat().st_size < 2000:
            raise RuntimeError(f"Grafico EMA {fast}/{slow} non valido.")

        chart_paths.append(str(png))
        chart_hashes[f"ema_{fast}_{slow}"] = _sha256(png)

    # RDX_FIBONACCI_H1_CHART_BEGIN
    # Grafico autonomo su H1 chiuso: candele, pivot, trendline e Fibonacci.
    fib_chart_path = None
    if fib.get("status") == "CONFIRMED_SWING":
        fib_visible = min(240, len(plot_df))
        fib_view = plot_df.tail(fib_visible).copy()
        fib_mpf = fib_view.rename(columns={
            "open": "Open", "high": "High", "low": "Low",
            "close": "Close", "volume": "Volume",
        })
        fib_fig, fib_axes = mpf.plot(
            fib_mpf, type="candle", volume=True,
            title=f"RDX STRATEGY PRO · H1 · SWING E FIBONACCI · {symbol}",
            ylabel="Prezzo", ylabel_lower="Volume",
            datetime_format="%d/%m %H:%M", xrotation=90,
            figsize=(17, 10), style="charles",
            tight_layout=False, returnfig=True, warn_too_much_data=10000,
        )
        fib_ax, fib_volume_ax = fib_axes[0], fib_axes[-1]

        def _rdx_fib_x(pivot):
            try:
                pivot_time = pd.Timestamp(pivot["time"])
                index = fib_view.index
                if getattr(index, "tz", None) is not None:
                    pivot_time = (pivot_time.tz_localize(index.tz)
                                  if pivot_time.tzinfo is None
                                  else pivot_time.tz_convert(index.tz))
                elif pivot_time.tzinfo is not None:
                    pivot_time = pivot_time.tz_convert("UTC").tz_localize(None)
                if pivot_time < index[0] or pivot_time > index[-1]:
                    return None
                pos = int(index.get_indexer([pivot_time], method="nearest")[0])
                if pos < 0 or abs((index[pos] - pivot_time).total_seconds()) > 60:
                    return None
                return pos
            except Exception:
                return None

        visible_pivots = []
        for pivot in fib.get("pivots", []):
            xpos = _rdx_fib_x(pivot)
            if xpos is not None:
                visible_pivots.append((pivot, xpos))
                is_high = pivot.get("kind") == "HIGH"
                fib_ax.scatter(
                    [xpos], [float(pivot["price"])],
                    marker="v" if is_high else "^", s=88,
                    color="#C43B3B" if is_high else "#16834A",
                    edgecolors="white", linewidths=0.9, zorder=8,
                )

        low, high = fib.get("low", {}), fib.get("high", {})
        low_x = _rdx_fib_x({"time": low["time"]}) if low.get("time") else None
        high_x = _rdx_fib_x({"time": high["time"]}) if high.get("time") else None
        if low_x is not None and high_x is not None:
            low_price, high_price = float(low["price"]), float(high["price"])
            fib_ax.plot([low_x, high_x], [low_price, high_price],
                        "--", color="#37474F", linewidth=1.5, zorder=5)
            fib_ax.annotate(
                f"SWING LOW  {_format_number_H1(low_price)}", (low_x, low_price),
                xytext=(7, -17), textcoords="offset points", fontsize=8,
                color="#126B3A", weight="bold",
                bbox={"boxstyle":"round,pad=0.25","fc":"white","ec":"#126B3A","alpha":0.9},
            )
            fib_ax.annotate(
                f"SWING HIGH  {_format_number_H1(high_price)}", (high_x, high_price),
                xytext=(7, 9), textcoords="offset points", fontsize=8,
                color="#A52828", weight="bold",
                bbox={"boxstyle":"round,pad=0.25","fc":"white","ec":"#A52828","alpha":0.9},
            )

        # Trendline tra gli ultimi due pivot confermati della stessa famiglia.
        # Il segmento termina sul secondo pivot: non è una proiezione futura.
        for kind, color, label_line in (
            ("LOW", "#16834A", "TRENDLINE MINIMI"),
            ("HIGH", "#C43B3B", "TRENDLINE MASSIMI"),
        ):
            same = [(p, x) for p, x in visible_pivots if p.get("kind") == kind]
            if len(same) >= 2:
                p1, x1 = same[-2]
                p2, x2 = same[-1]
                if x2 > x1:
                    fib_ax.plot(
                        [x1, x2], [float(p1["price"]), float(p2["price"])],
                        "-.", color=color, linewidth=2, label=label_line, zorder=6,
                    )

        level_prices = []
        for level in fib.get("levels", []):
            val = float(level["price"])
            kind = str(level.get("kind", "RETRACEMENT"))
            color = "#1565C0" if kind == "RETRACEMENT" else "#8E24AA"
            standard = bool(level.get("standard"))
            fib_ax.axhline(
                val, color=color, linewidth=1.15 if standard else 0.8,
                linestyle="-" if standard else ":", alpha=0.82 if standard else 0.6,
                zorder=1,
            )
            level_prices.append(val)
            fib_ax.annotate(
                f"{level.get('label', 'FIB')}  {_format_number_H1(val)}",
                xy=(1.0, val), xycoords=("axes fraction", "data"),
                xytext=(7, 0), textcoords="offset points",
                ha="left", va="center", fontsize=7.2, color=color,
                clip_on=False,
                bbox={"boxstyle":"round,pad=0.18","fc":"white","ec":color,"alpha":0.86},
            )

        last_close = float(plot_df["close"].iloc[-1])
        fib_ax.axhline(last_close, color="#111111", linewidth=1.35,
                       linestyle="--", label=f"ULTIMA CHIUSURA {_format_number_H1(last_close)}")
        fib_ax.annotate(
            f"ULTIMA CHIUSURA  {_format_number_H1(last_close)}",
            xy=(1.0, last_close), xycoords=("axes fraction", "data"),
            xytext=(7, -12), textcoords="offset points",
            ha="left", va="top", fontsize=8, weight="bold",
            color="#111111", clip_on=False,
            bbox={"boxstyle":"round,pad=0.2","fc":"white","ec":"#111111","alpha":0.9},
        )
        y_values = [float(fib_view["low"].min()), float(fib_view["high"].max()), last_close]
        y_values.extend(level_prices)
        if low_x is not None: y_values.append(float(low["price"]))
        if high_x is not None: y_values.append(float(high["price"]))
        ymin, ymax = min(y_values), max(y_values)
        pad = max((ymax-ymin)*0.045, abs(ymax)*0.0005, 1e-8)
        fib_ax.set_ylim(ymin-pad, ymax+pad)
        fib_ax.set_xlim(-1, len(fib_view)+13)
        fib_ax.yaxis.tick_right()
        fib_ax.yaxis.set_label_position("right")
        fib_ax.tick_params(axis="y", labelright=True, labelleft=False)
        fib_ax.grid(True, alpha=0.16)
        fib_volume_ax.tick_params(axis="x", labelrotation=90, labelsize=7)
        handles, labels = fib_ax.get_legend_handles_labels()
        if handles:
            fib_fig.legend(handles, labels, loc="upper center",
                           bbox_to_anchor=(0.52, 0.965),
                           ncol=min(4, len(handles)), frameon=False, fontsize=8)
        fib_fig.subplots_adjust(left=0.055, right=0.86, top=0.91,
                                bottom=0.18, hspace=0.08)
        fib_chart_path = out / f"{stem}_FIBONACCI_H1.png"
        fib_fig.savefig(fib_chart_path, dpi=180, bbox_inches="tight")
        plt.close(fib_fig)
        if not fib_chart_path.is_file() or fib_chart_path.stat().st_size < 5000:
            raise RuntimeError("Grafico Fibonacci H1 assente o non valido.")
    # RDX_FIBONACCI_H1_CHART_END

    # BUSINESS_H1_CHANNEL_CHART_V3
    # Grafico aggiuntivo nello stesso PDF RDX, senza nuovo download.
    business_chart_path = None
    business_data = result.get("business_structure", {}) or {}
    if business_data.get("status") == "OK":
        business_channel = business_data["channel"]
        business_view = plot_df.tail(min(240, len(plot_df))).copy()
        business_mpf = business_view.rename(columns={
            "open": "Open", "high": "High", "low": "Low",
            "close": "Close", "volume": "Volume",
        })
        business_fig, business_axes = mpf.plot(
            business_mpf, type="candle", volume=True,
            title=f"BUSINESS · CANALE STRUTTURALE E FIBONACCI · H1 · {symbol}",
            ylabel="Prezzo", ylabel_lower="Volume",
            datetime_format="%d/%m %H:%M", xrotation=90,
            figsize=(17, 10), style="charles",
            tight_layout=False, returnfig=True, warn_too_much_data=10000,
        )
        business_ax = business_axes[0]
        business_index = business_view.index
        business_offset = max(0, len(_rdx_pattern_frame) - 160)

        def _business_chart_x(local_index):
            absolute = business_offset + int(local_index)
            if absolute < 0 or absolute >= len(_rdx_pattern_frame):
                return None
            try:
                stamp_value = pd.Timestamp(_rdx_pattern_frame.index[absolute])
                idx = business_index
                if getattr(idx, "tz", None) is not None:
                    stamp_value = (
                        stamp_value.tz_localize(idx.tz)
                        if stamp_value.tzinfo is None
                        else stamp_value.tz_convert(idx.tz)
                    )
                elif stamp_value.tzinfo is not None:
                    stamp_value = stamp_value.tz_convert("UTC").tz_localize(None)
                pos = int(idx.get_indexer([stamp_value], method="nearest")[0])
                if pos < 0:
                    return None
                if abs((idx[pos] - stamp_value).total_seconds()) > 60:
                    return None
                return pos
            except Exception:
                return None

        start_local = business_channel["start_index"]
        end_local = business_data["bars"] - 1
        x_start = _business_chart_x(start_local)
        x_end = _business_chart_x(end_local)

        if x_start is not None and x_end is not None and x_end > x_start:
            xs = np.linspace(x_start, x_end, 100)
            local_xs = np.linspace(start_local, end_local, 100)
            upper = business_channel["upper"]
            lower = business_channel["lower"]
            upper_ys = upper["slope"] * local_xs + upper["intercept"]
            lower_ys = lower["slope"] * local_xs + lower["intercept"]

            business_ax.plot(
                xs, upper_ys, color="#C43B3B", linewidth=2.2,
                label="BUSINESS · TRENDLINE MASSIMI", zorder=7,
            )
            business_ax.plot(
                xs, lower_ys, color="#16834A", linewidth=2.2,
                label="BUSINESS · TRENDLINE MINIMI", zorder=7,
            )
            business_ax.fill_between(
                xs, lower_ys, upper_ys,
                color="#607D8B", alpha=0.10, zorder=2,
                label="Canale strutturale",
            )

            business_fib = business_data.get("fibonacci")
            business_y = [
                float(business_view["low"].min()),
                float(business_view["high"].max()),
                float(business_view["close"].iloc[-1]),
            ]
            if business_fib:
                for ratio, value in business_fib["levels"].items():
                    value = float(value)
                    business_ax.axhline(
                        value, color="#1565C0", linewidth=0.9,
                        linestyle=":", alpha=0.75, zorder=3,
                    )
                    business_ax.annotate(
                        f"BUSINESS FIB {ratio}  {_format_number_H1(value)}",
                        xy=(1.0, value), xycoords=("axes fraction", "data"),
                        xytext=(7, 0), textcoords="offset points",
                        fontsize=7, color="#1565C0",
                        bbox={"boxstyle":"round,pad=0.16","fc":"white",
                              "ec":"#1565C0","alpha":0.86},
                        clip_on=False,
                    )
                    business_y.append(value)

                for key, color, marker in (
                    ("start_pivot", "#16834A", "o"),
                    ("end_pivot", "#C43B3B", "v"),
                ):
                    pivot = business_fib[key]
                    px = _business_chart_x(pivot["index"])
                    if px is not None:
                        business_ax.scatter(
                            [px], [pivot["value"]], s=85,
                            color=color, marker=marker,
                            edgecolors="white", linewidths=0.9, zorder=9,
                        )
                        business_y.append(float(pivot["value"]))

            business_y.extend([float(v) for v in upper_ys])
            business_y.extend([float(v) for v in lower_ys])
            business_pad = max(
                (max(business_y) - min(business_y)) * 0.045,
                abs(max(business_y)) * 0.0005,
                1e-8,
            )
            business_ax.set_ylim(
                min(business_y) - business_pad,
                max(business_y) + business_pad,
            )
            business_ax.set_xlim(-1, len(business_view) + 13)
            business_ax.yaxis.tick_right()
            business_ax.yaxis.set_label_position("right")
            business_ax.tick_params(
                axis="y", labelright=True, labelleft=False
            )
            business_ax.grid(True, alpha=0.16)
            handles, labels = business_ax.get_legend_handles_labels()
            if handles:
                business_fig.legend(
                    handles, labels, loc="upper center",
                    bbox_to_anchor=(0.52, 0.965),
                    ncol=3, frameon=False, fontsize=8,
                )
            business_fig.subplots_adjust(
                left=0.055, right=0.86, top=0.91,
                bottom=0.18, hspace=0.08,
            )
            business_chart_path = out / f"{stem}_BUSINESS_CANALE_FIB_H1.png"
            business_fig.savefig(
                business_chart_path, dpi=180, bbox_inches="tight"
            )
        plt.close(business_fig)

        if business_chart_path is not None and (
            not business_chart_path.is_file()
            or business_chart_path.stat().st_size < 5000
        ):
            raise RuntimeError("Grafico BUSINESS non valido.")

    # ---------- PDF A4 orizzontale ----------

    pdf_path = out / f"{stem}_REPORT_COMPLETO.pdf"
    page_w, page_h = landscape(A4)
    pdf = canvas.Canvas(str(pdf_path), pagesize=(page_w, page_h))
    pdf.setTitle(f"RDX Strategy Pro - {symbol} - H1")
    pdf.setAuthor("SIMULazionario")
    pdf.setSubject("Analisi tecnica H1 - barre chiuse")

    title_style = ParagraphStyle(
        "RDXTitle", fontName="Helvetica-Bold", fontSize=19,
        leading=23, textColor=colors.HexColor("#18334D"),
        spaceAfter=8,
    )
    subtitle_style = ParagraphStyle(
        "RDXSubtitle", fontName="Helvetica", fontSize=10,
        leading=14, textColor=colors.HexColor("#536779"),
    )
    body_style = ParagraphStyle(
        "RDXBody", fontName="Helvetica", fontSize=9.2,
        leading=13.2, textColor=colors.HexColor("#263746"),
        spaceAfter=8,
    )
    small_style = ParagraphStyle(
        "RDXSmall", fontName="Helvetica", fontSize=8,
        leading=11, textColor=colors.HexColor("#536779"),
    )
    chart_text_style = ParagraphStyle(
        "RDXChartText", fontName="Helvetica", fontSize=8.5,
        leading=11.2, textColor=colors.HexColor("#263746"),
    )
    center_style = ParagraphStyle(
        "RDXCenter", parent=title_style, alignment=TA_CENTER,
    )

    def paragraph(text, x, y_top, width, style=body_style):
        p = Paragraph(text, style)
        _, height = p.wrap(width, page_h)
        p.drawOn(pdf, x, y_top - height)
        return y_top - height

    def page_header(title, subtitle=None, page_number=None):
        pdf.setFillColor(colors.HexColor("#18334D"))
        pdf.rect(0, page_h - 9, page_w, 9, fill=1, stroke=0)
        paragraph(safe(title), 35, page_h - 29, page_w - 70, title_style)
        if subtitle:
            paragraph(safe(subtitle), 36, page_h - 58, page_w - 72, subtitle_style)
        pdf.setStrokeColor(colors.HexColor("#D7E0E7"))
        pdf.line(35, 29, page_w - 35, 29)
        pdf.setFont("Helvetica", 7)
        pdf.setFillColor(colors.HexColor("#647687"))
        pdf.drawString(36, 17, "SIMULazionario · RDX Strategy Pro · H1")
        if page_number is not None:
            pdf.drawRightString(page_w - 36, 17, f"Pagina {page_number}")

        # LOGO SMART: angolo superiore destro, bordi a filo foglio.
        # Dimensioni contenute per non coprire titolo e contenuti.
        smart_path = (
            Path(__file__).resolve().parent
            / "assets"
            / "SIMULAZIONARIO_LOGO_SMART.png"
        )
        if not smart_path.is_file():
            raise FileNotFoundError(f"Logo SMART assente: {smart_path}")

        from PIL import Image as PILImage
        with PILImage.open(smart_path) as smart_image:
            smart_w, smart_h = smart_image.size

        # Riquadro massimo 78 x 24 punti; proporzioni originali.
        scale = min(60.0 / smart_w, 60.0 / smart_h)
        logo_w = smart_w * scale
        logo_h = smart_h * scale

        pdf.drawImage(
            str(smart_path),
            page_w - logo_w,
            page_h - logo_h,
            width=logo_w,
            height=logo_h,
            preserveAspectRatio=True,
            mask="auto",
        )

    def add_story_page(title, subtitle, paragraphs, page_number):
        """Impagina i paragrafi lunghi su più pagine senza tagli."""

        current_page = int(page_number)
        continuation = False
        y = None
        width = page_w - 84
        bottom_margin = 48

        def start_story_page():
            nonlocal y, continuation
            page_header(
                title,
                subtitle + (" · continua" if continuation else ""),
                current_page,
            )
            y = page_h - 92
            continuation = True

        def next_story_page():
            nonlocal current_page
            pdf.showPage()
            current_page += 1
            start_story_page()

        start_story_page()

        for item in paragraphs:
            item_text = str(item)
            pending = [Paragraph(item_text, body_style)]
            force_first_split = len(item_text) >= 3000

            while pending:
                available = y - bottom_margin

                if available < body_style.leading * 2:
                    next_story_page()
                    available = y - bottom_margin

                part = pending.pop(0)

                # I blocchi lunghi iniziano sulla pagina corrente
                # e vengono intenzionalmente proseguiti sulla pagina
                # successiva, evitando di concentrare tutto in una.
                if force_first_split:
                    force_first_split = False
                    split_limit = available * 0.55
                    pieces = part.split(width, split_limit)

                    if len(pieces) >= 2:
                        first = pieces[0]
                        _, first_height = first.wrap(width, available)

                        if (
                            first_height <= 0
                            or first_height > available
                        ):
                            raise RuntimeError(
                                "Prima porzione del blocco lungo "
                                "non impaginabile."
                            )

                        first.drawOn(pdf, 42, y - first_height)
                        y -= first_height + 5

                        pending = list(pieces[1:]) + pending
                        next_story_page()
                        continue

                _, height = part.wrap(width, available)

                if height <= available:
                    part.drawOn(pdf, 42, y - height)
                    y -= height + 5
                    continue

                pieces = part.split(width, available)

                if len(pieces) < 2:
                    raise RuntimeError(
                        "ReportLab non riesce a suddividere "
                        "il paragrafo nello spazio disponibile."
                    )

                first = pieces[0]
                _, first_height = first.wrap(width, available)

                if (
                    first_height <= 0
                    or first_height > available
                ):
                    raise RuntimeError(
                        "La prima porzione del paragrafo "
                        "non entra nello spazio disponibile."
                    )

                first.drawOn(pdf, 42, y - first_height)
                y -= first_height + 5
                pending = list(pieces[1:]) + pending

        pdf.showPage()
        return current_page + 1


    # PAGINA 1: COPERTINA CON LOGO UFFICIALE
    pdf.setFillColor(colors.HexColor("#F6F8FA"))
    pdf.rect(0, 0, page_w, page_h, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#18334D"))
    pdf.rect(0, page_h - 13, page_w, 13, fill=1, stroke=0)

    # LOGO UFFICIALE ACADEMY - PNG COMPOSTO SUL FONDO DELLA COPERTINA
    from PIL import Image as PILImage

    logo_path = (
        Path(__file__).resolve().parent
        / "assets"
        / "SIMULAZIONARIO_LOGO_COMPLETO.png"
    )
    if not logo_path.is_file():
        raise FileNotFoundError(f"Logo Academy non trovato: {logo_path}")

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        logo_png = Path(tmp.name)

    try:
        with PILImage.open(logo_path) as source:
            rgba = source.convert("RGBA")
            background = PILImage.new(
                "RGBA", rgba.size, (246, 248, 250, 255)
            )
            background.alpha_composite(rgba)
            background.convert("RGB").save(logo_png, format="PNG")

        # COPERTINA: logo centrale ingrandito e spostato verso l'alto.
        # Ampia area orizzontale, centratura e proporzioni preservate.
        pdf.drawImage(
            str(logo_png),
            24,
            page_h - 275,
            width=page_w - 48,
            height=240,
            preserveAspectRatio=True,
            anchor="c",
        )
    except Exception:
        logo_png.unlink(missing_ok=True)
        raise

    paragraph(
        "RDX STRATEGY PRO",
        60, page_h - 290, page_w - 120, center_style,
    )
    paragraph(
        "Analisi tecnica, struttura del trend e partecipazione del mercato",
        100, page_h - 335, page_w - 200, subtitle_style,
    )

    pdf.setFillColor(colors.HexColor("#FFFFFF"))
    pdf.roundRect(110, 105, page_w - 220, 112, 12, fill=1, stroke=0)

    cover_lines = [
        f"Strumento: <b>{safe(result['label'])}</b> ({safe(symbol)})",
        f"Timeframe: <b>H1</b> · esclusivamente barre chiuse",
        f"Ultima barra: <b>{safe(result['last_bar_open_utc'])}</b>",
        f"Prezzo di chiusura: <b>{fmt_html(price)}</b>",
        f"Quadro EMA: <b>{safe(result['direction'])}</b> · "
        f"{result['bullish_pairs']} rialziste / {result['bearish_pairs']} ribassiste",
    ]
    y = 198
    for line in cover_lines:
        y = paragraph(line, 135, y, page_w - 270, body_style) - 2

    pdf.setFont("Helvetica", 8)
    pdf.setFillColor(colors.HexColor("#667788"))
    pdf.drawCentredString(
        page_w / 2, 67,
        "Rapporto generato dai dati H1 già acquisiti da Yahoo Discovery",
    )
    pdf.drawCentredString(
        page_w / 2, 51,
        "Nessuna acquisizione aggiuntiva · nessuna barra incompleta",
    )
    pdf.showPage()

    # PAGINE 2-5: GRAFICI GRANDI + COMMENTO DEDICATO
    explanations = {
        (3, 7): (
            "La coppia più rapida osserva il cambiamento di breve respiro. "
            "Può intercettare per prima un'accelerazione o un rallentamento, "
            "ma è anche la più esposta al rumore. Un incrocio isolato non "
            "basta: va confrontato con la chiusura delle candele, la "
            "partecipazione e le coppie più lente."
        ),
        (9, 21): (
            "Questa coppia aiuta a distinguere una semplice oscillazione "
            "da un movimento di breve periodo più organizzato. La "
            "concordanza con EMA 3/7 rafforza la lettura; il contrasto "
            "con le coppie più lente segnala invece un possibile rimbalzo "
            "contro la struttura prevalente."
        ),
        (50, 100): (
            "La coppia intermedia misura la tenuta del movimento oltre "
            "le oscillazioni più veloci. Una configurazione coerente con "
            "le coppie brevi suggerisce maggiore allineamento. Se resta "
            "contraria, il movimento recente potrebbe essere ancora "
            "una correzione o un tentativo di inversione non confermato."
        ),
        (150, 200): (
            "Questa coppia offre il riferimento più lento tra quelli "
            "analizzati. Non deve essere interpretata come un segnale "
            "istantaneo: descrive il contesto di fondo. Un'inversione "
            "rapida può precedere il suo cambiamento, ma il contrasto "
            "va esplicitato e non nascosto."
        ),
    }

    page_num = 2
    for (fast, slow), chart_path in zip(pair_windows, chart_paths):
        page_header(
            f"Struttura del trend · EMA {fast}/{slow}",
            f"Ultime {min(slow, len(plot_df))} barre H1 chiuse · "
            "EMA calcolate sull'intero storico disponibile",
            page_num,
        )

        pdf.drawImage(
            chart_path,
            24, 105,
            width=page_w - 48, height=page_h - 205,
            preserveAspectRatio=True, anchor="c",
            mask="auto",
        )

        story = pair_story(fast, slow)
        paragraph(
            f"<b>Lettura della coppia:</b> {safe(story)}",
            38, 91, page_w - 76, chart_text_style,
        )
        paragraph(
            safe(explanations[(fast, slow)]),
            38, 55, page_w - 76, chart_text_style,
        )
        pdf.showPage()
        page_num += 1

    # PAGINA 6: VOLUME INTELLIGENCE
    next_page = add_story_page(
        "Volume Intelligence · La partecipazione sostiene il trend?",
        "La lettura combina intensità, direzione e posizione del prezzo. "
        "Nessun indicatore volumetrico viene interpretato isolatamente.",
        volume_story(),
        6,
    )

    # PAGINA 7: FIBONACCI
    fib_paragraphs = fibonacci_story()

    if fib.get("status") == "CONFIRMED_SWING":
        fib_paragraphs.append("<b>Livelli dello swing confermato</b>")
        for level in fib.get("levels", []):
            kind = "Ritracciamento" if level.get("kind") == "RETRACEMENT" else "Estensione"
            standard = "standard" if level.get("standard") else "intermedio"
            fib_paragraphs.append(
                f"{safe(kind)} {safe(level.get('label'))} "
                f"({fmt_html(float(level.get('ratio', 0)) * 100, 1)}%) · "
                f"<b>{fmt_html(level['price'])}</b> · {standard}"
            )

    if fib_chart_path is not None:
        page_header(
            "Grafico dedicato · Swing, trendline e Fibonacci H1",
            "Candele H1 chiuse · pivot confermati · prezzi esatti · nessuna proiezione futura.",
            next_page,
        )
        pdf.drawImage(
            str(fib_chart_path), 22, 72,
            width=page_w - 44, height=page_h - 145,
            preserveAspectRatio=True, anchor="c", mask="auto",
        )
        paragraph(
            "Livelli ed estremi derivano dallo swing confermato dal motore. "
            "Le trendline collegano pivot confermati della stessa famiglia "
            "e terminano sull'ultimo pivot utilizzato.",
            38, 61, page_w - 76, chart_text_style,
        )
        pdf.showPage()
        next_page += 1

    # BUSINESS_H1_CHANNEL_PDF_PAGE_V3
    if business_chart_path is not None:
        page_header(
            "BUSINESS · Doppia trendline e Fibonacci strutturale H1",
            "Canale accoppiato · swing coerente · confluenza a tre condizioni.",
            next_page,
        )
        pdf.drawImage(
            str(business_chart_path), 22, 72,
            width=page_w - 44, height=page_h - 145,
            preserveAspectRatio=True, anchor="c", mask="auto",
        )
        paragraph(
            "Il canale è costruito su pivot confermati. Le linee descrivono "
            "la struttura osservata fino all'ultima barra chiusa; non sono "
            "proiezioni future. Fibonacci è calcolato sullo swing strutturale.",
            38, 61, page_w - 76, chart_text_style,
        )
        pdf.showPage()
        next_page += 1

    # SEZIONE STRUTTURALE: DIECI PATTERN, PIVOT, S/R E TRENDLINE
    next_page = add_story_page(
        "Struttura del prezzo · Dieci pattern H1",
        "Configurazioni, evidenze reali, livelli strutturali e confronto con gli indicatori.",
        structure_story(),
        next_page,
    )

    next_page = add_story_page(
        "BUSINESS · Interpretazione del canale e della confluenza",
        "Doppia trendline accoppiata, Fibonacci direzionale e verifica geometrica.",
        business_story(),
        next_page,
    )

    # SINTESI DIALETTICA E SCENARI · PRIORITÀ ALLE CONFIGURAZIONI H1
    structure_data = result.get("structure_H1", {}) or {}
    all_patterns = structure_data.get("patterns", []) or []
    priority = {"detected": 0, "awaiting_confirmation": 1, "confirmed": 2, "invalidated": 3}
    ordered_patterns = sorted(all_patterns, key=lambda p: priority.get(str(p.get("status", "")), 4))
    active_patterns = [p for p in ordered_patterns if p.get("status") in ("detected", "awaiting_confirmation")]
    bullish = result["bullish_pairs"]
    bearish = result["bearish_pairs"]
    rsi = float(result["rsi14"])
    macd = float(result["macd"])
    macd_signal = float(result["macd_signal"])
    zone = result.get("current_zone", {})
    state = str(zone.get("market_state", "non disponibile"))
    vol_position = str(vi.get("vwap_position", "non disponibile"))
    synthesis = []

    synthesis.append("<b>Configurazioni H1 rilevate e in formazione</b>")
    if active_patterns:
        for item in active_patterns:
            name = safe(item.get("name", "Configurazione H1"))
            status = "rilevata" if item.get("status") == "detected" else "in attesa di conferma"
            direction = {"bullish": "rialzista", "bearish": "ribassista", "neutral": "neutrale"}.get(str(item.get("direction", "")), safe(item.get("direction", "non definita")))
            synthesis.append(f"<b>{name}</b> · {status} · direzione {direction}.")
            evidence = item.get("evidence") or {}
            if evidence:
                details = []
                for key, value in evidence.items():
                    if isinstance(value, (int, float)):
                        details.append(f"{safe(str(key).replace('_', ' '))}: {fmt_html(value, 6)}")
                    else:
                        details.append(f"{safe(str(key).replace('_', ' '))}: {safe(value)}")
                synthesis.append("Evidenze effettive: " + "; ".join(details) + ".")
            if item.get("status") == "awaiting_confirmation":
                synthesis.append("La conferma prevista da questa configurazione non risulta ancora acquisita nelle barre H1 chiuse: il pattern resta sotto osservazione e non va trattato come confermato.")
    else:
        synthesis.append("Nel campione H1 non risultano configurazioni attive rilevate o in attesa di conferma. Non vengono creati segnali in assenza di evidenze.")

    historical = [p for p in ordered_patterns if p.get("status") in ("confirmed", "invalidated")]
    if historical:
        synthesis.append("<b>Contesto storico</b>")
        for item in historical:
            status = "confermata" if item.get("status") == "confirmed" else "invalidata"
            synthesis.append(f"{safe(item.get('name', 'Configurazione'))}: {status}; informazione secondaria rispetto alle configurazioni ancora attive.")

    # Livelli strutturali: vengono riportati soltanto se presenti nel risultato H1.
    levels = structure_data.get("support_resistance", []) or []
    if levels:
        last_price = float(result.get("last_close", 0) or 0)
        nearest = sorted(levels, key=lambda x: abs(float(x.get("price", last_price)) - last_price))[:6]
        synthesis.append("<b>Livelli H1 da monitorare</b>")
        for level in nearest:
            synthesis.append(f"{safe(str(level.get('type', 'livello')).upper())}: <b>{fmt_html(level.get('price'), 6)}</b> · pivot {safe(level.get('pivot_bar', 'non disponibile'))}.")

    synthesis.append("<b>Confronto con gli indicatori</b>")
    synthesis.append(
        f"Le quattro coppie EMA mostrano {bullish} prevalenze rialziste e {bearish} ribassiste; "
        f"il quadro complessivo è {safe(str(result['direction']).replace('_', ' ').lower())}. "
        "Le medie descrivono il contesto, ma non sostituiscono le evidenze dei pattern e dei livelli H1."
    )
    if rsi >= 70:
        rsi_text = "momentum elevato, compatibile con forza persistente ma anche con una possibile pausa"
    elif rsi <= 30:
        rsi_text = "momentum depresso, compatibile con pressione ribassista ma da verificare su una reazione del prezzo"
    else:
        rsi_text = "momentum fuori dalle tradizionali fasce estreme"
    synthesis.append(f"RSI a {fmt_html(rsi, 2)}: {rsi_text}.")
    macd_text = "sopra" if macd > macd_signal else "sotto" if macd < macd_signal else "allineato alla"
    synthesis.append(f"MACD {macd_text} linea di segnale ({fmt_html(macd)} / {fmt_html(macd_signal)}): indicazione di momentum da confrontare con prezzo e struttura.")
    synthesis.append(
        f"Contesto di zona: {safe(state.replace('_', ' ').lower())}; VWAP: {safe(vol_position.replace('_', ' ').lower())}. "
        "La partecipazione volumetrica è una stima OHLCV e non equivale alla lettura degli ordini bid/ask."
    )

    synthesis.append("<b>Scenari e condizioni da verificare</b>")
    if active_patterns:
        synthesis.append("Lo scenario principale resta quello descritto dalle configurazioni attive sopra elencate. Per rafforzarlo occorre che le barre H1 successive rispettino i livelli e le condizioni proprie di ciascun pattern; una violazione dei riferimenti strutturali o una chiusura contraria ne indebolirebbe la lettura.")
    else:
        synthesis.append("In assenza di configurazioni attive, lo scenario resta aperto. Una direzione potrà acquisire maggiore credibilità soltanto con una rottura o una tenuta verificabile su livelli H1, accompagnata da coerenza di momentum e partecipazione.")
    synthesis.append("<b>La faina conclude:</b> prima si osservano le configurazioni che si stanno formando, poi si controllano i livelli che possono confermarle o smentirle. Gli indicatori servono a verificare la coerenza della lettura, non a forzare una previsione.")
    synthesis.append("<b>Metodo:</b> analisi esclusivamente H1 su barre chiuse e dataframe già acquisito. I livelli Fibonacci dipendono dalla conferma degli swing.")
    synthesis.append("<b>Disclaimer:</b> analisi tecnica a scopo informativo e didattico; non costituisce consulenza finanziaria né raccomandazione personalizzata di acquisto o vendita.")

    add_story_page(
        "La lettura complessiva · Configurazioni e livelli H1",
        "Prima le strutture rilevate e in attesa; poi indicatori, conferme e contraddizioni.",
        synthesis,
        next_page,
    )

    pdf.save()
    try:
        logo_png.unlink(missing_ok=True)
    except Exception:
        pass

    if not pdf_path.is_file() or pdf_path.stat().st_size < 10000:
        raise RuntimeError("PDF non valido o troppo piccolo.")

    with pdf_path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            raise RuntimeError("Firma PDF non valida.")

    report_text = format_report(result)
    txt_path = out / f"{stem}.txt"
    json_path = out / f"{stem}.json"
    txt_path.write_text(report_text + "\n", encoding="utf-8")
    json_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    checksums = {
        "pdf": _sha256(pdf_path),
        "txt": _sha256(txt_path),
        "json": _sha256(json_path),
    }
    for key, path in zip(
        ("ema_3_7", "ema_9_21", "ema_50_100", "ema_150_200"),
        chart_paths,
    ):
        checksums[key] = _sha256(Path(path))

    if fib_chart_path is not None:
        checksums["fibonacci_H1"] = _sha256(fib_chart_path)

    manifest_path = out / f"{stem}.sha256.txt"
    manifest_lines = [
        f"{checksums['pdf']}  {pdf_path.name}",
        f"{checksums['txt']}  {txt_path.name}",
        f"{checksums['json']}  {json_path.name}",
    ]
    manifest_lines.extend(
        f"{checksums[key]}  {Path(path).name}"
        for key, path in zip(
            ("ema_3_7", "ema_9_21", "ema_50_100", "ema_150_200"),
            chart_paths,
        )
    )
    if fib_chart_path is not None:
        manifest_lines.append(
            f"{checksums['fibonacci_H1']}  {fib_chart_path.name}"
        )
    manifest_path.write_text(
        "\n".join(manifest_lines) + "\n",
        encoding="utf-8",
    )

    return {
        "pdf_path": str(pdf_path),
        "pdf_sha256": checksums["pdf"],
        "png_path": chart_paths[0],
        "png_paths": chart_paths,
        "txt_path": str(txt_path),
        "json_path": str(json_path),
        "manifest_path": str(manifest_path),
        "fibonacci_chart_path": str(fib_chart_path) if fib_chart_path else None,
        "fibonacci_chart_sha256": checksums.get("fibonacci_H1"),
        "report": report_text,
        "sha256": checksums,
        "result": result,
    }


# RDX_SHA256_PNG_COMPATIBILITY_ALIAS
# Mantiene la compatibilità con i test e gli utilizzatori precedenti.
_rdx_build_rdx_artifacts_original = build_rdx_artifacts

def build_rdx_artifacts(*args, **kwargs):
    artifacts = _rdx_build_rdx_artifacts_original(*args, **kwargs)

    png_path = artifacts.get("png_path")
    if png_path:
        png_file = Path(png_path)
        if png_file.is_file():
            digest = hashlib.sha256(png_file.read_bytes()).hexdigest()
            artifacts.setdefault("sha256", {})["png"] = digest

    return artifacts
