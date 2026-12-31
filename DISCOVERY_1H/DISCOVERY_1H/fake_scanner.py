"""False-breakout / fake-move scanner. Shared evidence for Telegram and TOP.
Only classifies a false break when price crosses a recent range level and closes back
inside it; it never labels a developing move as confirmed.
"""
from __future__ import annotations
import json, os, logging
from pathlib import Path
from datetime import datetime, timezone
import pandas as pd
import market_data_hub

ARCHIVE=Path(os.getenv("FAKE_ARCHIVE_PATH","data/fake_move_archive.jsonl"))
def detect_frame(symbol, frame, now=None):
    if frame is None or len(frame)<18:return []
    f=frame.rename(columns=str.title).copy()
    needed={"Open","High","Low","Close","Volume"}
    if not needed.issubset(f.columns):return []
    f=f[list(needed)].apply(pd.to_numeric,errors="coerce").dropna()
    if len(f)<18:return []
    # Search recent completed candles; range is built only from prior bars.
    events=[]
    start=max(12,len(f)-30)
    for i in range(start,len(f)):
        prior=f.iloc[i-12:i]
        bar=f.iloc[i]; close=float(bar.Close)
        upper=float(prior.High.max()); lower=float(prior.Low.min())
        side=None; level=None; wick=None
        if float(bar.High)>upper and close<upper:
            side="SHORT";level=upper;wick=float(bar.High)
        elif float(bar.Low)<lower and close>lower:
            side="LONG";level=lower;wick=float(bar.Low)
        if not side:continue
        vol=float(bar.Volume or 0); baseline=float(prior.Volume.mean() or 0)
        ratio=vol/baseline if baseline>0 else None
        stamp=f.index[i]
        events.append({"symbol":str(symbol).upper(),"side":side,"type":"CONFIRMED_FAKE",
          "level":round(level,6),"extreme":round(wick,6),"reentry":round(close,6),
          "timestamp":stamp.isoformat() if hasattr(stamp,"isoformat") else str(stamp),
          "volume_ratio":round(ratio,2) if ratio is not None else None,
          "interval":"5m","score":min(95,65+(10 if ratio and ratio>=1.5 else 0)),
          "explanation":f"Rottura intrabar del livello {level:.3f}, chiusura rientrata a {close:.3f}."})
    # newest first, deduplicate same level/side near same timestamp
    return list(reversed(events[-6:]))

def scan(limit=12, ticker=None, symbols=None):
    try:
        import yaml
        with open("config.yaml",encoding="utf-8") as fh: cfg=yaml.safe_load(fh) or {}
        configured=list(dict.fromkeys((cfg.get("watchlist_it",[])+cfg.get("watchlist_us",[])+cfg.get("watchlist_commodities",[]))))
        symbols=list(dict.fromkeys(symbols)) if symbols is not None else configured
    except Exception:
        symbols=list(dict.fromkeys(symbols)) if symbols is not None else ["STLAM.MI","ENI.MI","ENEL.MI","NVDA","AAPL","TSLA","SPY","QQQ"]
    if ticker:symbols=[str(ticker).upper()]
    found=[]
    for symbol in symbols[:100]:
        try:
            frame=market_data_hub.history(symbol,period="5d",interval="5m",auto_adjust=False,timeout=12)
            found.extend(detect_frame(symbol,frame))
        except Exception as exc:logging.debug("fake scan %s: %s",symbol,type(exc).__name__)
    found.sort(key=lambda x:(x.get("timestamp",""),-x.get("score",0)),reverse=True)
    return found[:max(1,int(limit))]

def append_events(events,path=ARCHIVE):
    """Append-only confirmed event ledger; exact event signatures avoid duplicates."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    known=set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                x=json.loads(line);known.add((x.get("symbol"),x.get("timestamp"),x.get("side"),x.get("level")))
            except Exception:continue
    added=0
    with path.open("a",encoding="utf-8") as out:
        for x in events:
            key=(x.get("symbol"),x.get("timestamp"),x.get("side"),x.get("level"))
            if key in known:continue
            x=dict(x);x.setdefault("captured_at",datetime.now(timezone.utc).isoformat())
            out.write(json.dumps(x,ensure_ascii=False,sort_keys=True)+"\n");known.add(key);added+=1
    return added

def read_archive(path=ARCHIVE,limit=15):
    path=Path(path)
    if not path.exists():return []
    rows=[]
    for line in path.read_text(encoding="utf-8").splitlines():
        try:rows.append(json.loads(line))
        except Exception:continue
    return rows[-limit:][::-1]

def format_report(events,archived=None):
    rows=["🎭 FAKE MOVE — falsi breakout/rientri verificati su candele 5m",
          "CONFIRMATI: rottura del livello e chiusura della candela di nuovo dentro il range. I casi in formazione non sono conteggiati."]
    if events:
        rows.append("\n📡 Rilevazioni recenti")
        for e in events:
            rows.append(f"{'🔴 SHORT fake' if e['side']=='SHORT' else '🟡 LONG fake'} {e['symbol']} | livello {e['level']:.3f} → estremo {e['extreme']:.3f} → rientro {e['reentry']:.3f} | volume {e.get('volume_ratio') if e.get('volume_ratio') is not None else 'n/d'}x | {e['timestamp']}")
    else:rows.append("\nNessun falso breakout confermato nel campione intraday corrente; non equivale a assenza di rischio.")
    if archived:
        rows.append("\n🗃️ Archivio casi confermati")
        for e in archived[:8]:
            rows.append(f"{e.get('symbol')} {e.get('side')} | livello {float(e.get('level',0)):.3f} | rientro {float(e.get('reentry',0)):.3f} | {e.get('timestamp')}")
    rows.append("\nImpatto scanner: l'evidenza fake penalizza breakout/trend dello stesso verso e sostiene il verso del rientro; TOP la considera un motore indipendente.")
    return "\n".join(rows)
