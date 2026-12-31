"""Two cautious, OHLCV-only projections attached to /analisi reports.
Forecasts are scenario estimates, not certainty; avoid interpreting charts as advice.
"""
from __future__ import annotations
import os, logging
import numpy as np
import pandas as pd
from chart_branding import add_project_logo, add_project_legend

def _price_axis_ticks(ax):
    """Show ten unlabeled price ticks inside each major price interval."""
    from matplotlib.ticker import MaxNLocator, FixedLocator, FormatStrFormatter
    ax.yaxis.set_major_locator(MaxNLocator(nbins=7, steps=[1, 2, 2.5, 5, 10]))
    ax.yaxis.set_major_formatter(FormatStrFormatter("%.3f"))
    ax.figure.canvas.draw()
    major=ax.get_yticks()
    minor=[]
    for lower,upper in zip(major[:-1],major[1:]):
        minor.extend(np.linspace(lower,upper,12)[1:-1])
    ax.yaxis.set_minor_locator(FixedLocator(minor))
    ax.tick_params(axis="y",which="major",length=7,width=1.0)
    ax.tick_params(axis="y",which="minor",length=3,width=.65)
    ax.grid(axis="y",which="major",alpha=.24)
    ax.grid(axis="y",which="minor",linestyle=":",alpha=.12)


def _download(symbol):
    import yfinance as yf
    d=yf.Ticker(symbol).history(period="4mo", interval="1d", auto_adjust=True, actions=False)
    if d is None or d.empty: raise ValueError("feed OHLCV vuoto")
    d=d.rename(columns=str.title)
    cols=["Open","High","Low","Close","Volume"]
    if not set(cols).issubset(d.columns): raise ValueError("colonne OHLCV mancanti")
    d=d[cols].dropna().tail(65)
    if len(d)<40: raise ValueError("servono almeno 40 sedute valide")
    return d

def _plot_volume(d, symbol, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    q=d.tail(42).copy(); close=q.Close.astype(float); vol=q.Volume.astype(float)
    # Approximate volume-at-price from daily candle typical price; no intraday footprint.
    tp=(q.High+q.Low+q.Close)/3
    bins=np.linspace(float(q.Low.min()),float(q.High.max()),26)
    hist,_=np.histogram(tp,bins=bins,weights=vol)
    centers=(bins[:-1]+bins[1:])/2; poc=float(centers[np.argmax(hist)])
    vah=float(centers[np.where(np.cumsum(hist)>=.70*hist.sum())[0][-1]])
    val=float(centers[np.where(np.cumsum(hist)>=.30*hist.sum())[0][0]])
    atr=float((q.High-q.Low).rolling(14).mean().iloc[-1])
    # Trend and expected range; one point per upcoming trading session.
    x=np.arange(len(close)); slope=float(np.polyfit(x,close,1)[0])
    last=float(close.iloc[-1]); base=slope
    days=np.arange(1,6); expected=last+base*days
    # Volume-weighted areas serve as conditional magnets/levels, not exact closes.
    expected=np.clip(expected, last-1.25*atr, last+1.25*atr)
    dates=pd.bdate_range(q.index[-1]+pd.Timedelta(days=1),periods=5)
    fig,ax=plt.subplots(figsize=(10.5,5.4))
    fig.subplots_adjust(bottom=.082,top=.77)
    ax.plot(q.index,close,label="Close storico",linewidth=1.7)
    ax.plot(dates,expected,"o--",label="Proiezione prezzi · 5 sedute",linewidth=1.8)
    # One and only one numeric forecast label: the terminal projected session.
    ax.annotate(
        f"{dates[-1]:%d/%m}\n€{expected[-1]:.3f}",
        (dates[-1],expected[-1]),xytext=(-8,10),textcoords="offset points",
        ha="right",fontsize=8,weight="bold",
    )
    for level,name in [(poc,"POC proxy"),(vah,"Value area alta proxy"),(val,"Value area bassa proxy")]:
        ax.axhline(level,linestyle=":",linewidth=1,label=f"{name}: {level:.2f}")
    ax.fill_between(dates,expected-0.45*atr,expected+0.45*atr,alpha=.16,label="Fascia indicativa ±0,45 ATR")
    ax.set_ylabel("Prezzo (€)"); _price_axis_ticks(ax); ax.grid(axis="x",alpha=.12)
    add_project_logo(fig,f"{symbol}  |  PROIEZIONE VOLUMETRICA · 5 SEDUTE")
    add_project_legend(fig,ax,ncol=3,fontsize=6.8)
    fig.autofmt_xdate(); fig.tight_layout(rect=[0,.02,1,.77]); fig.savefig(out,dpi=145,facecolor="white"); plt.close(fig)
    text=("PREZZI ATTESI — prossime 5 sedute: " + "; ".join(f"{dt:%A %d/%m/%Y}: €{px:.2f}" for dt,px in zip(dates,expected)) + "\n\nMetodo: 42 sedute (circa 2 mesi), prezzo tipico giornaliero ponderato per volume per costruire un profilo prezzo-volume approssimato; "
      f"POC proxy {poc:.2f}, area di valore proxy {val:.2f}–{vah:.2f}. Trend lineare OHLCV e ATR(14) delimitano lo scenario dei 5 prossimi giorni lavorativi. "
      "Lettura semplice: il profilo indica dove in passato si è scambiato molto. POC "+f"{poc:.2f}"+" è il prezzo più frequentato; area "+f"{val:.2f}–{vah:.2f}"+" è una zona di scambio. Se il prezzo tiene "+f"{val:.2f}"+" può tentare "+f"{poc:.2f}"+" e "+f"{vah:.2f}"+"; sotto "+f"{val:.2f}"+" lo scenario perde forza. Le chiusure elencate per data sono stime, non garanzie. Volume giornaliero: POC/VA sono proxy, non un profilo intraday tick-by-tick. "
      "Confidenza non qualificabile come alta: due mesi e dati daily non bastano per una previsione certa; news, gap e volatilità possono invalidarla.")
    return text

def _plot_cycle(d,symbol,out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    close=d.Close.astype(float).tail(60); y=close.to_numpy()
    logret=np.diff(np.log(y)); centered=logret-np.mean(logret)
    periods=np.arange(8,min(31,len(centered)//2)+1)
    ac=[]
    for p in periods:
        ac.append(float(np.corrcoef(centered[:-p],centered[p:])[0,1]) if np.std(centered[:-p]) and np.std(centered[p:]) else 0)
    if not len(periods): raise ValueError("serie troppo corta per stima ciclica")
    best=int(periods[int(np.argmax(ac))]); strength=float(max(ac))
    # Fit a sinusoid to price residual from a linear trend over selected cycle.
    t=np.arange(len(y)); trend=np.polyval(np.polyfit(t,y,1),t); resid=y-trend
    w=2*np.pi/best; design=np.column_stack([np.sin(w*t),np.cos(w*t),np.ones(len(t))])
    coef=np.linalg.lstsq(design,resid,rcond=None)[0]
    future=np.arange(len(y),len(y)+best); cyc=coef[0]*np.sin(w*future)+coef[1]*np.cos(w*future)
    target=float(np.polyval(np.polyfit(t,y,1),future[-1])+cyc[-1])
    last=float(y[-1]); amplitude=float(np.hypot(coef[0],coef[1]))
    # Conservative amplitude attenuation; cycle is unstable in financial series.
    target=last+(target-last)*0.45
    fig,ax=plt.subplots(figsize=(10.5,5.4))
    fig.subplots_adjust(bottom=.082,top=.88)
    idx=pd.DatetimeIndex(close.index); ax.plot(idx,y,label="Close storico",linewidth=1.7)
    dates=pd.bdate_range(idx[-1]+pd.Timedelta(days=1),periods=best)
    future_trend=np.polyval(np.polyfit(t,y,1),future)
    future_cycle=coef[0]*np.sin(w*future)+coef[1]*np.cos(w*future)
    projected=last+(future_trend+future_cycle-last)*0.45
    # Clean mobile chart: no repeated forecast row, no floating price callout,
    # no dense daily labels. The final estimate is already stated in the caption.
    final_date,final_price=dates[-1],float(projected[-1])
    ax.plot(dates,projected,"--o",markevery=max(1,len(dates)//6),
            label="Proiezione ciclica",linewidth=1.8,markersize=4)
    # Keep the target value exclusively at the furthest forecast date.
    ax.annotate(
        f"{final_date:%d/%m}\n€{final_price:.3f}",
        (final_date,final_price),xytext=(-8,10),textcoords="offset points",
        ha="right",fontsize=8,weight="bold",
    )
    ax.set_title(f"{symbol} — Ciclo OHLCV · {best} sedute")
    ax.set_ylabel("Prezzo (€)"); _price_axis_ticks(ax)
    ax.grid(axis="x",alpha=.10)
    from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
    locator=AutoDateLocator(minticks=3,maxticks=6)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(ConciseDateFormatter(locator))
    add_project_logo(fig,f"{symbol}  |  CICLO OHLCV · {best} SEDUTE")
    add_project_legend(fig,ax,ncol=3,fontsize=6.8)
    fig.tight_layout(pad=1.0,rect=[0,.02,1,.72])
    fig.savefig(out,dpi=145,facecolor="white"); plt.close(fig)
    end_date=dates[-1].strftime("%d/%m/%Y")
    text=("PREZZI ATTESI DEL CICLO — " + "; ".join(f"{dt:%A %d/%m/%Y}: €{px:.2f}" for dt,px in zip(dates,projected)) + "\n\n" + f"Metodo ciclico quantitativo ispirato alla lettura temporale (non ricostruzione ufficiale del metodo Migliorino): "
      f"autocorrelazione dei rendimenti daily su 60 sedute seleziona una periodicità candidata di {best} sedute (correlazione {strength:.2f}); "
      f"fit sinusoidale sul residuo rispetto al trend e attenuazione del 55% per ridurre sovra-adattamento. Finestra obiettivo circa {end_date}, "
      f"livello stimato {target:.2f} al {end_date}. Lettura semplice: il modello cerca un ritmo passato, come un’onda, ma il prezzo non è obbligato a ripeterlo. I valori per data sono scenari condizionali. Periodicità candidata, non ciclo stabile dimostrato: serie breve, scelta ex-post e rumore possono alterare fase e ampiezza. "
      "Il modello non usa news, ma i prezzi storici ne incorporano gli effetti: non può sterilizzarli causalmente. Confermare/invalidare con dati successivi.")
    return text

def make_projections(symbol):
    d=_download(symbol)
    root=os.path.join("/tmp", "projection_"+''.join(c for c in symbol if c.isalnum()))
    volume=root+"_volume.png"; cycle=root+"_cycle.png"
    a=_plot_volume(d,symbol,volume); b=_plot_cycle(d,symbol,cycle)
    return [(volume,"1) Volume / prossime 5 sedute",a),(cycle,"2) Ciclo temporale",b)]
