"""Gap scanner: detect unfilled opening gaps and price approaches to gap-fill levels.

Uses the shared Market Data Hub only. It never writes to the immutable collector ledger.
Daily bars are the first-stage filter; 1 hour bars are fetched only for symbols
with a recent, still-open gap. A gap is an observation, not a directional trade signal.
"""
from __future__ import annotations

import csv
import logging
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

import market_data_hub
from chart_branding import add_project_logo, add_project_legend

ROOT = Path(__file__).resolve().parent
MASTER = ROOT / "data" / "equity_master.csv"
MIN_GAP_PCT = 0.8
MAX_APPROACH_PCT = 1.75
IMMINENT_PCT = 0.35
LOOKBACK_SESSIONS = 6


def load_universe(master_path=MASTER):
    """Verified cash equities only: Italy (including Mid Cap) and US NASDAQ/NYSE."""
    symbols = []
    with Path(master_path).open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            exchange = (row.get("exchange") or "").strip().upper()
            status = (row.get("isin_status") or "").strip().lower()
            universe = (row.get("universe") or "").strip().upper()
            ticker = (row.get("ticker") or "").strip().upper()
            is_equity_market = exchange in {"BORSA ITALIANA", "NASDAQ", "NYSE"}
            if ticker and is_equity_market and status == "verified" and universe not in {"INDEX", "COMMODITY"}:
                symbols.append(ticker)
    return list(dict.fromkeys(symbols))


def _ohlcv(frame):
    if frame is None or frame.empty:
        return None
    x = frame.rename(columns=str.title).copy()
    required = ["Open", "High", "Low", "Close", "Volume"]
    if not set(required).issubset(x.columns):
        return None
    x = x[required].apply(pd.to_numeric, errors="coerce").dropna(subset=["Open", "High", "Low", "Close"])
    x = x.sort_index()
    return x if not x.empty else None


def _gap_candidates(daily, lookback=LOOKBACK_SESSIONS, min_gap_pct=MIN_GAP_PCT):
    """Return recent unfilled gaps; a later touch of the prior close means filled."""
    d = _ohlcv(daily)
    if d is None or len(d) < 16:
        return []
    true_range = pd.concat([
        d["High"] - d["Low"],
        (d["High"] - d["Close"].shift()).abs(),
        (d["Low"] - d["Close"].shift()).abs(),
    ], axis=1).max(axis=1)
    atr = float(true_range.tail(14).mean())
    last_i = len(d) - 1
    start_i = max(1, last_i - int(lookback) + 1)
    candidates = []
    for i in range(start_i, last_i + 1):
        prev_close = float(d["Close"].iloc[i - 1])
        gap_open = float(d["Open"].iloc[i])
        if prev_close <= 0 or gap_open <= 0:
            continue
        gap_pct = (gap_open / prev_close - 1.0) * 100.0
        threshold = max(float(min_gap_pct), (atr / prev_close * 100.0) * 0.30)
        if abs(gap_pct) < threshold:
            continue
        side = "UP" if gap_pct > 0 else "DOWN"
        # A gap is filled once a subsequent session trades back to the prior close.
        later = d.iloc[i:]
        filled = bool((later["Low"] <= prev_close).any()) if side == "UP" else bool((later["High"] >= prev_close).any())
        if filled:
            continue
        candidates.append({
            "gap_side": side,
            "gap_pct": float(gap_pct),
            "gap_open": gap_open,
            "fill_price": prev_close,
            "gap_date": pd.Timestamp(d.index[i]).isoformat(),
            "age_sessions": int(last_i - i),
            "gap_low": min(prev_close, gap_open),
            "gap_high": max(prev_close, gap_open),
        })
    return candidates


def _approach(symbol, daily, intraday, candidates, max_approach_pct=MAX_APPROACH_PCT):
    x = _ohlcv(intraday)
    if x is None or len(x) < 8:
        return None
    # Conservatively ignore the most recent potentially-forming 1 hour candle.
    x = x.iloc[:-1]
    if len(x) < 7:
        return None
    price = float(x["Close"].iloc[-1])
    if not np.isfinite(price) or price <= 0:
        return None
    previous = float(x["Close"].iloc[-5])
    recent_change = (price / previous - 1.0) * 100.0 if previous > 0 else 0.0
    eligible = []
    for gap in candidates:
        fill = float(gap["fill_price"])
        if gap["gap_side"] == "UP":
            if price <= fill:
                continue
            distance = (price / fill - 1.0) * 100.0
            moving_toward = recent_change < -0.05
        else:
            if price >= fill:
                continue
            distance = (fill / price - 1.0) * 100.0
            moving_toward = recent_change > 0.05
        is_new_gap = int(gap.get("age_sessions", 99)) == 0
        if distance > max_approach_pct and not is_new_gap:
            continue
        if not moving_toward and distance > IMMINENT_PCT and not is_new_gap:
            continue
        item = dict(gap)
        item.update({
            "symbol": symbol,
            "price": price,
            "distance_pct": float(distance),
            "recent_change_pct": float(recent_change),
            "moving_toward": bool(moving_toward),
            "timestamp": pd.Timestamp(x.index[-1]).isoformat(),
            "intraday": x.tail(80).copy(),
            "status": ("NUOVO GAP — ANCORA APERTO" if is_new_gap else "QUASI COMPLETATO" if distance <= IMMINENT_PCT else "IN AVVICINAMENTO"),
            "is_new_gap": is_new_gap,
        })
        eligible.append(item)
    if not eligible:
        return None
    # Prefer the nearest unfilled level, then the most recent gap.
    return sorted(eligible, key=lambda z: (z["distance_pct"], z["age_sessions"]))[0]


def analyze_symbol(symbol, daily=None, intraday=None):
    """Single-symbol lookup for /analisi; cached requests are reused across scanners."""
    symbol = str(symbol or "").strip().upper()
    if not symbol:
        return None
    if daily is None:
        daily = market_data_hub.history(symbol, period="3mo", interval="1d", auto_adjust=True, actions=False, timeout=12)
    candidates = _gap_candidates(daily)
    if not candidates:
        return None
    if intraday is None:
        intraday = market_data_hub.history(symbol, period="5d", interval="1h", auto_adjust=True, prepost=False, timeout=12)
    return _approach(symbol, daily, intraday, candidates)



def _premarket_candidate(symbol, daily, extended, now=None, min_gap_pct=MIN_GAP_PCT):
    """Return an indicative US pre-market gap, never an official opening gap."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    now_et = now or datetime.now(ZoneInfo("America/New_York"))
    now_et = now_et.replace(tzinfo=ZoneInfo("America/New_York")) if now_et.tzinfo is None else now_et.astimezone(ZoneInfo("America/New_York"))
    if now_et.weekday() >= 5 or now_et.hour * 60 + now_et.minute >= 570:
        return None
    d, x = _ohlcv(daily), _ohlcv(extended)
    if d is None or x is None or d.empty or len(x) < 2:
        return None
    previous_close = float(d["Close"].iloc[-1])
    if not np.isfinite(previous_close) or previous_close <= 0:
        return None
    try:
        idx = pd.DatetimeIndex(x.index)
        if idx.tz is None:
            return None
        et = idx.tz_convert("America/New_York")
        mins = et.hour * 60 + et.minute
        x = x.loc[(et.date == now_et.date()) & (mins >= 240) & (mins < 570)].copy()
        if x.empty:
            return None
        last_stamp = pd.Timestamp(x.index[-1])
        age = (now_et - last_stamp.tz_convert("America/New_York").to_pydatetime()).total_seconds() / 60
        if age < -2 or age > 20:
            return None
    except Exception:
        return None
    price = float(x["Close"].iloc[-1])
    if not np.isfinite(price) or price <= 0:
        return None
    pct = (price / previous_close - 1) * 100
    if abs(pct) < float(min_gap_pct):
        return None
    side = "UP" if pct > 0 else "DOWN"
    first = float(x["Open"].iloc[0])
    move = (price / first - 1) * 100 if first > 0 else 0.0
    low, high = sorted((previous_close, price))
    return {
        "symbol": symbol, "gap_side": side, "gap_pct": float(pct),
        "gap_open": price, "fill_price": previous_close,
        "gap_date": now_et.date().isoformat(), "age_sessions": 0,
        "gap_low": low, "gap_high": high, "price": price,
        "distance_pct": abs(pct), "recent_change_pct": float(move),
        "moving_toward": bool(move < -0.05 if side == "UP" else move > 0.05),
        "timestamp": last_stamp.isoformat(), "intraday": x.tail(80).copy(),
        "status": "PRE-MARKET — GAP POTENZIALE, NON CONFERMATO",
        "is_new_gap": True, "session_type": "PREMARKET",
        "premarket_volume": int(pd.to_numeric(x["Volume"], errors="coerce").fillna(0).sum()),
        "quote_age_minutes": float(age),
    }


def _scan_one(symbol):
    try:
        daily = market_data_hub.history(symbol, period="3mo", interval="1d", auto_adjust=True, actions=False, timeout=12)
        candidates = _gap_candidates(daily)
        if candidates:
            intraday = market_data_hub.history(symbol, period="5d", interval="1h", auto_adjust=True, prepost=False, timeout=12)
            opened = _approach(symbol, daily, intraday, candidates)
            if opened:
                return opened
        if not str(symbol).upper().endswith(".MI"):
            from datetime import datetime
            from zoneinfo import ZoneInfo
            now_et = datetime.now(ZoneInfo("America/New_York"))
            if now_et.weekday() < 5 and now_et.hour * 60 + now_et.minute < 570:
                extended = market_data_hub.history(symbol, period="5d", interval="5m", auto_adjust=True, prepost=True, timeout=12)
                return _premarket_candidate(symbol, daily, extended, now=now_et)
        return None
    except Exception as exc:
        logging.debug("Gap scan %s failed: %s", symbol, type(exc).__name__)
        return None


def scan(max_results=20, symbols=None, master_path=MASTER, workers=8):
    """Parallel daily first-pass; fetch 1h only for names with recent open gaps."""
    universe = list(dict.fromkeys(symbols if symbols is not None else load_universe(master_path)))
    if not universe:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(int(workers), 12)), thread_name_prefix="gap-scan") as pool:
        results = [x for x in pool.map(_scan_one, universe) if x is not None]
    # BNP is preferred for the current spot only when it supplies a timestamped,
    # genuinely live last price. Yahoo remains the source of OHLC gap structure
    # and extended-hours data; no BNP previous-close value is treated as live.
    if results:
        try:
            from bnp_gap_quotes import collect_fresh_quotes, apply_quotes
            quotes = collect_fresh_quotes(master_path=master_path)
            results = apply_quotes(results, quotes)
        except Exception as exc:
            logging.warning("BNP gap quote overlay unavailable: %s", type(exc).__name__)
    return sorted(results, key=lambda x: (x["age_sessions"], x["distance_pct"], -abs(x["gap_pct"])))[:max_results]


def format_report(items):
    if not items:
        return (
            "🕳️ GAP — nessun gap recente ancora aperto o in avvicinamento al livello di riempimento. "
            "Non vengono mostrati gap già riempiti o prezzi non confermati."
        )
    lines = [
        "🕳️ GAP — APERTURE ANOMALE E POSSIBILE CHIUSURA",
        "Priorità ai gap appena aperti; seguono i gap precedenti con prezzo in avvicinamento. Dati 1h, ultima candela chiusa.",
        "",
    ]
    for item in items:
        direction = "GAP UP" if item["gap_side"] == "UP" else "GAP DOWN"
        toward = ("si muove verso il riempimento" if item["moving_toward"] else
                  "nuova apertura: monitorare un eventuale rientro" if item.get("is_new_gap") else
                  "livello molto vicino; movimento non ancora confermato")
        lines.extend([
            f"• *{item['symbol']}* — {direction} {item['gap_pct']:+.2f}% | {item['status']}",
            f"  {'Prezzo pre-market indicativo' if item.get('session_type') == 'PREMARKET' else 'Apertura gap ufficiale'}: {item['gap_open']:.3f} | chiusura precedente/livello gap: {item['fill_price']:.3f}",
            f"  Prezzo: {item['price']:.3f} | distanza dal riempimento: {item['distance_pct']:.2f}% | fonte: {item.get('price_source', 'Yahoo Finance 1h')}",
            f"  Gap colmato: {_gap_fill_progress(item):.0f}% | residuo: {max(0.0, 100.0 - _gap_fill_progress(item)):.0f}% | target 100%: {item['fill_price']:.3f}",
            f"  Scenario: {'↓ verso il target' if item['gap_side'] == 'UP' and item['moving_toward'] else '↑ verso il target' if item['gap_side'] == 'DOWN' and item['moving_toward'] else 'movimento verso il target non confermato'} — non è una previsione garantita.",
            f"  Età: {item['age_sessions']} sedute | variazione recente 1h: {item['recent_change_pct']:+.2f}% — {toward}",
            f"  Ultimo dato: {item.get('price_timestamp', item['timestamp'])}" + (f" | età dato: {item.get('price_age_minutes', item.get('quote_age_minutes', 0)):.0f} min" if item.get('price_source') == 'BNP Paribas' or item.get('session_type') == 'PREMARKET' else "") + (f" | volume pre-market: {item.get('premarket_volume', 0):,}" if item.get('session_type') == 'PREMARKET' else ""),
        ])
    lines += [
        "",
        "Interpretazione: un gap up che scende verso la chiusura precedente può riempirsi; un gap down che risale può fare altrettanto.",
        "Il riempimento non è garantito. /GAP è un radar di livelli, non un segnale LONG/SHORT né un ordine.",
        "PRE-MARKET: prezzo indicativo, non è il prezzo ufficiale di apertura; liquidità ridotta e spread potenzialmente ampi. Il gap diventa confermato solo confrontando l'apertura ufficiale con la chiusura precedente.",
        "Fonti: OHLC e struttura del gap da Yahoo tramite cache condivisa; prezzo spot BNP Paribas prioritario solo se 'ultimo prezzo' con timestamp verificabile e aggiornato (massimo 30 minuti). Se BNP non supera questi controlli resta Yahoo. Extended-hours USA da Yahoo prepost e sempre indicativi.",
    ]
    return "\n".join(lines)


def _gap_fill_progress(item):
    """Percentage of the original gap traversed by the current price, clamped to 0..100."""
    low = float(item["gap_low"]) if "gap_low" in item else min(float(item["fill_price"]), float(item["gap_open"]))
    high = float(item["gap_high"]) if "gap_high" in item else max(float(item["fill_price"]), float(item["gap_open"]))
    width = high - low
    if width <= 0:
        return 0.0
    price = float(item["price"])
    if item["gap_side"] == "UP":
        progress = (high - price) / width * 100.0
    else:
        progress = (price - low) / width * 100.0
    return float(np.clip(progress, 0.0, 100.0))


def _gap_operational_note(item):
    progress = _gap_fill_progress(item)
    remaining = max(0.0, 100.0 - progress)
    target, current = float(item["fill_price"]), float(item["price"])
    toward = bool(item.get("moving_toward"))
    if item["gap_side"] == "UP":
        movement = "pressione in discesa verso il target" if toward else "movimento verso il target non confermato"
        weakening = "un recupero del prezzo indebolisce lo scenario di riempimento"
    else:
        movement = "pressione in salita verso il target" if toward else "movimento verso il target non confermato"
        weakening = "una nuova discesa del prezzo indebolisce lo scenario di riempimento"
    return (
        f"Gap colmato: {progress:.0f}% | residuo: {remaining:.0f}%\n"
        f"Chiusura 100%: {target:.3f} | prezzo: {current:.3f}\n"
        f"Distanza dal target: {abs(current-target):.3f}\n"
        f"Scenario condizionale: {movement}; {weakening}.\n"
        "Il target è un livello tecnico, non una garanzia."
    )


def plot_gap_chart(items, path=None, title="GAP — livelli ancora aperti"):
    """Create exactly one branded, white-background candlestick PNG per ticker."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib.ticker import MaxNLocator
    from io import BytesIO
    from PIL import Image
    import cairosvg

    selected = [x for x in items if x.get("intraday") is not None]
    if not selected:
        return None
    if len(selected) != 1:
        raise ValueError("plot_gap_chart accepts exactly one ticker per PNG")
    item = selected[0]
    frame = _ohlcv(item["intraday"])
    if frame is None or frame.empty:
        return None
    frame = frame.tail(72)
    own_path = path is None
    if own_path:
        fd, path = tempfile.mkstemp(prefix=f"simulazionario-gap-{item['symbol']}-", suffix=".png")
        os.close(fd)

    fig = plt.figure(figsize=(13.2, 8.0), dpi=180, facecolor="white")
    ax = fig.add_axes([.075, .245, .87, .538], facecolor="white")
    ax.grid(True, color="#dce2e8", linewidth=.65, alpha=.9)
    ax.tick_params(colors="#273444", labelsize=8)
    for spine in ax.spines.values():
        spine.set_color("#aeb8c2")

    xs = np.arange(len(frame), dtype=float)
    stamps = pd.DatetimeIndex(frame.index)
    gap_day = str(item.get("gap_date", ""))[:10]
    matching = [i for i, stamp in enumerate(stamps) if stamp.strftime("%Y-%m-%d") == gap_day]
    gap_x = float(matching[0]) if matching else 0.0
    low, high = float(item["gap_low"]), float(item["gap_high"])
    fill, opening, current = float(item["fill_price"]), float(item["gap_open"]), float(item["price"])
    zone = "#e0a02b" if item["gap_side"] == "UP" else "#4d8ed8"
    progress = _gap_fill_progress(item)

    ax.add_patch(Rectangle((gap_x-.5, low), max(len(frame)-gap_x+.5, 1), high-low,
                           facecolor=zone, edgecolor=zone, linewidth=1.5,
                           linestyle="--", alpha=.18, zorder=1,
                           label=f"AREA GAP {low:.3f}–{high:.3f}"))
    for x, (_, candle) in zip(xs, frame.iterrows()):
        o, h, l, c = (float(candle[k]) for k in ("Open", "High", "Low", "Close"))
        color = "#15966b" if c >= o else "#d94b55"
        ax.vlines(x, l, h, color=color, linewidth=1.15, zorder=2)
        bottom = min(o, c)
        height = max(abs(c-o), max(abs(c)*0.00008, 1e-8))
        ax.add_patch(Rectangle((x-.32, bottom), .64, height,
                               facecolor=color, edgecolor=color, linewidth=.7, zorder=3))
    ax.axhline(fill, color="#2476c8", linewidth=2.1, linestyle="--",
               label=f"CHIUSURA 100% / TARGET {fill:.3f}", zorder=4)
    ax.axhline(opening, color="#b87916", linewidth=1.7, linestyle=":",
               label=f"APERTURA GAP {opening:.3f}", zorder=4)
    ax.scatter([xs[-1]], [current], color="#202020", edgecolor="white", s=58, zorder=6,
               label=f"PREZZO {current:.3f}")
    tick_idx = np.unique(np.linspace(0, len(frame)-1, min(8, len(frame)), dtype=int))
    ax.set_xticks(tick_idx)
    ax.set_xticklabels([stamps[i].strftime("%d/%m %H:%M") for i in tick_idx], fontsize=7)
    ax.set_xlim(-1, len(frame)+1)
    ax.set_ylabel("PREZZO", color="#273444", fontsize=9)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=11))
    add_project_logo(fig,f"{item['symbol']}  |  GAP {item['gap_side']} {item['gap_pct']:+.2f}%  |  {item.get('status','APERTO')}")
    add_project_legend(fig,ax,ncol=2,fontsize=6.8)

    # Operational panel is part of the same single-ticker graphic.
    note = _gap_operational_note(item)
    fig.text(.075, .195, "LETTURA OPERATIVA", fontsize=10, weight="bold", color="#17212b")
    fig.text(.075, .155, note, fontsize=9.2, color="#273444", linespacing=1.45,
             bbox={"boxstyle":"round,pad=.55","fc":"#f5f7f9","ec":zone,"alpha":1})
    fig.text(.075, .075,
             f"Gap {item['gap_side']}  •  {progress:.0f}% colmato  •  residuo {max(0.0,100.0-progress):.0f}%  •  Dato {item.get('price_timestamp',item.get('timestamp','n/d'))}",
             fontsize=8, color="#526170")

    fig.savefig(path, facecolor="white", dpi=180)
    plt.close(fig)
    return path

def cleanup_chart(path):
    try:
        if path and str(path).startswith(tempfile.gettempdir()):
            os.remove(path)
    except OSError:
        pass
