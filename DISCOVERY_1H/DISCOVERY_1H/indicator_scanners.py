"""Beginner-friendly Ichimoku and volatility scanners with annotated PNG charts."""
import market_data_hub
from datetime import datetime, timezone
from pathlib import Path
import math
import pandas as pd
import yfinance as yf
from chart_branding import add_project_logo, add_project_legend

def _frame(symbol, period="1y", interval="1d"):
    d=market_data_hub.history(symbol,period=period, interval=interval, auto_adjust=True, timeout=18)
    if d is None or d.empty:
        raise ValueError("Feed senza dati per questo ticker")
    d=d.rename(columns=str.title).dropna(subset=["High","Low","Close"])
    if len(d)<80:
        raise ValueError("Storico insufficiente per indicatori (servono almeno 80 barre)")
    stamp=pd.Timestamp(d.index[-1])
    stamp=stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    age=max(0,(datetime.now(timezone.utc)-stamp.to_pydatetime()).total_seconds()/60)
    d.attrs.update(source="Yahoo Finance",stamp=stamp.strftime("%Y-%m-%d %H:%M UTC"),age_min=age)
    return d

def _fmt(v):
    return f"{float(v):,.2f}"

def _dist(price, level):
    delta=float(price)-float(level)
    pct=delta/max(abs(float(price)),1e-12)*100
    return delta,pct

def _theme(ax, title, subtitle):
    # White canvas and high-contrast labels/lines for Telegram on mobile.
    ax.set_facecolor("#ffffff")
    ax.figure.set_facecolor("#ffffff")
    ax.set_title(title,loc="left",color="#17212b",fontsize=17,fontweight="bold",pad=18)
    ax.text(0,1.015,subtitle,transform=ax.transAxes,color="#526170",fontsize=9,va="bottom")
    ax.tick_params(colors="#263746",labelsize=8)
    for spine in ax.spines.values(): spine.set_color("#aeb9c4")
    ax.grid(color="#cbd5df",alpha=.58,linestyle="--",linewidth=.6)
    ax.set_ylabel("Prezzo",color="#263746")

def _save_cloud_chart(d,symbol,ten,kij,span_a,span_b,price,cloud_top,cloud_bottom,state,path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    q=d.tail(150).copy()
    x=mdates.date2num(q.index.to_pydatetime())
    fig,ax=plt.subplots(figsize=(13,7))
    _theme(ax,f"ICHIMOKU CLOUD  ·  {symbol}",f"Prezzo e linee Ichimoku | {d.attrs.get('stamp','timestamp n/d')} | {d.attrs.get('source','feed n/d')}")
    # Real candle bodies and wicks, so the PNG can be read without knowing the indicator.
    width=.58 if len(x)>1 else .5
    for i,(_,row) in enumerate(q.iterrows()):
        up=row.Close>=row.Open
        col="#16803c" if up else "#c62828"
        ax.vlines(x[i],row.Low,row.High,color=col,linewidth=.75,alpha=.9)
        bottom=min(row.Open,row.Close); height=max(abs(row.Close-row.Open),price*.00015)
        ax.bar(x[i],height,bottom=bottom,width=width,color=col,edgecolor=col,linewidth=.35,zorder=3)
    # Cloud values are displaced forward by 26 bars; no future market prices are used.
    a=span_a.shift(-26).reindex(q.index); b=span_b.shift(-26).reindex(q.index)
    ax.plot(q.index,ten.reindex(q.index),color="#d62728",lw=2.0,label="Tenkan · 9")
    ax.plot(q.index,kij.reindex(q.index),color="#1f77b4",lw=2.0,label="Kijun · 26")
    ax.plot(q.index,a,color="#2ca02c",lw=1.6,label="Senkou A · proiettata")
    ax.plot(q.index,b,color="#ff7f0e",lw=1.6,label="Senkou B · proiettata")
    ax.fill_between(x,a.to_numpy(float),b.to_numpy(float),where=(a.to_numpy(float)>=b.to_numpy(float)),color="#2ca02c",alpha=.13,interpolate=True)
    ax.fill_between(x,a.to_numpy(float),b.to_numpy(float),where=(a.to_numpy(float)<b.to_numpy(float)),color="#d62728",alpha=.12,interpolate=True)
    ax.axhline(price,color="#111827",lw=1.2,ls="--",alpha=.9)
    ax.annotate(f"PREZZO  {_fmt(price)}",xy=(x[-1],price),xytext=(8,7),textcoords="offset points",color="#111827",fontsize=9,fontweight="bold")
    for val,label,color in [(float(ten.iloc[-1]),"TENKAN","#d62728"),(float(kij.iloc[-1]),"KIJUN","#1f77b4")]:
        ax.annotate(f"{label}  {_fmt(val)}",xy=(x[-1],val),xytext=(8,-12 if label=="TENKAN" else 12),textcoords="offset points",color=color,fontsize=8,fontweight="bold")
    ax.text(.015,.94,f"KUMO  {_fmt(cloud_bottom)} – {_fmt(cloud_top)}\n{state.upper()}",transform=ax.transAxes,va="top",color="#17212b",fontsize=10,bbox=dict(boxstyle="round,pad=.5",facecolor="#f5f8fb",edgecolor="#aeb9c4",alpha=.98))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    add_project_logo(fig,f"ICHIMOKU CLOUD  ·  {symbol}")
    add_project_legend(fig,ax,ncol=3,fontsize=6.8)
    fig.subplots_adjust(left=.07,right=.92,top=.77,bottom=.19)
    fig.savefig(path,dpi=170,facecolor=fig.get_facecolor());plt.close(fig)
    return path

def _multi_scanner(symbol):
    """Use the bot's existing multi-timeframe technical scanner; never invent missing consensus."""
    try:
        from technical_analysis import analyze
        report,_=analyze(symbol)
        daily=report.get("stats",{}).get("Daily",{})
        return report,daily,None
    except Exception as exc:
        return None,{},type(exc).__name__

def cloud(symbol="SPY",interval="1d"):
    symbol=symbol.strip().upper()
    d=_frame(symbol,"2y" if interval=="1d" else "60d",interval)
    hi,lo=d.High,d.Low
    ten=(hi.rolling(9).max()+lo.rolling(9).min())/2
    kij=(hi.rolling(26).max()+lo.rolling(26).min())/2
    span_a=(ten+kij)/2
    span_b=(hi.rolling(52).max()+lo.rolling(52).min())/2
    c=float(d.Close.iloc[-1]);t=float(ten.iloc[-1]);k=float(kij.iloc[-1])
    # Cloud aligned to today's candle (the raw spans are projected 26 bars forward).
    a_now=float(span_a.shift(26).iloc[-1]);b_now=float(span_b.shift(26).iloc[-1])
    top=max(a_now,b_now);bottom=min(a_now,b_now)
    state="sopra la Kumo" if c>top else "sotto la Kumo" if c<bottom else "dentro la Kumo"
    t_delta,t_pct=_dist(c,t);k_delta,k_pct=_dist(c,k)
    cross="Tenkan sopra Kijun" if t>k else "Tenkan sotto Kijun" if t<k else "Tenkan e Kijun coincidenti"
    line_gap=t-k
    gap=abs(line_gap)/max(abs(c),1e-12)*100
    chart=_save_cloud_chart(d,symbol,ten,kij,span_a,span_b,c,top,bottom,state,f"/tmp/cloud_{symbol.replace('.','_').replace('/','_')}.png")
    scan,daily,scan_error=_multi_scanner(symbol)
    if scan:
        side=scan.get("side","NO TRADE");valid=scan.get("valid",0);quality=scan.get("quality","parziale")
        rsi=daily.get("rsi");macd=daily.get("macd_hist");trend=daily.get("trendline");vr=daily.get("volume_ratio")
        tech=(f"Scanner multi-timeframe: {side} ({valid}/6 timeframe concordi, qualità {quality}). "
              f"RSI giornaliero {rsi:.1f}" if isinstance(rsi,(int,float)) else "RSI giornaliero n/d")
        tech+=f"; MACD {'positivo' if isinstance(macd,(int,float)) and macd>0 else 'negativo' if isinstance(macd,(int,float)) and macd<0 else 'n/d'}"
        tech+=f"; trendline {trend or 'n/d'}; volumi {vr:.2f}× media" if isinstance(vr,(int,float)) else f"; trendline {trend or 'n/d'}; volumi n/d"
        if side in ("LONG","SHORT") and daily.get("target") is not None:
            forecast=f"SCENARIO multi-scanner: {side}. Livello indicativo { _fmt(scan.get('target')) if scan.get('target') else 'n/d'}; invalidazione/stop del modello {_fmt(scan.get('stop')) if scan.get('stop') else 'n/d'}. Sono livelli condizionali dello scanner, non promessa."
        else:
            forecast="SCENARIO: scanner non trova una convergenza direzionale completa. Non forzo un target; attendo conferma sopra/sotto Kumo e allineamento dei timeframe."
    else:
        tech=f"Scanner multi-timeframe non disponibile ({scan_error}); la lettura resta Ichimoku-only."
        forecast="Scenario non formulato: servono dati degli altri scanner per una previsione integrata."
    freshness=f"Dato Yahoo: {d.attrs['stamp']} (età feed circa {d.attrs['age_min']:.0f} min)."
    if d.attrs["age_min"]>180:freshness+=" ⚠️ Dato datato: non interpretare come prezzo in tempo reale."
    # Always quantify distance to BOTH cloud edges, irrespective of the state.
    # Signed distances: positive means price is above the edge, negative below.
    lower_delta=c-bottom; upper_delta=c-top
    location=(f"({symbol} a {_fmt(c)}: distanza dal bordo inferiore {_fmt(bottom)} = "
      f"{lower_delta:+.2f}; distanza dal bordo superiore {_fmt(top)} = {upper_delta:+.2f}. "
      f"Valori positivi = prezzo sopra il bordo; negativi = sotto.)")
    if state=="dentro la Kumo":
        expectation=(f"ASPETTATIVA — prevale consolidamento/indecisione finché resta tra {_fmt(bottom)} e {_fmt(top)}. "
          f"Conferma rialzista: chiusura sopra {_fmt(top)}, Tenkan che supera Kijun e volumi in aumento. "
          f"Conferma ribassista: chiusura sotto {_fmt(bottom)} con Tenkan ancora sotto Kijun. Kijun {_fmt(k)} è il riferimento di riequilibrio: distanza prezzo {k_delta:+.2f} ({k_pct:+.2f}%).")
    elif c>top:
        expectation=(f"ASPETTATIVA — bias positivo sopra la nube; {_fmt(top)} è il primo supporto dinamico. "
          f"Chiusura sotto {_fmt(top)} e rientro nella Kumo indebolirebbero il quadro; proseguimento da confermare con Tenkan/Kijun e volumi.")
    else:
        expectation=(f"ASPETTATIVA — bias debole sotto la nube; {_fmt(bottom)} è la prima resistenza di recupero. "
          f"Una chiusura sopra {_fmt(top)} migliorerebbe nettamente il quadro; controllare incrocio Tenkan/Kijun e volumi.")
    line_read=(f"{cross}: la linea veloce è {'più forte' if t>k else 'più debole' if t<k else 'in equilibrio'} rispetto alla lenta. "
      f"Scarto Tenkan−Kijun {line_gap:+.2f} ({line_gap/max(abs(c),1e-12)*100:+.2f}% del prezzo): è un divario di momentum, NON un target né una previsione di movimento della stessa percentuale. "
      f"Il prezzo dista dalla Kijun {_fmt(abs(k_delta))} ({abs(k_pct):.2f}%); un ritorno verso {_fmt(k)} equivarrebbe a un pullback di circa {abs(k_pct):.2f}%.")
    text=(f"☁️ ICHIMOKU — {symbol} · timeframe {interval}\n"
      f"Prezzo osservato: {_fmt(c)} | Kumo attuale: {_fmt(bottom)}–{_fmt(top)}. Il prezzo è {state}: "
      f"{'contesto generalmente favorevole' if c>top else 'contesto generalmente debole' if c<bottom else 'zona di equilibrio/indecisione'}.\n{location}\n\n"
      f"📍 DISTANZE\nTenkan (veloce): {_fmt(t)} | prezzo meno Tenkan: {t_delta:+.2f} ({t_pct:+.2f}%).\n"
      f"Kijun (lenta): {_fmt(k)} | prezzo meno Kijun: {k_delta:+.2f} ({k_pct:+.2f}%).\n{line_read}\n\n"
      f"🧭 LETTURA E ASPETTATIVE\n{expectation}\n\n🔎 CONFERME\n{tech}\n{forecast}\n"
      "Scenario condizionale, non certezza né segnale autonomo: indicatori derivati dagli stessi prezzi non sono conferme indipendenti.\n"
      f"{freshness}\nPNG: sfondo bianco, linee ad alto contrasto e livelli annotati.")
    return text,chart

def bands(symbol="SPY",method="BOTH",interval="1h"):
    symbol=symbol.strip().upper()
    d=_frame(symbol,"1y" if interval=="1d" else "60d",interval)
    c,h,l=d.Close,d.High,d.Low
    mid=c.rolling(20).mean();std=c.rolling(20).std(ddof=0);upper=mid+2*std;lower=mid-2*std
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1)
    atr=tr.rolling(20).mean();ema=c.ewm(span=20,adjust=False).mean();ku=ema+1.5*atr;kl=ema-1.5*atr
    p=float(c.iloc[-1]);m=float(mid.iloc[-1]);bb_u=float(upper.iloc[-1]);bb_l=float(lower.iloc[-1]);kc_u=float(ku.iloc[-1]);kc_l=float(kl.iloc[-1])
    width=(bb_u-bb_l)/max(abs(m),1e-9)*100
    squeeze=bb_u<kc_u and bb_l>kc_l
    prev_squeeze=bool(upper.iloc[-2]<ku.iloc[-2] and lower.iloc[-2]>kl.iloc[-2])
    squeeze_start=squeeze and not prev_squeeze
    pos="sopra Bollinger" if p>bb_u else "sotto Bollinger" if p<bb_l else "tra le bande Bollinger"
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    q=d.tail(150);x=mdates.date2num(q.index.to_pydatetime())
    fig,ax=plt.subplots(figsize=(13,7))
    _theme(ax,f"BOLLINGER + KELTNER  ·  {symbol}",f"Volatilità e compressione | {d.attrs.get('stamp','timestamp n/d')} | {d.attrs.get('source','feed n/d')}")
    ax.plot(q.index,q.Close,color="#17212b",lw=1.8,label="Prezzo di chiusura",zorder=4)
    ax.plot(q.index,mid.reindex(q.index),color="#ffc857",lw=1.5,label="Bollinger media 20")
    ax.plot(q.index,upper.reindex(q.index),color="#a78bfa",lw=1.3,label="Bollinger +2σ")
    ax.plot(q.index,lower.reindex(q.index),color="#a78bfa",lw=1.3,label="Bollinger −2σ")
    ax.fill_between(x,lower.reindex(q.index).to_numpy(float),upper.reindex(q.index).to_numpy(float),color="#8b5cf6",alpha=.13)
    ax.plot(q.index,ema.reindex(q.index),color="#55c2ff",lw=1.1,ls="--",label="Keltner EMA 20")
    ax.plot(q.index,ku.reindex(q.index),color="#40d6b0",lw=1.2,label="Keltner +1,5 ATR")
    ax.plot(q.index,kl.reindex(q.index),color="#40d6b0",lw=1.2,label="Keltner −1,5 ATR")
    ax.axhline(p,color="#17212b",lw=1.0,ls=":",alpha=.8)
    ax.annotate(f"PREZZO {_fmt(p)}",xy=(x[-1],p),xytext=(8,7),textcoords="offset points",color="#17212b",fontsize=9,fontweight="bold")
    badge="SQUEEZE ATTIVO" if squeeze else "SQUEEZE TERMINATO" if prev_squeeze else "NESSUNO SQUEEZE"
    ax.text(.015,.95,f"{badge}\nLARGHEZZA BB {width:.2f}%",transform=ax.transAxes,va="top",color="#f4f7ff",fontsize=11,fontweight="bold",bbox=dict(boxstyle="round,pad=.5",facecolor="#172438",edgecolor="#43556d",alpha=.95))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    add_project_logo(fig,f"BOLLINGER + KELTNER  ·  {symbol}")
    add_project_legend(fig,ax,ncol=3,fontsize=6.8)
    fig.subplots_adjust(left=.07,right=.92,top=.748,bottom=.19)
    path=f"/tmp/bands_{symbol.replace('.','_').replace('/','_')}.png"
    fig.savefig(path,dpi=170,facecolor=fig.get_facecolor());plt.close(fig)
    stamp=f"Dato Yahoo: {d.attrs['stamp']} (età circa {d.attrs['age_min']:.0f} min)."
    if d.attrs["age_min"]>180:stamp+=" ⚠️ Dato datato: non è un prezzo in tempo reale."
    text=(
      f"📊 BANDS — {symbol} · timeframe {interval}\\n"
      f"Prezzo osservato {_fmt(p)} ({pos}).\\n"
      f"Distanze Bollinger: bordo inferiore {_fmt(bb_l)} → {p-bb_l:+.2f}; bordo superiore {_fmt(bb_u)} → {p-bb_u:+.2f}.\\n"
      f"Distanze Keltner: bordo inferiore {_fmt(kc_l)} → {p-kc_l:+.2f}; bordo superiore {_fmt(kc_u)} → {p-kc_u:+.2f}.\\n"
      f"Bollinger (media 20, ±2σ): {_fmt(bb_l)}–{_fmt(bb_u)}; larghezza {width:.2f}% della media: "
      f"{'molto compressa' if width<4 else 'relativamente contenuta' if width<8 else 'ampia'}.\\n"
      f"Keltner (EMA20 ±1,5 ATR): {_fmt(kc_l)}–{_fmt(kc_u)}. Squeeze: {'ATTIVO' if squeeze else 'non attivo'}.\\n\\n"
      "🧒 Bollinger misura quanto il prezzo si allarga o restringe; Keltner usa una misura diversa. "
      "Quando Bollinger resta dentro Keltner c'è compressione: può precedere un'accelerazione, ma non ne indica la direzione.\\n"
      f"{'Compressione appena comparsa: osservare la rottura e le conferme.' if squeeze_start else 'Per la direzione servono chiusura oltre il bordo, trend e conferme.'}\\n"
      "Un tocco della banda non è inversione automatica; i livelli sono dinamici, non target garantiti.\\n"
      + stamp
    )
    return text,path

def indicator_confirmation(symbol, side, frame="1d"):
    """Compact Ichimoku + volatility context for /top, capped and non-voting.

    This is deliberately an overlay rather than another consensus family:
    Ichimoku/Bands are derived from the same OHLC feed as other technical
    scanners, so counting them as independent votes would inflate confidence.
    """
    side=str(side).upper()
    if side not in ("LONG","SHORT"):
        return {"available":False,"adjustment":0,"note":"direzione non valida"}
    d=_frame(symbol,"2y" if frame=="1d" else "60d",frame)
    h,l,c=d.High,d.Low,d.Close
    ten=(h.rolling(9).max()+l.rolling(9).min())/2
    kij=(h.rolling(26).max()+l.rolling(26).min())/2
    raw_a=(ten+kij)/2
    raw_b=(h.rolling(52).max()+l.rolling(52).min())/2
    px=float(c.iloc[-1]);tv=float(ten.iloc[-1]);kv=float(kij.iloc[-1])
    ca=float(raw_a.shift(26).iloc[-1]);cb=float(raw_b.shift(26).iloc[-1])
    cloud_low=min(ca,cb);cloud_high=max(ca,cb)
    cloud_state="above" if px>cloud_high else "below" if px<cloud_low else "inside"
    aligned=(tv>kv and cloud_state=="above") if side=="LONG" else (tv<kv and cloud_state=="below")
    opposed=(tv<kv and cloud_state=="below") if side=="LONG" else (tv>kv and cloud_state=="above")
    bbmid=c.rolling(20).mean();std=c.rolling(20).std(ddof=0)
    bbu=bbmid+2*std;bbl=bbmid-2*std
    tr=pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1)
    atr=tr.rolling(20).mean();ema=c.ewm(span=20,adjust=False).mean()
    kcu=ema+1.5*atr;kcl=ema-1.5*atr
    squeeze=bool(float(bbu.iloc[-1])<float(kcu.iloc[-1]) and float(bbl.iloc[-1])>float(kcl.iloc[-1]))
    # Only small adjustments; do not turn these correlated indicators into votes.
    cloud_adj=3 if aligned else -2 if opposed else 0
    band_side=("above" if px>float(bbmid.iloc[-1]) else "below" if px<float(bbmid.iloc[-1]) else "neutral")
    band_adj=2 if ((side=="LONG" and band_side=="above") or (side=="SHORT" and band_side=="below")) and not squeeze else -1 if ((side=="LONG" and band_side=="below") or (side=="SHORT" and band_side=="above")) else 0
    adjustment=max(-5,min(5,cloud_adj+band_adj))
    cloud_words={"above":"prezzo sopra Kumo","below":"prezzo sotto Kumo","inside":"prezzo dentro Kumo"}
    note=(f"Ichimoku: {cloud_words[cloud_state]}, Tenkan {'sopra' if tv>kv else 'sotto' if tv<kv else 'allineata a'} Kijun; "
          f"Bollinger: prezzo {band_side} media; {'squeeze attivo (direzione non anticipata)' if squeeze else 'compressione non attiva'}. "
          f"Overlay tecnico {adjustment:+d}/5, non voto indipendente.")
    return {"available":True,"adjustment":adjustment,"note":note,"price":px,"tenkan":tv,"kijun":kv,
            "cloud_state":cloud_state,"bb_width_pct":(float(bbu.iloc[-1])-float(bbl.iloc[-1]))/max(abs(float(bbmid.iloc[-1])),1e-9)*100,
            "squeeze":squeeze,"stamp":d.attrs.get("stamp"),"age_min":d.attrs.get("age_min")}
