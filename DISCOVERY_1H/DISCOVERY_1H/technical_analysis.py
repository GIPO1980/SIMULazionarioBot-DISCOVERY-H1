"""Indicative multi-timeframe technical analysis; no trading execution."""
import market_data_hub
from datetime import datetime, timezone
from pathlib import Path
import logging
import numpy as np
import pandas as pd
from chart_branding import add_project_logo, add_project_legend
try:
    import yfinance as yf
except ImportError:
    yf=None
try:
    from short_interest import get_short_interest
except ImportError:
    get_short_interest=None
try:
    from consob_short_positions import get_consob_short_positions
except ImportError:
    get_consob_short_positions=None

TF={"Weekly":("5y","1wk"),"Daily":("2y","1d"),"1H":("730d","1h"),"1h":("60d","1h"),"5m":("60d","5m"),"1m":("7d","1m")}

def _stooq_daily(symbol):
    """Compatibility wrapper around the shared Stooq EOD fallback."""
    from market_data_fallback import daily_fallback
    return daily_fallback(symbol, min_rows=35)
def fetch(symbol,period,interval):
    d=None
    if yf is not None:
        try:
            d=market_data_hub.history(symbol,period=period,interval=interval,auto_adjust=True,actions=False,timeout=15)
            if d is not None and not d.empty:
                d=d.rename(columns=str.title); d=d[["Open","High","Low","Close","Volume"]].apply(pd.to_numeric,errors="coerce").dropna()
                if len(d)<35:d=None
        except Exception:d=None
    # yfinance may return an empty DataFrame (e.g. HTTP 429) instead of None.
    if d is not None and d.empty:
        d=None
    # Strict fallback: only request daily Stooq candles; never relabel EOD as intraday.
    if d is None and interval=="1d":
        d=_stooq_daily(symbol)
    if d is None:return None
    return d

def resample_4h(d):
    if d is None:return None
    try:
        x=d.resample("4h").agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}).dropna()
        return x if len(x)>=35 else None
    except Exception:return None

def _piv(s,high=True):
    a=s.to_numpy(float); out=[]
    for i in range(3,len(a)-3):
        if a[i]==(max(a[i-3:i+4]) if high else min(a[i-3:i+4])):out.append((i,a[i]))
    return out

def trendline(d):
    if d is None or len(d)<30:return "n/d"
    q=d.tail(100); hi=_piv(q.High); lo=_piv(q.Low)
    def slope(p):return (p[-1][1]-p[-2][1])/max(1,p[-1][0]-p[-2][0]) if len(p)>1 else 0
    sh,sl=slope(hi),slope(lo); p=float(q.Close.iloc[-1])
    if sh>0 and sl>p*.00008:return "ascendente (swing crescenti)"
    if sh<0 and sl<-p*.00008:return "discendente (swing decrescenti)"
    return "laterale/mista"

def stats(d):
    if d is None or len(d)<35:return {"ok":False,"why":"dati insufficienti"}
    c,h,l,v=d.Close,d.High,d.Low,d.Volume; p=float(c.iloc[-1])
    ema20=float(c.ewm(span=20,adjust=False).mean().iloc[-1]); ema50=float(c.ewm(span=50,adjust=False).mean().iloc[-1])
    sma20=float(c.rolling(20).mean().iloc[-1]); direction="BULL" if p>ema20>ema50 else "BEAR" if p<ema20<ema50 else "NEUTRAL"
    delta=c.diff(); gain=delta.clip(lower=0).ewm(alpha=1/14,adjust=False).mean(); loss=(-delta.clip(upper=0)).ewm(alpha=1/14,adjust=False).mean()
    rsi=float((100-100/(1+gain/loss.replace(0,np.nan))).iloc[-1])
    ema12=c.ewm(span=12,adjust=False).mean(); ema26=c.ewm(span=26,adjust=False).mean()
    macd=ema12-ema26; signal=macd.ewm(span=9,adjust=False).mean()
    macdval=float(macd.iloc[-1]); sigval=float(signal.iloc[-1]); hist=float((macd-signal).iloc[-1])
    stoch=float(100*(c.iloc[-1]-l.rolling(14).min().iloc[-1])/(h.rolling(14).max().iloc[-1]-l.rolling(14).min().iloc[-1])) if (h.rolling(14).max().iloc[-1]-l.rolling(14).min().iloc[-1]) else 50
    atr=float((h-l).rolling(14).mean().iloc[-1]); avg=float(v.tail(20).mean()); vr=float(v.iloc[-1]/avg) if avg>0 else 0
    q=d.tail(80); high=float(q.High.max()); low=float(q.Low.min()); span=high-low
    fib={k:high-f*span for k,f in [("23.6%",.236),("38.2%",.382),("50%",.5),("61.8%",.618),("78.6%",.786)]} if span>0 else {}
    obv=(np.sign(c.diff()).fillna(0)*v).cumsum(); div="nessuna divergenza OBV evidente"
    if c.tail(20).min()<c.iloc[-40:-20].min() and obv.tail(20).min()>obv.iloc[-40:-20].min():div="possibile divergenza OBV rialzista"
    elif c.tail(20).max()>c.iloc[-40:-20].max() and obv.tail(20).max()<obv.iloc[-40:-20].max():div="possibile divergenza OBV ribassista"
    return {"ok":True,"direction":direction,"price":p,"ema20":ema20,"ema50":ema50,"sma20":sma20,"rsi":rsi,"macd":macdval,"macd_signal":sigval,"macd_hist":hist,"stoch":stoch,"atr":atr,"support":float(q.Low.min()),"resistance":float(q.High.max()),"volume_ratio":vr,"volume_avg":avg,"trendline":trendline(d),"fib":fib,"divergence":div,"timestamp":pd.Timestamp(d.index[-1]).isoformat()}

def wyckoff(d,s):
    """Eight measurable Wyckoff-inspired checks; display only the confirmed count."""
    if d is None or not s.get("ok"):
        return ["📊 *Wyckoff: n/d* — dati Daily insufficienti."]
    q=d.tail(60); p=float(s["price"]); lo=float(s["support"]); hi=float(s["resistance"])
    pos=(p-lo)/(hi-lo) if hi>lo else .5
    vr=float(s["volume_ratio"]); rsi=float(s["rsi"])
    direction=s.get("direction","NEUTRAL")
    ema20=float(s.get("ema20",p)); ema50=float(s.get("ema50",p))
    prior=float(d.Close.iloc[-6]) if len(d)>=6 else p
    recent_high=float(d.High.tail(20).max()); recent_low=float(d.Low.tail(20).min())
    checks=[
        (direction in ("BULL","BEAR") and ((direction=="BULL" and p>ema20>ema50) or (direction=="BEAR" and p<ema20<ema50)),
         "Trend e domanda/offerta",f"trend {direction}; EMA20 {ema20:.3f}, EMA50 {ema50:.3f}"),
        (vr>=1.5,"Climax / volume anomalo",f"volume attuale {vr:.2f}x media 20"),
        (0.10<=pos<=0.90,"Range e reazione",f"posizione nel range {pos:.0%}"),
        ((direction=="BULL" and pos>=0.55) or (direction=="BEAR" and pos<=0.45),
         "Struttura coerente col trend",f"prezzo nel {pos:.0%} del range"),
        ((pos<=0.20 or pos>=0.80) and vr<=1.20,"Test del bordo / possibile spring-upthrust",
         "vicino al bordo con volume non espansivo" if (pos<=0.20 or pos>=0.80) else "nessun test del bordo"),
        (vr>=1.20 and ((direction=="BULL" and p>prior) or (direction=="BEAR" and p<prior)),
         "Effort vs result",f"volume {vr:.2f}x e prezzo "+("in rialzo" if p>prior else "in ribasso")),
        ((direction=="BULL" and rsi>=50) or (direction=="BEAR" and rsi<=50),
         "Forza / debolezza",f"RSI {rsi:.1f}"),
        ((direction=="BULL" and p>recent_high) or (direction=="BEAR" and p<recent_low),
         "Conferma fuori dal range 20 periodi",
         f"massimo {recent_high:.3f} / minimo {recent_low:.3f}"),
    ]
    confirmed=sum(bool(ok) for ok,_,_ in checks)
    lines=[f"📊 *Wyckoff: {confirmed}/8 conferme*"]
    lines += [f"{'✓' if ok else '·'} {name}: {detail}" for ok,name,detail in checks]
    return lines

def _chart(symbol,d,s,entry,stop,target,side,eta):
    """Daily chart with price-valued legend, trendline, Fibonacci and approximate Volume Profile."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import matplotlib.dates as mdates
        from matplotlib.patches import Rectangle
        from matplotlib.ticker import FormatStrFormatter, MaxNLocator, FixedLocator

        q=d.tail(100).copy()
        q.index=pd.DatetimeIndex(q.index)
        if q.index.tz is not None:q.index=q.index.tz_localize(None)
        x=mdates.date2num(q.index.to_pydatetime())
        close=q.Close.astype(float); high=q.High.astype(float); low=q.Low.astype(float); volume=q.Volume.astype(float)
        last=float(close.iloc[-1])
        e20=close.ewm(span=20,adjust=False).mean()
        e50=close.ewm(span=50,adjust=False).mean()
        sma20=close.rolling(20).mean()
        mas=[("EMA20",float(e20.iloc[-1])),("EMA50",float(e50.iloc[-1])),("SMA20",float(sma20.iloc[-1]))]
        nearest=min(mas,key=lambda item:abs(item[1]-last))
        fib=s.get("fib",{})
        fib_colors=["#b8b8b8","#999999","#7c7c7c","#626262","#454545"]

        fig=plt.figure(figsize=(15,9),facecolor="white")
        gs=fig.add_gridspec(2,2,height_ratios=[4.2,1.15],width_ratios=[5.4,1.55],left=.07,right=.97,bottom=.07,top=.77,wspace=.12,hspace=.12)
        ax=fig.add_subplot(gs[0,0]); profile=fig.add_subplot(gs[0,1],sharey=ax); volax=fig.add_subplot(gs[1,:],sharex=ax)
        candle_width=.62
        for xi,row in zip(x,q.itertuples()):
            up=row.Close>=row.Open; color="#168653" if up else "#c94b4b"
            ax.vlines(xi,row.Low,row.High,color=color,linewidth=.9,zorder=2)
            body=max(abs(row.Close-row.Open),last*.00015)
            ax.add_patch(Rectangle((xi-candle_width/2,min(row.Open,row.Close)),candle_width,body,
                                   facecolor=color,edgecolor=color,linewidth=.6,zorder=3))

        ax.plot(q.index,close,color="#242424",lw=1.25,label=f"Prezzo close €{last:.3f}",zorder=4)
        # Plot the closest MA in blue; other MAs are visible but subdued.
        ax.plot(q.index,e20,color="#b6c8dc",lw=1.0,alpha=.8,label=f"EMA20 €{float(e20.iloc[-1]):.3f}")
        ax.plot(q.index,e50,color="#9aa9ba",lw=1.0,alpha=.8,label=f"EMA50 €{float(e50.iloc[-1]):.3f}")
        ax.plot(q.index,sma20,color="#c7c7c7",lw=1.0,alpha=.75,label=f"SMA20 €{float(sma20.iloc[-1]):.3f}")
        ax.axhline(nearest[1],color="#2878d0",lw=2.8,label=f"MA più vicina ({nearest[0]}) €{nearest[1]:.3f}",zorder=5)

        # Green descriptive trendline fitted to recent daily lows; not a trading trigger.
        trend_n=min(45,len(q)); trend_y=low.tail(trend_n).to_numpy(dtype=float)
        trend_x=np.arange(trend_n,dtype=float)
        slope,intercept=np.polyfit(trend_x,trend_y,1)
        line_start=float(intercept); line_end=float(intercept+slope*(trend_n-1))
        ax.plot([q.index[-trend_n],q.index[-1]],[line_start,line_end],color="#269b58",lw=2.4,
                label=f"Trendline {('↑' if slope>0 else '↓' if slope<0 else '→')} €{line_end:.3f}",zorder=4)

        # Fibonacci values and labels are rounded to three decimals; all levels use dashed grey tones.
        for (name,value),shade in zip(fib.items(),fib_colors):
            value=float(value)
            ax.axhline(value,color=shade,linestyle=(0,(5,3)),lw=1.15,alpha=.95,label=f"Fib {name} €{value:.3f}")
        ax.axhline(float(s["support"]),color="#4f83b5",lw=1.7,linestyle="-",label=f"Supporto €{float(s['support']):.3f}")
        ax.axhline(float(s["resistance"]),color="#b44b4b",lw=1.7,linestyle="-",label=f"Resistenza €{float(s['resistance']):.3f}")

        if side=="NO TRADE" or entry is None:
            ax.axhline(last,color="#d49b27",lw=1.35,linestyle="-",label=f"Prezzo riferimento €{last:.3f}")
        else:
            for value,name,color,style,width in [(entry,"Entry","#d49b27","-",2.0),(stop,"Stop-loss","#d74444","--",1.8),(target,"Target","#278346","-.",2.0)]:
                if value is not None:
                    ax.axhline(float(value),color=color,linestyle=style,lw=width,label=f"{name} €{float(value):.3f}")

        # Candle-range volume distribution: an explicitly approximate price-bin profile.
        lo=float(low.min()); hi=float(high.max())
        bins=np.linspace(lo,hi,51)
        hist=np.zeros(len(bins)-1,dtype=float)
        for candle_low,candle_high,candle_volume in zip(low,high,volume):
            indices=np.where((bins[:-1]<=candle_high)&(bins[1:]>=candle_low))[0]
            if len(indices):hist[indices]+=candle_volume/len(indices)
        centers=(bins[:-1]+bins[1:])/2
        poc_index=int(np.argmax(hist)); poc=float(centers[poc_index])
        profile.barh(centers,hist/1e6,height=np.diff(bins)*.82,color="#b8a58b",edgecolor="white",linewidth=.35)
        profile.axhline(poc,color="#b46a22",lw=2.5,label=f"POC ≈ €{poc:.3f}")
        ax.axhline(poc,color="#b46a22",lw=1.6,linestyle="-.",label=f"POC profilo ≈ €{poc:.3f}")
        profile.set_title("Volume Profile\n(approssimato OHLCV)",fontsize=9)
        profile.set_xlabel("Volume\n(M)")
        profile.grid(axis="x",alpha=.18)
        profile.tick_params(axis="y",labelleft=False,length=0)
        profile.set_ylim(min(lo,float(s["support"])),max(hi,float(s["resistance"])))
        profile.xaxis.set_major_formatter(FormatStrFormatter("%.1f"))

        add_project_logo(fig,f"{symbol}  |  {side}  |  riferimento €{last:.3f}")
        ax.set_ylabel("Prezzo (€)");ax.yaxis.set_major_formatter(FormatStrFormatter("%.3f"))
        # Ten minor price graduations strictly between every pair of major ticks.
        ax.yaxis.set_major_locator(MaxNLocator(nbins=7, steps=[1, 2, 2.5, 5, 10]))
        fig.canvas.draw()
        major_ticks=ax.get_yticks()
        minor_ticks=[]
        for lower,upper in zip(major_ticks[:-1],major_ticks[1:]):
            minor_ticks.extend(np.linspace(lower,upper,12)[1:-1])
        ax.yaxis.set_minor_locator(FixedLocator(minor_ticks))
        ax.tick_params(axis="y",which="major",length=7,width=1.0)
        ax.tick_params(axis="y",which="minor",length=3,width=.65)
        ax.grid(axis="y",which="major",alpha=.24)
        ax.grid(axis="y",which="minor",linestyle=":",alpha=.12)
        vol_colors=["#65a982" if row.Close>=row.Open else "#d78a8a" for row in q.itertuples()]
        volax.bar(q.index,volume/1e6,width=.7,color=vol_colors,alpha=.8,label="Volume (M)")
        vol_ma=volume.rolling(20).mean()/1e6
        volax.plot(q.index,vol_ma,color="#e6550d",lw=1.6,label=f"Media volumi 20: {float(volume.tail(20).mean()):,.0f}".replace(",", "."))
        volax.set_ylabel("Vol. (M)");volax.grid(axis="y",alpha=.18)
        volax.xaxis.set_major_locator(mdates.MonthLocator());volax.xaxis.set_major_formatter(mdates.DateFormatter("%b %Y"))
        add_project_legend(fig,[ax,profile,volax],ncol=4,fontsize=6.2)
        fig.text(.01,.005,"Fibonacci su range Daily recente. Volume Profile stimato distribuendo il volume OHLCV nelle fasce: POC indicativo, non tick-level.",fontsize=8,color="#555555")
        path=Path("/tmp")/("mtf_"+symbol.replace(".","_")+".png")
        fig.savefig(path,dpi=155,bbox_inches="tight");plt.close(fig)
        return str(path)
    except Exception as exc:
        logging.warning("Chart generation failed for %s: %s",symbol,type(exc).__name__)
        return None

def analyze(symbol):
    symbol=symbol.strip().upper().replace("$","")
    if not symbol or len(symbol)>20 or any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-=^_" for c in symbol):raise ValueError("Ticker non valido")
    raw={k:fetch(symbol,*v) for k,v in TF.items()}
    # Stooq daily history can also supply a genuine weekly aggregation, but no intraday.
    if raw.get("Weekly") is None and raw.get("Daily") is not None and raw["Daily"].attrs.get("source"):
        raw["Weekly"]=raw["Daily"].resample("W-FRI").agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}).dropna()
        raw["Weekly"].attrs["source"]="Stooq EOD (weekly aggregated)"
    raw["4H"]=resample_4h(raw.get("1H"))
    core=["Weekly","Daily","4H","1H","1h","5m"]; result={k:stats(raw.get(k)) for k in core};result["1m"]=stats(raw.get("1m"))
    good=[k for k in core if result[k].get("ok")]; directions=[result[k].get("direction") for k in core]
    side="LONG" if len(good)==6 and all(x=="BULL" for x in directions) else "SHORT" if len(good)==6 and all(x=="BEAR" for x in directions) else "NO TRADE"
    daily=result["Daily"]; price=float(next((raw[k].Close.iloc[-1] for k in ["1m","5m","1h","Daily"] if raw.get(k) is not None),daily.get("price",0)))
    atr=daily.get("atr",price*.015) or price*.015; entry=price
    stop=price-1.5*atr if side=="LONG" else price+1.5*atr if side=="SHORT" else None
    target=price+2.5*atr if side=="LONG" else price-2.5*atr if side=="SHORT" else None
    rr=abs(target-entry)/abs(entry-stop) if stop is not None and entry!=stop else 0
    if side!="NO TRADE" and rr<1.5:side="NO TRADE";entry=stop=target=None;rr=0
    eta="non stimabile"
    hourly=raw.get("1H")
    if side!="NO TRADE" and hourly is not None and len(hourly)>40:
        median=float((hourly.High-hourly.Low).tail(30).median())
        if median>0:eta=f"~{max(1,int(np.ceil(abs(target-entry)/median)))} ore circa (scenario, non garanzia)"
    missing=[k for k in core if not result[k].get("ok")]
    reason=["timeframe non concordi o dati insufficienti"] if side=="NO TRADE" else []
    if side=="NO TRADE":reason.append("assenza di conferma multi-timeframe; evitare di forzare entry/ETA")
    short_data=get_short_interest(symbol) if get_short_interest else {"available":False,"reason":"modulo short interest non disponibile"}
    consob_data={"available":False,"reason":"feed PNC non disponibile"}
    if get_consob_short_positions:
        try:
            info=yf.Ticker(symbol).info if yf else {}
            issuer=info.get("shortName") or info.get("longName") or info.get("displayName")
            isin=info.get("isin")
            consob_data=get_consob_short_positions(symbol,issuer_name=issuer,isin=isin)
        except Exception as exc:
            logging.warning("Ticker identity lookup for CONSOB failed: %s",type(exc).__name__)
    report={"symbol":symbol,"short_interest":short_data,"consob_pnc":consob_data,"side":side,"price":price,"entry":entry,"stop":stop,"target":target,"rr":rr,"eta":eta,"stats":result,"quality":"buona" if len(good)==6 else "parziale","source":"Stooq EOD (backup)" if raw.get("Daily") is not None and raw["Daily"].attrs.get("source") else "Yahoo Finance","missing":missing,"reason":reason,"valid":len(good),"timestamp":datetime.now(timezone.utc).isoformat(),"wyckoff":wyckoff(raw.get("Daily"),daily)}
    chart=_chart(symbol,raw.get("Daily"),daily,entry,stop,target,side,eta) if daily.get("ok") else None
    return report,chart
