"""Similarity-based historical price analogs; educational scenarios, not forecasts."""
import market_data_hub
import os, yaml
import numpy as np
import pandas as pd
import yfinance as yf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from chart_branding import add_project_logo, add_project_legend

def _match_pattern(close, window=24, lookback=260, forward=20):
    s=pd.Series(close).dropna().astype(float).reset_index(drop=True)
    if len(s)<window+forward+40: return None
    returns=s.pct_change().dropna().to_numpy()
    current=returns[-window:]
    sd=float(np.std(current))
    if sd<1e-8:return None
    z=(current-current.mean())/sd
    best=None
    end=len(returns)-window-forward-1
    start=max(0,end-lookback)
    for i in range(start,end):
        segment=returns[i:i+window]
        scale=float(np.std(segment))
        if scale<1e-8:continue
        candidate=(segment-segment.mean())/scale
        corr=float(np.corrcoef(z,candidate)[0,1])
        if not np.isfinite(corr):continue
        if best is None or corr>best["similarity"]:
            base=float(s.iloc[i+window])
            future=float(s.iloc[i+window+forward])
            best={"similarity":corr,"source_start":i,"source_end":i+window,
                  "target_return":future/base-1,"source_base":base,"forward":forward}
    return best

def _context(symbol):
    result={}
    for interval,period,bars in [("60m","60d",1),("1h","5d",4)]:
        try:
            f=market_data_hub.history(symbol,period=period,interval=interval,auto_adjust=True)
            if f is not None and len(f)>bars+2:
                result[interval]=float((f.Close.iloc[-1]/f.Close.iloc[-1-bars]-1)*100)
        except Exception:pass
    return result

def _chart(symbol, frame, match, target, similarity, path):
    close=frame.Close.dropna().astype(float).reset_index(drop=True)
    w=24; src=match["source_start"]; src_end=match["source_end"]
    current=close.iloc[-w-1:].to_numpy()
    historical=close.iloc[src:src_end+1].to_numpy()
    historical_scaled=historical/historical[0]*current[0]
    x=np.arange(len(current))
    future_x=np.arange(len(current)-1,len(current)+match["forward"])
    # Project the historical analogue's return from the current close so
    # the terminal point and the reported target are the same price.
    analog_future=current[-1]*(1+match["target_return"])
    projection=np.linspace(current[-1],analog_future,len(future_x))
    fig,ax=plt.subplots(figsize=(10,5),facecolor="white")
    fig.subplots_adjust(bottom=.082,top=.77)
    ax.plot(x,current,label="Prezzo attuale")
    ax.plot(x,historical_scaled,label="Frattale storico normalizzato")
    ax.plot(future_x,projection,"--",label="Proiezione analogica")
    # The only numeric target label belongs to the final projected date/bar.
    ax.annotate(
        f"Target {target:.3f}",
        (future_x[-1],projection[-1]),xytext=(-8,10),textcoords="offset points",
        ha="right",fontsize=8,weight="bold",
    )
    ax.set_xlabel("Barre relative al pattern");ax.set_ylabel("Prezzo")
    ax.grid(alpha=.25)
    add_project_logo(fig,f"{symbol}  |  ANALOGIA STORICA · SIMILARITÀ {similarity:.0%}")
    add_project_legend(fig,ax,ncol=2,fontsize=6.8)
    fig.tight_layout(rect=[0,.02,1,.77]);fig.savefig(path,dpi=140,facecolor="white");plt.close(fig)

def analyze_fractal(symbol):
    symbol=symbol.upper()
    frame=market_data_hub.history(symbol,period="2y",interval="1d",auto_adjust=True)
    if frame is None or len(frame)<80:return None
    match=_match_pattern(frame.Close)
    if not match:return None
    similarity=match["similarity"]
    if similarity<0.72:return None
    price=float(frame.Close.iloc[-1]);target=price*(1+match["target_return"])
    context=_context(symbol)
    recent_60=context.get("60m");recent_15=context.get("1h")
    direction=("rialzista" if match["target_return"]>0 else "ribassista" if match["target_return"]<0 else "laterale")
    support=(recent_60 is not None and recent_15 is not None and (recent_60*recent_15>0))
    path=f"/tmp/fractal_{symbol.replace('.','_')}.png"
    _chart(symbol,frame,match,target,similarity,path)
    source_date=str(frame.index.iloc[match["source_end"]])[:10] if hasattr(frame.index,"iloc") else str(frame.index[match["source_end"]])[:10]
    return {"symbol":symbol,"price":price,"target":target,"target_pct":match["target_return"]*100,
      "similarity":similarity,"source_date":source_date,"direction":direction,"context":context,
      "context_aligned":support,"chart":path,"forward":match["forward"]}

def scan_fractals(limit=5, ticker=None):
    if ticker:
        candidate=[ticker.upper()]
    else:
        try:
            with open("config.yaml",encoding="utf-8") as f:cfg=yaml.safe_load(f) or {}
            candidate=list(dict.fromkeys(cfg.get("watchlist_it",[])+cfg.get("watchlist_us",[])))
        except Exception:candidate=[]
    results=[]
    for symbol in candidate[:45]:
        try:
            r=analyze_fractal(symbol)
            if r:results.append(r)
        except Exception:continue
    results.sort(key=lambda x:(x["context_aligned"],x["similarity"]),reverse=True)
    return results[:limit]
