"""Directional equity screener for /LONG and /Short.

Scores are heuristic signal-quality scores (0-100), not calibrated probabilities.
Market data is fetched on demand; no broker connection or order execution.
"""
from __future__ import annotations
import market_data_hub

import logging
from datetime import datetime, timezone

import numpy as np
import pandas as pd

try:
    import yfinance as yf
except Exception:
    yf = None

try:
    from news_catalysts import assess
except Exception:
    assess = None

WEIGHTS = {
    "technical": 30,
    "momentum": 25,
    "volume": 15,
    "volatility": 10,
    "news": 15,
    "sentiment": 5,
}
ITALY = ["ENI.MI", "ISP.MI", "UCG.MI", "STLAM.MI", "ENEL.MI", "G.MI",
         "TIT.MI", "STM.MI", "RACE.MI", "MONC.MI", "PRY.MI", "LDO.MI",
         "NEXI.MI", "BAMI.MI", "BMED.MI", "TEN.MI", "A2A.MI", "TRN.MI"]
_HIGH_MOVE_EXCLUSIONS = []  # surfaced in the report, never silently hidden
USA = ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "TSLA", "JPM",
       "XOM", "AMD", "AVGO", "ORCL", "NFLX", "COST", "WMT", "LLY",
       "MU", "PYPL", "INTC", "CAT", "GE", "V", "MA", "BAC"]


def _clip(value):
    return float(max(0.0, min(100.0, value)))


def _intraday_confirmation(symbol: str, direction: str) -> dict:
    """Weighted persistence: 1h leads, then 5m and 1m. Missing data is neutral."""
    out = {"daily_change_pct": 0.0, "intraday_score": 50.0, "intraday_alignment": 0, "intraday_detail": []}
    if yf is None: return out
    try:
        d = market_data_hub.history(symbol,period="5d", interval="1d", auto_adjust=True, timeout=12)
        if d is not None and len(d) >= 2: out["daily_change_pct"] = float((d.Close.iloc[-1] / d.Close.iloc[-2] - 1) * 100)
        weighted = []; detail = []
        for interval, period, weight in (("1h","5d",3),("5m","2d",2),("1m","1d",1)):
            x = market_data_hub.history(symbol,period=period, interval=interval, auto_adjust=True, timeout=12)
            if x is None or len(x) < 26: continue
            close = pd.to_numeric(x.Close, errors="coerce").dropna().iloc[:-1]
            if len(close) < 22: continue
            if interval=="1h":
                # The last row may still be forming; validate the last closed bar's age.
                stamp=pd.Timestamp(x.index[-2])
                stamp=stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
                closed_at=stamp+pd.Timedelta(minutes=15)
                age=(pd.Timestamp.now(tz="UTC")-closed_at).total_seconds()/60
                if age < -5 or age > 50:
                    logging.debug("TOP 1h stale %s: %.1f minutes",symbol,age)
                    continue
            e20 = close.ewm(span=20,adjust=False).mean(); e50 = close.ewm(span=50,adjust=False).mean()
            roc = float((close.iloc[-1] / close.iloc[-8] - 1) * 100)
            bull = close.iloc[-1] > e20.iloc[-1] > e50.iloc[-1] and e20.iloc[-1] > e20.iloc[-4] and roc > 0
            bear = close.iloc[-1] < e20.iloc[-1] < e50.iloc[-1] and e20.iloc[-1] < e20.iloc[-4] and roc < 0
            side = 1 if bull else -1 if bear else 0
            weighted.append((side,weight)); detail.append(interval+":"+str(side)+" ROC "+format(roc,"+.2f")+"%")
        if weighted:
            value = sum(s*w for s,w in weighted) / sum(w for s,w in weighted)
            out["intraday_alignment"] = 1 if value >= .45 else -1 if value <= -.45 else 0
            out["intraday_score"] = 50 + 50*value; out["intraday_detail"] = detail
    except Exception as exc: logging.debug("Intraday unavailable %s: %s",symbol,type(exc).__name__)
    return out

def _analyze_symbol(symbol: str, direction: str):
    if yf is None:
        return None
    try:
        frame = market_data_hub.history(symbol,period="9mo", interval="1d",
                                          auto_adjust=True, actions=False, timeout=18)
        if frame is None or frame.empty or len(frame) < 65:
            return None
        frame = frame.rename(columns=str.title)
        close = pd.to_numeric(frame["Close"], errors="coerce").dropna()
        high = pd.to_numeric(frame["High"], errors="coerce").reindex(close.index)
        low = pd.to_numeric(frame["Low"], errors="coerce").reindex(close.index)
        volume = pd.to_numeric(frame["Volume"], errors="coerce").reindex(close.index).fillna(0)
        if len(close) < 65:
            return None
        price = float(close.iloc[-1])
        if not np.isfinite(price) or price <= 0:
            return None
        ema20 = close.ewm(span=20, adjust=False).mean()
        ema50 = close.ewm(span=50, adjust=False).mean()
        ema100 = close.ewm(span=100, adjust=False).mean()
        delta = close.diff()
        gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
        loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
        rsi_series = 100 - 100 / (1 + gain / loss.replace(0, np.nan))
        rsi = float(rsi_series.iloc[-1]) if pd.notna(rsi_series.iloc[-1]) else 50.0
        macd = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
        macd_signal = macd.ewm(span=9, adjust=False).mean()
        hist = float((macd - macd_signal).iloc[-1])
        hist_prev = float((macd - macd_signal).iloc[-2])
        tr = pd.concat([(high-low), (high-close.shift()).abs(), (low-close.shift()).abs()], axis=1).max(axis=1)
        atr = float(tr.rolling(14).mean().iloc[-1])
        atr_pct = atr / price * 100 if price else 0
        avg_vol = float(volume.tail(20).iloc[:-1].mean())
        vol_ratio = float(volume.iloc[-1] / avg_vol) if avg_vol > 0 else 0
        roc5 = float((close.iloc[-1] / close.iloc[-6] - 1) * 100)
        roc20 = float((close.iloc[-1] / close.iloc[-21] - 1) * 100)
        sign = 1 if direction == "LONG" else -1
        intraday = _intraday_confirmation(symbol, direction)

        # Components are directional: higher values always support requested side.
        trend_points = (
            (25 if sign * (price / float(ema20.iloc[-1]) - 1) > 0 else 0) +
            (35 if sign * (float(ema20.iloc[-1]) / float(ema50.iloc[-1]) - 1) > 0 else 0) +
            (20 if sign * (float(ema50.iloc[-1]) / float(ema100.iloc[-1]) - 1) > 0 else 0) +
            (20 if sign * (float(ema20.iloc[-1]) - float(ema20.iloc[-6])) > 0 else 0)
        )
        rsi_quality = (100 - abs(rsi - 58) * 2.0) if direction == "LONG" else (100 - abs(rsi - 42) * 2.0)
        momentum = _clip(50 + sign * (roc5 * 3.0 + roc20 * 1.2) + (15 if sign * hist > 0 else -15) + (5 if sign * (hist-hist_prev) > 0 else -5))
        volume_score = _clip(45 + min(35, max(0, vol_ratio-1) * 22) + (20 if sign * (close.iloc[-1]-close.iloc[-2]) > 0 else 0))
        volatility_score = _clip(100 - abs(atr_pct - 2.2) * 22) if atr_pct > 0 else 0

        news_score = 50.0
        sentiment_score = 50.0
        news_notes = []
        try:
            items = market_data_hub.news(symbol)[:8]
            directional = []
            for item in items:
                content = item.get("content", item) if isinstance(item, dict) else {}
                title = str(content.get("title") or "")
                summary = str(content.get("summary") or content.get("description") or "")
                if not title:
                    continue
                if assess:
                    _, judgement, mood = assess(title, summary)
                    value = 1 if mood == "positive" else -1 if mood == "negative" else 0
                    directional.append(value)
                    if value and len(news_notes) < 2:
                        news_notes.append(title[:110])
            if directional:
                raw = sum(directional) / len(directional)
                news_score = _clip(50 + sign * raw * 50)
                sentiment_score = _clip(50 + sign * raw * 35)
        except Exception as exc:
            logging.info("News unavailable for %s: %s", symbol, type(exc).__name__)

        components = {
            "technical": _clip(trend_points * 0.7 + _clip(rsi_quality) * 0.3),
            "momentum": momentum,
            "volume": volume_score,
            "volatility": volatility_score,
            "news": news_score,
            "sentiment": sentiment_score,
        }
        score = sum(components[key] * WEIGHTS[key] for key in WEIGHTS) / 100
        # Recent persistence is prioritized for leveraged intraday decisions.
        score = _clip(score * 0.68 + intraday["intraday_score"] * 0.32)
        day_move = intraday["daily_change_pct"]
        if direction == "SHORT" and day_move >= 6 and intraday["intraday_alignment"] >= 0:
            _HIGH_MOVE_EXCLUSIONS.append((symbol, round(day_move,2), "rialzo giornaliero >=6% senza inversione intraday persistente"))
            return None  # avoid fading a >=6% daily rally without confirmed intraday reversal
        if direction == "LONG" and day_move >= 6 and intraday["intraday_alignment"] == 1:
            score = _clip(score + 8)
        aligned = ((sign * (price-float(ema50.iloc[-1])) > 0 and sign * hist > 0)
                   or intraday["intraday_alignment"] == sign)
        if score < 55 or not aligned:
            return None
        stop = price - sign * 1.5 * atr
        target1 = price + sign * 2.0 * atr
        target2 = price + sign * 3.0 * atr
        rr1 = abs(target1-price) / max(abs(price-stop), 1e-9)
        leverage = ("fino a 2x, solo con rischio per trade predefinito" if atr_pct <= 2.0
                    else "1x–2x, preferire 1x" if atr_pct <= 3.5
                    else "evitare leva: volatilità elevata")
        return {
            "symbol": symbol, "market": "Italia" if symbol.endswith(".MI") else "USA",
            "price": price, "score": round(score, 1), "components": components,
            "rsi": rsi, "roc5": roc5, "roc20": roc20, "atr_pct": atr_pct,
            "volume_ratio": vol_ratio, "entry": price, "stop": stop,
            "target1": target1, "target2": target2, "rr": rr1,
            "leverage": leverage,
            "news_notes": news_notes, "daily_change_pct": round(day_move,2), "intraday_score": round(intraday["intraday_score"],1), "intraday_alignment": intraday["intraday_alignment"], "intraday_detail": intraday["intraday_detail"], "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as exc:
        logging.info("Screener skipped %s: %s", symbol, type(exc).__name__)
        return None


def screen(direction: str, max_results: int = 5):
    direction = direction.upper()
    if direction not in ("LONG", "SHORT"):
        raise ValueError("direction must be LONG or SHORT")
    results = []
    _HIGH_MOVE_EXCLUSIONS.clear()
    for symbol in ITALY + USA:
        item = _analyze_symbol(symbol, direction)
        if item:
            results.append(item)
    results.sort(key=lambda item: item["score"], reverse=True)
    # Ensure both markets are represented when a valid candidate exists.
    selected = []
    for market, cap in (("Italia", 2), ("USA", 3)):
        selected.extend([x for x in results if x["market"] == market][:cap])
    selected.sort(key=lambda item: item["score"], reverse=True)
    return selected[:max_results]


def format_report(direction: str, candidates: list[dict]) -> str:
    title = "LONG — migliori setup rialzisti" if direction.upper() == "LONG" else "SHORT — migliori setup ribassisti"
    if not candidates:
        return (
            f"📊 {title}\n"
            "Nessun candidato con entry, stop e target verificabili: nessuna operazione forzata."
        )
    lines = [f"📊 {title}", "Score = qualità euristica del segnale (0–100), NON probabilità statistica di successo.",
             "Pesi: tecnica 30% · momentum 25% · volumi 15% · volatilità 10% · news 15% · sentiment 5%.", ""]
    if _HIGH_MOVE_EXCLUSIONS:
        lines.append("Esclusioni SHORT con rialzo giornaliero >=6% e senza inversione intraday confermata: " + "; ".join(f"{s} {p:+.2f}% ({why})" for s,p,why in _HIGH_MOVE_EXCLUSIONS))
    markets = {x["market"] for x in candidates}
    if not {"Italia", "USA"}.issubset(markets):
        missing = "Italia" if "Italia" not in markets else "USA"
        lines.append(f"⚠️ Nessun setup valido per il mercato {missing}: non viene inventato un candidato.")
    for i, item in enumerate(candidates, 1):
        lines += [
            f"{i}. {item['symbol']} ({item['market']}) — SCORE {item['score']}/100",
            f"Prezzo/entry indicativa: {item['price']:.2f} | Stop: {item['stop']:.2f}",
            f"Target 1: {item['target1']:.2f} | Target 2: {item['target2']:.2f} | R/R T1: {item['rr']:.2f}",
            f"Daily: {item.get('daily_change_pct',0):+.2f}% | ROC 5g/20g: {item['roc5']:+.2f}%/{item['roc20']:+.2f}%",
            f"Conferma intraday {item.get('intraday_score',50):.0f}/100: " + " · ".join(item.get('intraday_detail',[])),
            f"RSI: {item['rsi']:.1f} | ATR: {item['atr_pct']:.2f}% | Volume: {item['volume_ratio']:.2f}x",
            "Score breakdown: " + " · ".join(f"{k} {v:.0f}/100 × {WEIGHTS[k]}%" for k, v in item["components"].items()),
        ]
        if item["news_notes"]:
            lines.append("News rilevanti: " + " | ".join(item["news_notes"]))
        lines.append(f"Leva teorica prudenziale: {item['leverage']}. Orizzonte indicativo: 1–3 sedute.")
        lines.append("")
    lines.append("Dati Yahoo Finance non ufficiali e potenzialmente ritardati; verifica prezzi, spread, corporate action e notizie prima di operare. Non è consulenza finanziaria.")
    return "\n".join(lines)
