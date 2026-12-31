"""Selective multi-timeframe candlestick scanner and branded chart cards."""
from __future__ import annotations
import logging
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import market_data_hub
import pandas as pd
import yaml

from pattern_engine import detect_pattern, evaluate_evidence
from chart_branding import add_project_logo, add_project_legend


def _pattern(frame):
    """Compatibility entry point shared with earlier tests and scanner integrations."""
    return detect_pattern(frame)

FRAMES = (("4h", "60d", "1h"), ("60m", "60d", "60m"),
          ("1h", "30d", "1h"), ("5m", "5d", "5m"), ("1m", "5d", "1m"))
FRESH_MINUTES = {"4h": 600, "60m": 150, "1h": 50, "5m": 18, "1m": 7}
MIN_TARGET_PCT = 0.008
MIN_RR = 1.8


def _get(symbol, period, interval):
    try:
        d = market_data_hub.history(symbol, period=period, interval=interval, prepost=False, timeout=10)
        d = d.dropna(subset=["Open", "High", "Low", "Close"])
        if len(d) < 22:
            return None
        bar_minutes = {"1h": 240, "60m": 60, "1h": 15, "5m": 5, "1m": 1}.get(interval, 60)
        if interval == "1h":
            d = d.resample("4h").agg({"Open":"first", "High":"max", "Low":"min",
                                      "Close":"last", "Volume":"sum"}).dropna()
        # Never classify a candle that is still forming: its shape can change before close.
        last_open = pd.Timestamp(d.index[-1])
        last_open = last_open.tz_localize("UTC") if last_open.tzinfo is None else last_open.tz_convert("UTC")
        if pd.Timestamp.now(tz="UTC") < last_open + pd.Timedelta(minutes=bar_minutes):
            d = d.iloc[:-1]
        if len(d) < 22:
            return None
        stamp = pd.Timestamp(d.index[-1])
        stamp = stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
        age = (datetime.now(timezone.utc) - stamp.to_pydatetime()).total_seconds() / 60
        if age < -5:
            return None
        d.attrs.update(stamp=stamp.strftime("%Y-%m-%d %H:%M UTC"), age_min=max(0, age))
        return d
    except Exception as exc:
        logging.debug("Candles %s %s unavailable: %s", symbol, interval, type(exc).__name__)
        return None


def _trend_side(d):
    close = pd.Series(d["Close"].astype(float))
    ema = close.ewm(span=20, adjust=False).mean()
    last, prior = float(close.iloc[-1]), float(ema.iloc[-4])
    now = float(ema.iloc[-1])
    return "LONG" if last > now and now > prior else (
        "SHORT" if last < now and now < prior else "NEUTRAL")


def _make_png(item):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    import matplotlib.ticker as mticker

    d = item["chart_data"]
    fig = plt.figure(figsize=(11.5, 7.0), dpi=170, facecolor="white")
    ax = fig.add_axes([.09, .19, .84, .578], facecolor="white")
    ax.grid(True, color="#d9dee7", linewidth=.65, alpha=.8)
    ax.tick_params(colors="#263238", labelsize=8)
    for spine in ax.spines.values():
        spine.set_color("#aeb7c2")
    width = .58
    start = max(0, len(d) - 48)
    view = d.iloc[start:].reset_index(drop=True)
    for i, row in view.iterrows():
        up = float(row.Close) >= float(row.Open)
        color = "#29c78a" if up else "#ff647c"
        ax.vlines(i, float(row.Low), float(row.High), color=color, linewidth=1.15, zorder=2)
        bottom = min(float(row.Open), float(row.Close))
        height = max(abs(float(row.Close)-float(row.Open)), max(float(row.High)-float(row.Low), 1e-8)*.012)
        ax.add_patch(Rectangle((i-width/2, bottom), width, height,
                               facecolor=color, edgecolor=color, linewidth=.5, zorder=3))
    p = item["patterns"][item["lead_tf"]]
    colors = {"entry":"#f5c451", "stop":"#ff647c", "target":"#29c78a", "price":"#6ca8ff"}
    for key, label, style in (("entry","ATTIVAZIONE","-"),("stop","INVALIDAZIONE","--"),
                              ("target","OBIETTIVO","--"),("price","PREZZO","-")):
        val = item[key]
        ax.axhline(val, color=colors[key], lw=1.65 if key in ("entry","price") else 1.25,
                   ls=style, label=f"{label}  {val:.3f}")
    ax.axhspan(p["low"], p["high"], color="#f5c451", alpha=.10, zorder=1)
    count = int(p.get("candle_count", 1))
    ax.axvspan(max(0, len(view)-count-.5), len(view)-.5, color="#f5c451", alpha=.16, zorder=1)
    ax.annotate(p["name"], xy=(len(view)-1, float(view["Close"].iloc[-1])),
                xytext=(max(1, len(view)-min(count+5, 12)), float(view["High"].tail(12).max())),
                arrowprops=dict(arrowstyle="->", color="#9a6700", lw=1.2),
                color="#6b4b00", fontsize=8, weight="bold",
                bbox=dict(boxstyle="round,pad=.25", fc="#fff7d6", ec="#d6a800", alpha=.95))
    ax.set_xlim(-1, len(view))
    ax.yaxis.set_major_locator(mticker.MaxNLocator(9))
    ax.set_xticks([])  # intentionally no cluttered date/time numerals
    ax.set_ylabel("PREZZO", color="#263238", fontsize=9, labelpad=10)
    fig.text(.46, .89, item["symbol"], color="#17212b", fontsize=17, weight="bold", wrap=True)
    fig.text(.46, .845, f"{item['side']}  /  {p['name']}  /  guida {item['lead_tf']}",
             color=("#29c78a" if item["side"] == "LONG" else "#ff647c"), fontsize=9, weight="bold")
    add_project_logo(fig)
    add_project_legend(fig,ax,ncol=2,fontsize=6.8)
    fig.text(.09, .125, item["plain"], color="#202a35", fontsize=9, wrap=True)
    fig.text(.09, .075, f"MARKET PATTERN LAB  •  MULTI-TIMEFRAME  •  EVIDENZA {item['evidence_score']}/100 · {item['evidence_label']}", color="#64717d", fontsize=7.5)
    fig.text(.09, .035, "Schema tecnico condizionale • non è una probabilità di profitto",
             color="#64717d", fontsize=7)
    path = Path(tempfile.gettempdir()) / f"candles_{item['symbol'].replace('.', '_')}.png"
    fig.savefig(path, facecolor=fig.get_facecolor())
    plt.close(fig)
    return str(path)


def scan_candles(max_results=5, generate_charts=True, include_chart_data=True, symbols=None):
    """Scan an explicit universe when supplied; reject weak major frames before fetching lower TFs."""
    if symbols is None:
        try:
            with open("config.yaml", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            symbols = list(dict.fromkeys(cfg.get("watchlist_it", []) + cfg.get("watchlist_us", [])))
        except Exception:
            symbols = []
    else:
        symbols = list(dict.fromkeys(
            str(symbol).strip().upper() for symbol in symbols if str(symbol).strip()
        ))

    out = []
    started = __import__("time").monotonic()
    logging.info("Candles scan started: %d symbols; major-frame prefilter enabled", len(symbols))
    for index, symbol in enumerate(symbols, 1):
        if index == 1 or index % 10 == 0:
            logging.info("Candles scan progress: %d/%d symbols; promoted=%d; elapsed=%.1fs; current=%s",
                         index, len(symbols), len(out), __import__("time").monotonic()-started, symbol)
        frames, patterns = {}, {}
        # First fetch only the two decision frames. Most symbols fail this gate,
        # so lower-timeframe requests are avoided unless a major-frame pattern exists.
        for tf, period, interval in FRAMES:
            if tf not in ("4h", "60m"):
                continue
            d = _get(symbol, period, interval)
            if d is None or d.attrs.get("age_min", 999) > FRESH_MINUTES[tf]:
                continue
            frames[tf] = d
            pat = _pattern(d)
            if pat:
                pat.update(fresh=True, stamp=d.attrs.get("stamp", "n/d"),
                           age_min=d.attrs.get("age_min", 999))
                patterns[tf] = pat

        if not all(tf in frames for tf in ("4h", "60m")):
            continue
        major = {"4h": _trend_side(frames["4h"]), "60m": _trend_side(frames["60m"])}
        if major["4h"] != major["60m"] or major["4h"] == "NEUTRAL":
            continue
        side = major["4h"]
        lead_tf = "4h" if "4h" in patterns and patterns["4h"]["side"] == side else "60m"
        if lead_tf not in patterns or patterns[lead_tf]["side"] != side:
            continue

        # Only candidates passing both major frames receive intraday fetches.
        for tf, period, interval in FRAMES:
            if tf in ("4h", "60m"):
                continue
            d = _get(symbol, period, interval)
            if d is None or d.attrs.get("age_min", 999) > FRESH_MINUTES[tf]:
                continue
            frames[tf] = d
            pat = _pattern(d)
            if pat:
                pat.update(fresh=True, stamp=d.attrs.get("stamp", "n/d"),
                           age_min=d.attrs.get("age_min", 999))
                patterns[tf] = pat

        # Lower timeframes confirm direction through price/EMA structure, not by requiring
        # a second named candle pattern. 1m is timing only and cannot rescue a weak setup.
        lower = {tf: _trend_side(frames[tf]) for tf in ("1h", "5m", "1m") if tf in frames}
        if len(lower) < 1:
            continue
        evidence = evaluate_evidence(patterns[lead_tf], major, lower)
        if not evidence["promoted"]:
            continue
        latest_tf = next((tf for tf in ("1m", "5m", "1h", "60m", "4h") if tf in frames), None)
        if latest_tf is None:
            continue
        price = float(frames[latest_tf]["Close"].iloc[-1])
        control = patterns[lead_tf]
        buffer = max((control["high"] - control["low"]) * .12, price * .001)
        entry = control["high"] + buffer if side == "LONG" else control["low"] - buffer
        stop = control["low"] - buffer if side == "LONG" else control["high"] + buffer
        if (side == "LONG" and price >= entry) or (side == "SHORT" and price <= entry):
            continue
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        target = entry + 2.2 * risk if side == "LONG" else entry - 2.2 * risk
        target_pct = abs(target - price) / price
        rr = abs(target - entry) / risk
        if target_pct < MIN_TARGET_PCT or rr < MIN_RR:
            continue
        agree = [tf for tf, val in {**major, **lower}.items() if val == side]
        plain = (f"{control['name']}: {control['meaning']}. "
                 f"Struttura 4h e 60m concorde; EMA20 e pendenza coerenti. "
                 f"Volume relativo {control.get('volume_ratio'):.2f}x la mediana 20 "
                 f"se disponibile. Attivazione solo oltre {entry:.3f}; "
                 f"invalidazione sotto/sopra {stop:.3f}; obiettivo {target:.3f}.")
        item = dict(symbol=symbol, side=side, price=price, entry=entry, stop=stop,
                    target=target, rr=rr, target_pct=target_pct, agree=agree, opp=[],
                    patterns=patterns, lead_tf=lead_tf, evidence_score=evidence["evidence_score"],
                    evidence_label=evidence["label"], evidence=evidence, plain=plain)
        if include_chart_data:
            item["chart_data"] = frames[lead_tf].tail(48).copy()
        out.append(item)

    selected = sorted(out, key=lambda x: (-x["patterns"][x["lead_tf"]].get("priority", 0), -x["evidence_score"], -x["rr"], -x["target_pct"]))[:max_results]
    if generate_charts:
        for item in selected:
            try:
                item["chart"] = _make_png(item)
            except Exception as exc:
                logging.warning("Candlestick PNG %s failed: %s", item["symbol"], type(exc).__name__)
                item["chart"] = None
    logging.info("Candles scan completed: %d/%d promoted; elapsed=%.1fs",
                 len(out), len(symbols), __import__("time").monotonic()-started)
    return selected


def format_candles(items):
    if not items:
        return ("🕯️ CANDELE — nessun setup promosso ai controlli di conferma.\n"
                "Filtro: pattern 4h/60m, trend EMA20 concorde, volume relativo e struttura 1h/5m. "
                "Movimento potenziale minimo 0,8%; dati intraday stale (oltre 2 ore sui timeframe maggiori) esclusi. "
                "Il solo nome di una figura non genera un segnale.")
    lines = ["🕯️ CANDELE — SETUP CON CONFERME INDIPENDENTI",
             "Punteggio = evidenze tecniche presenti, NON probabilità statistica di successo."]
    for x in items:
        p = x["patterns"][x["lead_tf"]]
        volume = p.get("volume_ratio")
        volume_text = f"{volume:.2f}x mediana 20" if volume is not None else "non disponibile"
        lines += ["", f"◆ {x['symbol']} · {x['side']} · {x['evidence_label']} · {x['evidence_score']}/100",
                  f"Pattern osservato: {p['name']} su {x['lead_tf']} — {p['meaning']}.",
                  *([f"Scenario alternativo: {a['name']} ({a['side']}) — {a['reason']}."
                     for a in p.get("alternatives", [])[:2]]),
                  f"Conferme: 4h + 60m concordi; timeframe inferiori: {', '.join(x['agree'])}.",
                  f"Volume relativo sul timeframe guida: {volume_text}.",
                  f"Prezzo {x['price']:.3f} | attivazione {x['entry']:.3f} | invalidazione {x['stop']:.3f} | obiettivo {x['target']:.3f}",
                  f"Movimento potenziale {x['target_pct']:.2%} · rapporto rischio/rendimento {x['rr']:.1f}R",
                  x["plain"]]
    return "\n".join(lines)
