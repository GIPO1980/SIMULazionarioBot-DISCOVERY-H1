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
    Utilizza esclusivamente il dataframe M5 già acquisito da Discovery.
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
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.enums import TA_CENTER, TA_LEFT
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Paragraph
    from reportlab.lib.utils import ImageReader

    # Una sola analisi: tutti gli elementi del documento dipendono
    # dallo stesso risultato e dallo stesso dataframe M5 chiuso.
    result = analyze_rdx(symbol, frame, label)
    # RDX M5 STRUCTURE: stesso dataframe già acquisito da Discovery.
    # Nessun download, nessuna nuova richiesta al provider.
    from rdx_m5_structure import analyze_m5_patterns

    _rdx_pattern_frame = validate_frame(frame, symbol.strip())
    _rdx_pattern_frame = _rdx_pattern_frame.loc[
        _rdx_pattern_frame.index
        <= pd.Timestamp(result["last_bar_open_utc"])
    ].copy()

    result["structure_m5"] = analyze_m5_patterns(_rdx_pattern_frame)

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

    stem = f"RDX_{safe_symbol}_M5_{stamp}"
    candidate = stem
    suffix = 1
    while any(out.glob(candidate + "*")):
        suffix += 1
        candidate = f"{stem}_{suffix}"
    stem = candidate

    # Arrotondamento esclusivamente di presentazione.
    def fmt(value, decimals=3):
        try:
            x = float(value)
            if not math.isfinite(x):
                return "non disponibile"
            return f"{x:,.{decimals}f}"
        except (TypeError, ValueError):
            return "non disponibile"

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
                f"Il volume dell'ultima barra è circa {fmt(rvol, 2)} volte "
                "la media recente. È una partecipazione elevata: il mercato "
                "sta scambiando con intensità superiore al proprio ritmo "
                "abituale. Questo dato, da solo, non stabilisce se prevalgano "
                "compratori o venditori."
            )
        elif rvol >= 1.2:
            paragraphs.append(
                f"La partecipazione è superiore alla norma: il volume è "
                f"circa {fmt(rvol, 2)} volte la media recente. Il movimento "
                "riceve una partecipazione maggiore del consueto, ma occorre "
                "verificare la direzione e la qualità della chiusura."
            )
        elif rvol <= 0.6:
            paragraphs.append(
                f"La partecipazione è contenuta: il volume è soltanto "
                f"{fmt(rvol, 2)} volte la media recente. Un movimento dei "
                "prezzi accompagnato da scambi ridotti può avere una "
                "conferma meno robusta."
            )
        else:
            paragraphs.append(
                f"La partecipazione è sostanzialmente ordinaria "
                f"(RVOL20 {fmt(rvol, 2)}). Non emerge, da questo indicatore, "
                "un'accelerazione eccezionale degli scambi."
            )

        if zscore is not None:
            if zscore >= 2.5:
                paragraphs.append(
                    f"Lo Z-score a cinquanta barre è {fmt(zscore, 2)}: "
                    "il volume si colloca in una fascia statisticamente "
                    "eccezionale rispetto alla propria distribuzione recente. "
                    "È un'anomalia da contestualizzare con la candela, "
                    "non una prova automatica di accumulazione."
                )
            elif zscore <= -1.5:
                paragraphs.append(
                    f"Lo Z-score a cinquanta barre è {fmt(zscore, 2)}: "
                    "si osserva una contrazione significativa degli scambi. "
                    "La minore partecipazione può rendere meno convincente "
                    "una rottura o un'accelerazione."
                )
            else:
                paragraphs.append(
                    f"Lo Z-score a cinquanta barre ({fmt(zscore, 2)}) "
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
                f"superiori alla barra precedente è {fmt(up)}; quello "
                f"associato a chiusure inferiori è {fmt(down)}."
            )
            if up_share is not None and down_share is not None:
                paragraphs.append(
                    f"Le rispettive quote sono {fmt(up_share * 100, 1)}% "
                    f"e {fmt(down_share * 100, 1)}%. "
                    "Sono classificazioni basate sulla variazione della "
                    "chiusura, non misure dirette degli ordini aggressivi."
                )

        if vwap is not None:
            paragraphs.append(
                f"Il prezzo si trova {safe(vwap_pos.replace('_', ' ').lower())} "
                f"rispetto alla VWAP della sessione ({fmt(vwap)}). "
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
                "affidabile sul campione M5.",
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
            f"Il minimo confermato è {fmt(low)} e il massimo confermato "
            f"è {fmt(high)}. L'ampiezza dell'impulso è {fmt(high - low)}.",
            "I ritracciamenti misurano quanto il prezzo recupera o restituisce "
            "rispetto all'impulso identificato. Non sono supporti o resistenze "
            "garantiti: acquistano significato quando coincidono con "
            "reazioni del prezzo, struttura e partecipazione."
        ]

        if nearest:
            distance = abs(price - float(nearest["price"]))
            story.append(
                f"Il livello calcolato più vicino al prezzo corrente è "
                f"{safe(nearest['label'])}, a {fmt(nearest['price'])}; "
                f"la distanza è {fmt(distance)}. La vicinanza segnala "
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


    def structure_story():
        """Spiegazione e interpretazione delle evidenze strutturali M5."""
        structure = result.get("structure_m5", {})
        patterns = structure.get("patterns", [])
        levels = structure.get("support_resistance", [])
        trendlines = structure.get("trendlines", [])

        status_it = {
            "detected": "rilevato",
            "awaiting confirmation": "in attesa di conferma",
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
            "L'analisi utilizza esclusivamente le barre M5 già acquisite "
            "da Discovery e già chiuse. Non vengono richiesti nuovi dati. "
            "Un pattern rilevato non equivale automaticamente a una "
            "conferma operativa.",
            f"Campione strutturale: {structure.get('bars', 0)} barre M5. "
            f"Ultima chiusura disponibile: {fmt(structure.get('last_close'))}.",
            "<b>Le dieci configurazioni approvate</b>",
        ]

        for item in patterns:
            name = str(item.get("name", "Pattern"))
            status = str(item.get("status", "awaiting confirmation"))
            status_label = status_it.get(status, status)
            direction = str(item.get("direction", "non definita"))
            evidence = item.get("evidence") or {}

            heading = f"{name} · {status_label} · {direction}"
            if status == "confirmed":
                heading = "<b>" + safe(heading) + "</b>"
            else:
                heading = safe(heading)

            out.append(heading)
            out.append(explanations.get(
                name,
                "Configurazione strutturale M5: viene valutata "
                "sulla base delle barre chiuse disponibili."
            ))

            if evidence:
                details = []
                for key, value in evidence.items():
                    label = str(key).replace("_", " ")
                    if isinstance(value, (int, float)):
                        details.append(f"{label}: {fmt(value, 6)}")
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
                    f"{kind}: <b>{fmt(level.get('price'), 6)}</b> · "
                    f"pivot M5: {safe(level.get('pivot_bar', 'non disponibile'))}. "
                    "Validità: pivot riconosciuto con barre successive; "
                    "il livello non è una garanzia di reazione."
                )
        else:
            out.append(
                "Nessun pivot strutturale sufficiente per pubblicare "
                "supporti o resistenze confermati."
            )

        out.append("<b>Trendline strutturali M5</b>")
        if trendlines:
            for line in trendlines:
                start = line.get("start", {})
                end = line.get("end", {})
                out.append(
                    f"{safe(str(line.get('type', 'trendline')).upper())}: "
                    f"{fmt(start.get('price'), 6)} "
                    f"({safe(start.get('bar', ''))}) → "
                    f"{fmt(end.get('price'), 6)} "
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
            if p.get("status") in ("detected", "confirmed")
            and p.get("direction") == "bullish"
        )
        bearish_patterns = sum(
            1 for p in patterns
            if p.get("status") in ("detected", "confirmed")
            and p.get("direction") == "bearish"
        )

        rsi_value = float(result.get("rsi14", 50))
        macd_value = float(result.get("macd", 0))
        signal_value = float(result.get("macd_signal", 0))
        ema_direction = str(result.get("direction", "MIXED"))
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
            f"RSI(14): {fmt(rsi_value, 2)} · {rsi_read}. "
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
            f"({fmt(macd_value, 6)} / {fmt(signal_value, 6)}). "
            "Un momentum coerente costituisce una conferma; "
            "un momentum divergente richiede cautela."
        )

        vi_participation = vi_data.get("participation", "non disponibile")
        vi_rvol = vi_data.get("rvol20")
        vi_cmf = vi_data.get("cmf20")
        vi_obv = vi_data.get("obv_change_5")

        out.append(
            "Volumi: partecipazione "
            + safe(vi_participation)
            + (
                f", RVOL20 {fmt(vi_rvol, 2)}x"
                if vi_rvol is not None else ", RVOL20 non disponibile"
            )
            + (
                f", CMF20 {fmt(vi_cmf, 3)}"
                if vi_cmf is not None else ", CMF20 non disponibile"
            )
            + (
                f", variazione OBV a cinque barre {fmt(vi_obv, 4)}"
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
                f"Volume relativo {fmt(volume_ratio, 2)}x: "
                "partecipazione superiore alla media recente. "
                "La direzione deve comunque essere verificata "
                "con la candela e gli altri indicatori."
            )
        else:
            out.append(
                f"Volume relativo {fmt(volume_ratio, 2)}x: "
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
        raise ValueError("RDX: nessuna barra M5 chiusa disponibile.")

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
                panel=0, color=ema_colors[fast], width=1.65,
            ),
            mpf.make_addplot(
                pd.Series(slow_values, index=view.index),
                panel=0, color=ema_colors[slow], width=1.8,
            ),
        ]

        fig, axes = mpf.plot(
            mpf_frame,
            type="candle",
            volume=True,
            addplot=addplots,
            title=f"RDX STRATEGY PRO · M5 · EMA {fast}/{slow}",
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

        diff = fast_values - slow_values
        for i in range(1, len(diff)):
            if (diff[i-1] <= 0 < diff[i]) or (diff[i-1] >= 0 > diff[i]):
                upward = diff[i] > 0
                price_ax.scatter(
                    [i],
                    [(fast_values[i] + slow_values[i]) / 2],
                    marker="^" if upward else "v",
                    s=75,
                    color="#16834A" if upward else "#C43B3B",
                    edgecolors="white",
                    linewidths=0.8,
                    zorder=10,
                )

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

    # ---------- PDF A4 orizzontale ----------

    pdf_path = out / f"{stem}_REPORT_COMPLETO.pdf"
    page_w, page_h = landscape(A4)
    pdf = canvas.Canvas(str(pdf_path), pagesize=(page_w, page_h))
    pdf.setTitle(f"RDX Strategy Pro - {symbol} - M5")
    pdf.setAuthor("SIMULazionario")
    pdf.setSubject("Analisi tecnica M5 - barre chiuse")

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
        pdf.drawString(36, 17, "SIMULazionario · RDX Strategy Pro · M5")
        if page_number is not None:
            pdf.drawRightString(page_w - 36, 17, f"Pagina {page_number}")

    def add_story_page(title, subtitle, paragraphs, page_number):
        """Impagina i paragrafi dividendoli realmente tra le pagine."""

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
            pending = [Paragraph(str(item), body_style)]

            while pending:
                available = y - bottom_margin

                if available < body_style.leading:
                    next_story_page()
                    available = y - bottom_margin

                part = pending.pop(0)
                _, height = part.wrap(width, available)

                if height <= available:
                    part.drawOn(pdf, 42, y - height)
                    y -= height + 5
                    continue

                # Divide il paragrafo conservando il markup.
                pieces = part.split(width, available)

                if not pieces:
                    raise RuntimeError(
                        "ReportLab non riesce a suddividere "
                        "un paragrafo PDF."
                    )

                # La prima porzione viene stampata subito:
                # non sprechiamo lo spazio residuo della pagina.
                first = pieces[0]
                _, first_height = first.wrap(width, available)

                if first_height <= 0 or first_height > available:
                    raise RuntimeError(
                        "La prima porzione del paragrafo "
                        "non entra nello spazio disponibile."
                    )

                first.drawOn(pdf, 42, y - first_height)
                y -= first_height + 5

                # Solo le porzioni rimanenti proseguono
                # nel normale ciclo di impaginazione.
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

        pdf.drawImage(
            str(logo_png),
            100,
            page_h - 260,
            width=page_w - 200,
            height=170,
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
        f"Timeframe: <b>M5</b> · esclusivamente barre chiuse",
        f"Ultima barra: <b>{safe(result['last_bar_open_utc'])}</b>",
        f"Prezzo di chiusura: <b>{fmt(price)}</b>",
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
        "Rapporto generato dai dati M5 già acquisiti da Yahoo Discovery",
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
            f"Ultime {min(slow, len(plot_df))} barre M5 chiuse · "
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
                f"({fmt(float(level.get('ratio', 0)) * 100, 1)}%) · "
                f"<b>{fmt(level['price'])}</b> · {standard}"
            )

    next_page = add_story_page(
        "Fibonacci · Le aree in cui il trend deve dimostrare la propria forza",
        "Livelli derivati esclusivamente dagli swing confermati dal motore RDX.",
        fib_paragraphs,
        next_page,
    )

    # SEZIONE STRUTTURALE: DIECI PATTERN, PIVOT, S/R E TRENDLINE
    next_page = add_story_page(
        "Struttura del prezzo · Dieci pattern M5",
        "Configurazioni, evidenze reali, livelli strutturali e confronto con gli indicatori.",
        structure_story(),
        next_page,
    )

    # SINTESI DIALETTICA E SCENARI
    votes = list(pairs.values())
    bullish = result["bullish_pairs"]
    bearish = result["bearish_pairs"]
    rsi = float(result["rsi14"])
    macd = float(result["macd"])
    macd_signal = float(result["macd_signal"])
    zone = result.get("current_zone", {})
    state = str(zone.get("market_state", "NON DISPONIBILE"))
    vol_position = str(vi.get("vwap_position", "UNAVAILABLE"))

    synthesis = []

    synthesis.append(
        f"Il quadro EMA complessivo è <b>{safe(result['direction'])}</b>: "
        f"{bullish} coppie rialziste e {bearish} ribassiste. "
        "La lettura non va ridotta al conteggio: le coppie hanno velocità "
        "diverse e quindi pesi temporali differenti."
    )

    if rsi >= 70:
        synthesis.append(
            f"RSI a {fmt(rsi)}: il momentum è elevato. Questo può riflettere "
            "forza persistente, ma aumenta anche il rischio di una pausa "
            "o di un ritracciamento. Non equivale automaticamente a un segnale "
            "di vendita."
        )
    elif rsi <= 30:
        synthesis.append(
            f"RSI a {fmt(rsi)}: il momentum è depresso. Può indicare pressione "
            "ribassista persistente oppure una condizione da cui può partire "
            "un recupero. Serve una reazione del prezzo per distinguere "
            "le due possibilità."
        )
    else:
        synthesis.append(
            f"RSI a {fmt(rsi)}: il momentum non si trova nelle tradizionali "
            "fasce estreme. La direzione va letta insieme alla struttura "
            "EMA e al comportamento dei volumi."
        )

    macd_text = (
        "MACD sopra la signal line" if macd > macd_signal else
        "MACD sotto la signal line" if macd < macd_signal else
        "MACD allineato alla signal line"
    )
    synthesis.append(
        f"{macd_text} (MACD {fmt(macd)}, signal {fmt(macd_signal)}). "
        "È una conferma di momentum, non una prova autonoma della "
        "continuazione del trend."
    )

    synthesis.append(
        f"Il contesto di zona è {safe(state.replace('_', ' ').lower())}; "
        f"la VWAP risulta {safe(vol_position.replace('_', ' ').lower())}. "
        "Questi elementi vanno confrontati con le aree Fibonacci e con "
        "la qualità della partecipazione."
    )

    if bullish > bearish:
        synthesis.append(
            "<b>Scenario favorevole:</b> la prevalenza delle coppie EMA "
            "è rialzista. La continuità richiederebbe tenuta delle medie "
            "più lente, massimi/minimi coerenti, partecipazione non "
            "in deterioramento e reazioni costruttive sulle aree tecniche."
        )
        synthesis.append(
            "<b>Scenario contrario:</b> perdita delle medie di riferimento, "
            "peggioramento di OBV/CMF, permanenza sotto VWAP o rottura "
            "dei supporti strutturali indebolirebbero la lettura positiva."
        )
    elif bearish > bullish:
        synthesis.append(
            "<b>Scenario favorevole alla continuità ribassista:</b> "
            "la prevalenza EMA è negativa. La conferma richiederebbe "
            "incapacità di recuperare le medie, massimi decrescenti "
            "e partecipazione coerente nelle fasi di pressione."
        )
        synthesis.append(
            "<b>Scenario contrario:</b> recupero stabile delle medie, "
            "miglioramento di OBV/CMF e superamento delle resistenze "
            "strutturali metterebbero in discussione la prevalenza ribassista."
        )
    else:
        synthesis.append(
            "<b>Scenario aperto:</b> le coppie EMA sono bilanciate. "
            "Non emerge una prevalenza direzionale netta; è preferibile "
            "attendere conferme da struttura, volumi e livelli tecnici."
        )

    synthesis.append(
        "<b>La faina conclude:</b> non basta sapere dove si trova il prezzo. "
        "Bisogna capire chi accompagna il movimento, dove il mercato "
        "incontra resistenza e quali segnali potrebbero smentire la prima "
        "interpretazione. Il trend resta una tesi da verificare, non "
        "una certezza da proclamare."
    )
    synthesis.append(
        "<b>Metodo:</b> analisi su barre M5 chiuse e dataframe già acquisito. "
        "Indicatori OHLCV volumetrici non equivalenti a order-flow bid/ask. "
        "Livelli Fibonacci subordinati alla conferma degli swing."
    )
    synthesis.append(
        "<b>Disclaimer:</b> analisi tecnica a scopo informativo e didattico. "
        "Non costituisce consulenza finanziaria né raccomandazione "
        "personalizzata di acquisto o vendita."
    )

    add_story_page(
        "La lettura complessiva · La storia del trend",
        "Conferme, contraddizioni e condizioni da monitorare.",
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
