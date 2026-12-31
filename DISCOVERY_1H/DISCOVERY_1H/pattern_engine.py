"""Shared Japanese candlestick taxonomy and evidence engine.

Patterns are descriptive observations on completed OHLCV bars. Context, volume and
multi-timeframe agreement decide whether a pattern is promoted.
"""
from __future__ import annotations
import numpy as np
import pandas as pd

PATTERN_VERSION = "3.0"
PATTERN_PRIORITY = {
    "Bullish Engulfing": 100, "Bearish Engulfing": 100,
    "Morning Star": 98, "Evening Star": 98,
    "Three White Soldiers": 96, "Three Black Crows": 96,
    "Piercing Line": 92, "Dark Cloud Cover": 92,
    "Hammer": 88, "Shooting Star": 88, "Hanging Man": 86,
    "Inverted Hammer": 84, "Rising Three Methods": 94,
    "Falling Three Methods": 94, "Tweezer Bottom": 82,
    "Tweezer Top": 82, "Bullish Harami": 75, "Bearish Harami": 75,
    "Marubozu rialzista": 78, "Marubozu ribassista": 78,
    "Doji": 45, "Spinning Top": 40,
}

def _candle(o, h, l, c):
    r = max(h-l, 1e-12)
    b = abs(c-o)
    return {"range":r, "body":b, "upper":h-max(o,c), "lower":min(o,c)-l,
            "body_pct":100*b/r}

def detect_pattern(frame: pd.DataFrame) -> dict | None:
    """Recognize common one-, two- and three-candle Japanese patterns."""
    if frame is None or len(frame) < 22: return None
    d=frame.dropna(subset=["Open","High","Low","Close"]).copy()
    if len(d)<22: return None
    o,h,l,c=[d[k].astype(float).to_numpy() for k in ("Open","High","Low","Close")]
    n=len(d); i=n-1
    x=[_candle(o[j],h[j],l[j],c[j]) for j in range(n)]
    trend_up = c[i-4] > c[i-9] and c[i-1] > c[i-4]
    trend_down = c[i-4] < c[i-9] and c[i-1] < c[i-4]
    side=name=None; meaning=""; count=1
    a=x[i]; prev=x[i-1]; p2=x[i-2]
    # Three-candle formations take precedence over overlapping two/one-candle shapes.
    if trend_down and c[i-2]<o[i-2] and p2["body_pct"]>45 and x[i-1]["body_pct"]<35 and c[i]>o[i] and c[i] >= (o[i-2]+c[i-2])/2:
        side,name,count="LONG","Morning Star",3
        meaning="dopo la discesa, una candela di indecisione è seguita da recupero oltre metà del primo corpo"
    elif trend_up and c[i-2]>o[i-2] and p2["body_pct"]>45 and x[i-1]["body_pct"]<35 and c[i]<o[i] and c[i] <= (o[i-2]+c[i-2])/2:
        side,name,count="SHORT","Evening Star",3
        meaning="dopo la salita, l'indecisione è seguita da una chiusura che rientra oltre metà del primo corpo"
    elif trend_down and all(c[j]>o[j] for j in (i-2,i-1,i)) and all(c[j]>c[j-1] for j in (i-1,i)) and all(x[j]["upper"] < x[j]["body"]*.6 for j in (i-2,i-1,i)):
        side,name,count="LONG","Three White Soldiers",3; meaning="tre candele rialziste consecutive con chiusure crescenti e stoppini superiori contenuti"
    elif trend_up and all(c[j]<o[j] for j in (i-2,i-1,i)) and all(c[j]<c[j-1] for j in (i-1,i)) and all(x[j]["lower"] < x[j]["body"]*.6 for j in (i-2,i-1,i)):
        side,name,count="SHORT","Three Black Crows",3; meaning="tre candele ribassiste consecutive con chiusure decrescenti e stoppini inferiori contenuti"
    elif trend_up and c[i-2]>o[i-2] and c[i-1]<o[i-1] and max(o[i-1],c[i-1])<c[i-2] and min(o[i-1],c[i-1])>o[i-2] and c[i]>o[i] and c[i]>c[i-2]:
        side,name,count="LONG","Rising Three Methods",5; meaning="pausa di piccole candele dentro il corpo rialzista e ripresa del trend"
    elif trend_down and c[i-2]<o[i-2] and c[i-1]>o[i-1] and max(o[i-1],c[i-1])<o[i-2] and min(o[i-1],c[i-1])>c[i-2] and c[i]<o[i] and c[i]<c[i-2]:
        side,name,count="SHORT","Falling Three Methods",5; meaning="pausa di piccole candele dentro il corpo ribassista e ripresa della discesa"
    # Two-candle formations
    if side is None and c[i-1]<o[i-1] and c[i]>o[i] and o[i]<=c[i-1] and c[i]>=o[i-1]:
        side,name,count="LONG","Bullish Engulfing",2; meaning="il corpo rialzista ingloba completamente il corpo ribassista precedente"
    elif side is None and c[i-1]>o[i-1] and c[i]<o[i] and o[i]>=c[i-1] and c[i]<=o[i-1]:
        side,name,count="SHORT","Bearish Engulfing",2; meaning="il corpo ribassista ingloba completamente il corpo rialzista precedente"
    elif side is None and trend_down and c[i-1]<o[i-1] and c[i]>o[i] and c[i]>=(o[i-1]+c[i-1])/2 and o[i]<c[i-1]:
        side,name,count="LONG","Piercing Line",2; meaning="la candela rialzista recupera oltre metà del corpo ribassista precedente"
    elif side is None and trend_up and c[i-1]>o[i-1] and c[i]<o[i] and c[i]<=(o[i-1]+c[i-1])/2 and o[i]>c[i-1]:
        side,name,count="SHORT","Dark Cloud Cover",2; meaning="la candela ribassista chiude sotto metà del corpo rialzista precedente"
    elif side is None and trend_down and abs(l[i]-l[i-1]) <= a["range"]*.12 and c[i]>o[i]:
        side,name,count="LONG","Tweezer Bottom",2; meaning="due minimi ravvicinati mostrano rifiuto della stessa area di prezzo"
    elif side is None and trend_up and abs(h[i]-h[i-1]) <= a["range"]*.12 and c[i]<o[i]:
        side,name,count="SHORT","Tweezer Top",2; meaning="due massimi ravvicinati mostrano rifiuto della stessa area di prezzo"
    elif side is None and trend_down and c[i-1]<o[i-1] and a["body"]<prev["body"]*.55 and max(o[i],c[i])<max(o[i-1],c[i-1]) and min(o[i],c[i])>min(o[i-1],c[i-1]):
        side,name,count="LONG","Bullish Harami",2; meaning="il piccolo corpo resta contenuto nel grande corpo ribassista precedente"
    elif side is None and trend_up and c[i-1]>o[i-1] and a["body"]<prev["body"]*.55 and max(o[i],c[i])<max(o[i-1],c[i-1]) and min(o[i],c[i])>min(o[i-1],c[i-1]):
        side,name,count="SHORT","Bearish Harami",2; meaning="il piccolo corpo resta contenuto nel grande corpo rialzista precedente"
    # One-candle formations, interpreted only in the correct preceding trend.
    if side is None and trend_down and a["lower"]>=2.2*max(a["body"],a["range"]*.04) and a["upper"]<=.35*a["range"] and c[i]>=l[i]+.65*a["range"]:
        side,name="LONG","Hammer"; meaning="i venditori spingono in basso ma gli acquirenti recuperano quasi tutta la discesa"
    elif side is None and trend_up and a["lower"]>=2.2*max(a["body"],a["range"]*.04) and a["upper"]<=.35*a["range"] and c[i]>=l[i]+.65*a["range"]:
        side,name="SHORT","Hanging Man"; meaning="dopo una salita compare una forte escursione ribassista, recuperata solo in parte"
    elif side is None and trend_up and a["upper"]>=2.2*max(a["body"],a["range"]*.04) and a["lower"]<=.35*a["range"] and c[i]<=l[i]+.35*a["range"]:
        side,name="SHORT","Shooting Star"; meaning="i compratori spingono in alto ma i venditori respingono il prezzo verso il minimo"
    elif side is None and trend_down and a["upper"]>=2.2*max(a["body"],a["range"]*.04) and a["lower"]<=.35*a["range"] and c[i]<=l[i]+.35*a["range"]:
        side,name="LONG","Inverted Hammer"; meaning="dopo la discesa i compratori testano prezzi più alti, ma serve conferma"
    elif side is None and a["body"]>=.78*a["range"] and a["upper"]+a["lower"]<=.22*a["range"]:
        side,name=("LONG","Marubozu rialzista") if c[i]>o[i] else ("SHORT","Marubozu ribassista")
        meaning="corpo ampio e stoppini ridotti: forte controllo direzionale nella sessione"
    elif side is None and a["body"]<=.08*a["range"]:
        name="Doji"; side="NEUTRAL"; meaning="apertura e chiusura quasi uguali: equilibrio/indecisione, non è un ingresso direzionale"
    elif side is None and a["body"]<=.28*a["range"] and a["upper"]>.2*a["range"] and a["lower"]>.2*a["range"]:
        name="Spinning Top"; side="NEUTRAL"; meaning="corpo piccolo e stoppini su entrambi i lati: esitazione del mercato"
    if side is None: return None
    close=pd.Series(c,dtype=float); ema=close.ewm(span=20,adjust=False).mean()
    trend_side="LONG" if c[-1]>ema.iloc[-1] and ema.iloc[-1]>ema.iloc[-4] else ("SHORT" if c[-1]<ema.iloc[-1] and ema.iloc[-1]<ema.iloc[-4] else "NEUTRAL")
    volume_ratio=None
    if "Volume" in d.columns:
        v=pd.to_numeric(d["Volume"],errors="coerce").fillna(0); base=float(v.iloc[-21:-1].median())
        if base>0: volume_ratio=float(v.iloc[-1]/base)
    # Next completed candle confirmation is required for reversal labels.
    confirmed=False
    if side=="LONG": confirmed=bool(c[-1]>h[-2])
    elif side=="SHORT": confirmed=bool(c[-1]<l[-2])
    # Keep a secondary, genuinely matching shape instead of forcing an exclusive label.
    # The alternative is descriptive only; it does not create an additional trade signal.
    alternatives = []
    if name in ("Bullish Engulfing", "Bearish Engulfing") and a["body"] >= .78*a["range"] and a["upper"]+a["lower"] <= .22*a["range"]:
        alt_side = "LONG" if c[i] > o[i] else "SHORT"
        alt_name = "Marubozu rialzista" if alt_side == "LONG" else "Marubozu ribassista"
        alternatives.append({
            "side": alt_side, "name": alt_name,
            "meaning": "corpo ampio e stoppini ridotti: forte controllo direzionale nella sessione",
            "candle_count": 1, "priority": PATTERN_PRIORITY.get(alt_name, 50),
            "reason": "la candela finale soddisfa anche i criteri geometrici del Marubozu"
        })
    return {"side":side,"name":name,"meaning":meaning,"high":float(np.max(h[-count:])),"low":float(np.min(l[-count:])),
            "close":float(c[-1]),"body_pct":a["body_pct"],"trend_side":trend_side,"volume_ratio":volume_ratio,
            "pattern_version":PATTERN_VERSION,"candle_count":count,"priority":PATTERN_PRIORITY.get(name,50),
            "context_trend":"RIALZISTA" if trend_up else "RIBASSISTA" if trend_down else "LATERALE",
            "next_bar_confirmation":confirmed,"alternatives":alternatives}

def evaluate_evidence(pattern: dict, higher_frames: dict, lower_frames: dict) -> dict:
    side=pattern["side"]
    directional=side in ("LONG","SHORT")
    checks={"pattern_geometry":directional,"trend_alignment":directional and pattern.get("trend_side")==side,
            "relative_volume":pattern.get("volume_ratio") is not None and pattern["volume_ratio"]>=1.15,
            "higher_timeframes":directional and bool(higher_frames) and all(v==side for v in higher_frames.values()),
            "lower_timeframes":directional and bool(lower_frames) and sum(v==side for v in lower_frames.values())>=2,
            "candle_confirmation":bool(pattern.get("next_bar_confirmation"))}
    weights={"pattern_geometry":15,"trend_alignment":15,"relative_volume":15,"higher_timeframes":25,"lower_timeframes":15,"candle_confirmation":15}
    score=sum(weights[k] for k,ok in checks.items() if ok)
    missing=[k for k,ok in checks.items() if not ok]
    promoted=directional and checks["higher_timeframes"] and checks["trend_alignment"] and score>=65
    return {"evidence_score":score,"checks":checks,"missing":missing,"promoted":promoted,
            "label":"CONFERME FORTI" if promoted else "IN OSSERVAZIONE","method":"evidence-score-not-win-probability"}
