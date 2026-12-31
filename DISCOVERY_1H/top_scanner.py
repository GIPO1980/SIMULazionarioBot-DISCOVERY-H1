"""Cross-command TOP TEN synthesis with explanatory narratives and a single PNG projection board."""
from __future__ import annotations
import logging
from chart_branding import add_project_logo
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import time

TOP_COMMODITY_EXCLUSIONS = frozenset({
    "BRENT", "WTI", "NATGAS", "GOLD", "SILVER",
    "COPPER", "PLATINUM", "PALLADIUM", "GASOLINE",
})


def _top_equity_universe():
    """TOP-only equity universe; commodity aliases remain untouched in config/Master."""
    import yaml
    with open("config.yaml", encoding="utf-8") as stream:
        cfg = yaml.safe_load(stream) or {}
    symbols = list(dict.fromkeys(
        cfg.get("watchlist_it", []) + cfg.get("watchlist_us", [])
    ))
    return [str(symbol).strip().upper() for symbol in symbols
            if str(symbol).strip().upper() not in TOP_COMMODITY_EXCLUSIONS]

def _collect():
    """Concurrent, isolated scanner families with per-stage timing."""
    from directional_screener import screen
    symbols = _top_equity_universe()
    jobs=[
        ("direction LONG",lambda:screen("LONG",8),"direction","LONG"),
        ("direction SHORT",lambda:screen("SHORT",8),"direction","SHORT"),
        ("trend",lambda:scan(45,symbols=symbols),"trend",None),
        ("breakout",lambda:scan_recent_breakouts(35,symbols=symbols),"breakout",None),
        ("candles",lambda:scan_candles(12,generate_charts=False,include_chart_data=False,symbols=symbols),"candle",None),
        ("fake moves",lambda:__import__("fake_scanner").scan(20,symbols=symbols),"fake",None)]
    def run(job):
        label,fn,source,side_hint=job; start=time.monotonic()
        try:
            values=fn() or []
            logging.info("TOP stage %s: %.1fs, %d records",label,time.monotonic()-start,len(values))
            rows=[]
            for raw in values:
                item=dict(raw)
                if side_hint and not item.get("side"):
                    item["side"]=side_hint
                rows.append((source,item))
            if source in ("direction","candle"):
                aligned=sum(1 for _,item in rows if _has_aligned_1h(source,item,side_hint or item.get("side")))
                logging.info("TOP 1h evidence %s: %d/%d records aligned and fresh",label,aligned,len(rows))
            return rows
        except Exception as exc:
            logging.warning("TOP stage %s failed in %.1fs: %s",label,time.monotonic()-start,type(exc).__name__)
            return []
    records=[]
    started=time.monotonic()
    with ThreadPoolExecutor(max_workers=2,thread_name_prefix="top-scan") as pool:
        futures=[pool.submit(run,job) for job in jobs]
        for future in as_completed(futures): records.extend(future.result())
    counts={}
    for source,_ in records: counts[source]=counts.get(source,0)+1
    logging.info("TOP scan summary: %.1fs total; universe=%d equities; records=%s",
                 time.monotonic()-started,len(symbols),counts)
    return records

def _has_aligned_1h(source,item,side):
    """Return true only when the scanner snapshot documents a same-side 1h confirmation."""
    side=str(side or "").upper()
    if side not in ("LONG","SHORT"):
        return False
    if source=="direction":
        sign=1 if side=="LONG" else -1
        try:
            if int(item.get("intraday_alignment",0) or 0)!=sign:
                return False
        except (TypeError,ValueError):
            return False
        for detail in item.get("intraday_detail") or []:
            token=str(detail).split(" ",1)[0]
            if token.startswith("1h:"):
                try:
                    return int(token.split(":",1)[1])==sign
                except (TypeError,ValueError):
                    return False
        return False
    if source=="candle":
        return "1h" in {str(value).lower() for value in (item.get("agree") or [])}
    return False


def _merge(records,context=None):
    """Select by distinct scanner family, not by raw record count."""
    by={}
    fake_by_symbol={}
    family_of={"direction":"direction","trend":"trend","breakout":"trend",
               "candle":"candle"}
    for source,x in records:
        symbol=str(x.get("symbol") or x.get("ticker") or "").upper()
        side=str(x.get("side") or "").upper()
        if source=="breakout" and side not in ("LONG","SHORT"):
            side=str(x.get("direction") or x.get("trend") or "").upper()
        if source=="fake":
            if symbol: fake_by_symbol.setdefault(symbol,[]).append(dict(x))
            continue
        family=family_of.get(source)
        if not symbol or side not in ("LONG","SHORT") or not family:
            continue
        item=dict(x);item["symbol"]=symbol;item["side"]=side
        a=by.setdefault(symbol,{"symbol":symbol,"family_rows":{},"all_sources":{},"score":0})
        a["family_rows"].setdefault(family,[]).append((source,item,side))
        a["all_sources"].setdefault(source,[]).append(item)

    def quality(source,item):
        q=item.get("score",item.get("ranking"))
        if q is None and source=="candle":
            q=min(90,45+12*len(item.get("patterns",{})))
        if q is None:
            q=55.0
        try:
            return max(0.0,min(100.0,float(q)))
        except (TypeError,ValueError):
            return 55.0

    out=[]
    weights={"direction":26,"trend":27,"candle":20,"fake":12}
    for a in by.values():
        votes={"LONG":{},"SHORT":{}}
        internal_conflicts=[]
        conflicting_evidence=[]
        for family,rows in a["family_rows"].items():
            directions={side for _,_,side in rows}
            if len(directions)!=1:
                internal_conflicts.append(f"{family}: segnali discordanti")
                conflicting_evidence.extend(rows)
                continue
            direction=next(iter(directions))
            votes[direction][family]=rows

        long_families=set(votes["LONG"])
        short_families=set(votes["SHORT"])
        if len(long_families)==len(short_families):
            continue
        side="LONG" if len(long_families)>len(short_families) else "SHORT"
        opposing="SHORT" if side=="LONG" else "LONG"
        supporting_families=set(votes[side])
        opposing_families=set(votes[opposing])
        # Require at least two genuinely distinct motors. Two opposing
        # independent families invalidate the thesis; one minority family
        # is retained as an explicit conflict and penalized, never hidden.
        if len(supporting_families)<2 or len(opposing_families)>=2:
            continue

        evidence=[row for family in supporting_families for row in votes[side][family]]
        conflicting_evidence.extend(row for family in opposing_families for row in votes[opposing][family])
        sources={}
        for source,item,_ in evidence:
            sources[source]=item
        qualities={}
        for family in supporting_families:
            qualities[family]=max(quality(source,item) for source,item,_ in votes[side][family])
        total_weight=sum(weights[family] for family in supporting_families)
        raw=sum(weights[family]*qualities[family] for family in supporting_families)/total_weight
        raw+=min(9,max(0,len(supporting_families)-1)*3)
        conflict_count=len(opposing_families)+len(internal_conflicts)
        raw-=min(16,8*len(opposing_families)+5*len(internal_conflicts))

        a["score_details"]=qualities
        a["score"]=max(0,min(99,int(round(raw))))
        # Fake is a contextual modifier, never a standalone vote or automatic contrarian.
        fake_rows=fake_by_symbol.get(a["symbol"],[])
        fake_adjust=0;fake_notes=[]
        for ev in fake_rows:
            vr=float(ev.get("volume_ratio") or 0)
            state=str(ev.get("followthrough",""))
            direction=("LONG" if state.endswith("_LONG") else "SHORT" if state.endswith("_SHORT") else "")
            if direction and vr>=1.5:
                fake_adjust=max(-5,min(5,fake_adjust+(4 if direction==side else -4)))
                fake_notes.append(f"{state} ({vr:.1f}x vol)")
        a["score"]=max(0,min(99,a["score"]+fake_adjust))
        a["fake_context"]={"adjustment":fake_adjust,"notes":fake_notes}
        a["context_adjustment"],a["context_note"]=(0,"contesto non disponibile")
        if context:
            try:
                a["context_adjustment"],a["context_note"]=ticker_overlay(a["symbol"],context,side)
                a["score"]=max(0,min(99,a["score"]+int(round(a["context_adjustment"]))))
            except Exception:
                pass
        a["side"]=side
        a["families"]=supporting_families
        a["independent_confirmations"]=len(supporting_families)
        a["conflicts"]=sorted(internal_conflicts+[f"{family}: direzione opposta" for family in opposing_families])
        a["conflicting_confirmations"]=conflict_count
        a["conflicting_evidence"]=conflicting_evidence
        a["sources"]=sources
        a["evidence"]=evidence
        fifteen=[{"source":source,"side":ev_side} for source,item,ev_side in evidence
                 if _has_aligned_1h(source,item,side)]
        if not fifteen:
            continue
        a["1h_confirmation"]=fifteen[0]
        a["selection_note"]=(f"{len(supporting_families)} motori indipendenti concordi"
                             +(f"; {conflict_count} conferma/e contraria/e da valutare" if conflict_count else ""))
        preferred=["candle","breakout","trend","direction"]
        price=None
        for source in preferred:
            item=sources.get(source)
            if item:
                try:
                    value=float(item.get("price",0) or 0)
                    if value>0:
                        price=value
                        break
                except (TypeError,ValueError):
                    pass
        if price is None:
            continue
        a["price"]=price
        a.pop("family_rows",None)
        a.pop("all_sources",None)
        out.append(a)
    logging.info("TOP 1h gate: %d consensus candidates passed with aligned closed 1h evidence",len(out))
    return sorted(out,key=lambda x:(-x["score"],-x["independent_confirmations"],x["symbol"]))

def _levels(a):
    """Choose an auditable target source and explicit invalidation, never force."""
    import numpy as np
    symbol=a["symbol"];side=a["side"];sgn=1 if side=="LONG" else -1;price=a["price"]
    frame=None
    try:
        import market_data_hub
        frame=market_data_hub.history(symbol,period="6mo",interval="1d",auto_adjust=True,timeout=12)
        if frame is not None and len(frame)>=30: frame=frame.dropna(subset=["High","Low","Close"])
        else: frame=None
    except Exception: frame=None
    if frame is None or frame.empty:
        # Yahoo 401/429 or symbol without Yahoo history: use Stooq EOD.
        # This is strictly daily OHLCV; never substitute it for intraday bars.
        try:
            from market_data_fallback import daily_fallback
            frame=daily_fallback(symbol,min_rows=35)
        except Exception as exc:
            logging.debug("TOP Stooq levels %s unavailable: %s",symbol,type(exc).__name__)
            frame=None
    if frame is None or frame.empty or len(frame)<30:
        return None
    frame=frame.dropna(subset=["High","Low","Close"])
    if len(frame)<30:return None
    close=frame.Close.astype(float);high=frame.High.astype(float);low=frame.Low.astype(float)
    atr=float((high-low).rolling(14).mean().iloc[-1])
    if not np.isfinite(atr) or atr<=0: atr=price*.02
    support=float(low.tail(30).min());resistance=float(high.tail(30).max())
    stop=price-sgn*1.35*atr;target=price+sgn*2.2*atr;eta=8;kind="ATR / struttura daily"
    # Candlestick and directional targets are useful only when in the chosen
    # direction and within a plausible volatility envelope.
    c=a["sources"].get("candle")
    if c:
        ct=float(c.get("target",0))
        if (ct-price)*sgn>0 and abs(ct-price)<=5*atr :
            target=ct;eta=2;kind="pattern candlestick multi-TF · target tecnico"
        cs=float(c.get("stop",0))
        if cs>0 and (price-cs)*sgn>0 and abs(price-cs)<=3*atr: stop=cs
    d=a["sources"].get("direction")
    if d:
        dt=float(d.get("target2",0))
        if (dt-price)*sgn>0 and abs(dt-price)<=6*atr and not c:
            target=dt;eta=3;kind="setup direzionale · ATR target"
        ds=float(d.get("stop",0))
        if ds>0 and (price-ds)*sgn>0 and abs(price-ds)<=4*atr:stop=ds
    tr=a["sources"].get("breakout") or a["sources"].get("trend")
    if tr and kind=="ATR / struttura daily":
        level=float(tr.get("level",tr.get("trendline",0)) or 0)
        if level>0 and (price-level)*sgn>=0 and abs(price-level)<=3*atr:
            stop=level-sgn*.35*atr
            target=price+sgn*max(1.8*atr,abs(price-level)*2)
            eta=5;kind="trendline break · estensione ATR condizionale"
    if (target-price)*sgn<=0 or (price-stop)*sgn<=0: return None
    # Cross-check invalidation against the latest daily close too: exclude
    # a setup if the market has already crossed its stop, even if scanner
    # snapshots were captured at different times.
    observed=float(close.iloc[-1])
    if (side=="LONG" and observed<=stop) or (side=="SHORT" and observed>=stop):
        logging.info("TOP invalidated setup skipped %s %s: daily close %.4f vs stop %.4f",symbol,side,observed,stop)
        return None
    risk=abs(price-stop);reward=abs(target-price)
    return {"price":price,"target":target,"stop":stop,"eta":eta,"kind":kind,"rr":reward/risk,
            "atr":atr,"support":support,"resistance":resistance,"frame":frame}

def _story(a,l):
    side=a["side"];long=side=="LONG";sym=a["symbol"]
    clauses=[]
    for source,x,_ in a["evidence"]:
        if source=="direction":
            clauses.append(f"lo screener direzionale assegna {x.get('score','—')}/100, con momentum {float(x.get('roc5',0)):+.1f}% a 5 sedute e volumi {float(x.get('volume_ratio',0)):.1f}× la media")
        elif source=="trend":
            if x.get("data_source")=="Stooq EOD":
                clauses.append(f"lo storico giornaliero Stooq colloca il prezzo {float(x.get('distance',0)):+.1f}% dalla trendline; feed intraday Yahoo assente, quindi il setup resta EOD e non è un breakout live")
            else:
                clauses.append(f"il quadro trendline ({x.get('tier','setup')}) mantiene il prezzo {float(x.get('distance',0)):+.1f}% dal livello strutturale, con conferme 1h/5m")
        elif source=="breakout":
            clauses.append(f"la rottura intraday è stata rilevata e il prezzo resta oltre il livello {float(x.get('level',0)):.3f}")
        elif source=="candle":
            names=[v.get("name","pattern") for v in x.get("patterns",{}).values()]
            clauses.append("le candele multi-timeframe mostrano "+", ".join(dict.fromkeys(names[:3]))+" con concordanza breve/lunga")
    intro=("La tesi rialzista prende forma" if long else "La tesi ribassista prende forma")
    narrative=intro+" perché "+("; inoltre ".join(clauses) if clauses else "i segnali tecnici disponibili si allineano")+"."
    if a.get("conflicts"):
        narrative+=" Attenzione: conferme contrarie rilevate da "+", ".join(a["conflicts"])+". Il punteggio è stato ridotto e il consenso non è unanime."
    deep=a.get("deep_analysis")
    if deep and deep.get("note"):
        narrative+=" Verifica finale approfondita: "+deep["note"]
    ic=a.get("indicator_confirmation")
    if ic and ic.get("available"):
        ia=int(ic.get("adjustment",0))
        if ia:
            narrative+=f" Conferma Ichimoku/Bollinger: {ic.get('note','')}; aggiustamento prudente {ia:+d} punti (massimo ±5), non conteggiato come nuova famiglia indipendente."
        else:
            narrative+=f" Lettura Ichimoku/Bollinger neutra o mista: {ic.get('note','')} Non modifica il consenso degli scanner."
    if a.get("context_note"):
        adjustment=float(a.get("context_adjustment",0) or 0)
        impact=("rafforza marginalmente" if adjustment>=1.5 else "indebolisce marginalmente" if adjustment<=-1.5 else "non modifica in modo significativo")
        narrative+=f" Controllo intermarket: {a['context_note']}; questo {impact} la tesi {side} (overlay {adjustment:+.1f}, limitato e non autonomo)."
    vc=a.get("volume_confirmation")
    if vc and vc.get("available"):
        va=int(vc.get("adjustment",0))
        narrative+=f" Volume Profile/VWAP intraday: {vc.get('note','')}; contributo complessivo Ichimoku/Bands + VWAP/Profile limitato a {int(a.get('overlay_adjustment',0)):+d} punti e non conteggiato come famiglia indipendente."
    elif vc:
        narrative+=f" Volume Profile/VWAP non applicato: {vc.get('note','feed intraday non disponibile')}. Nessuna penalità automatica."
    narrative+=f" Il riferimento è {l['price']:.3f}; la tesi perde validità oltre {l['stop']:.3f}. Il target {l['target']:.3f} deriva da {l['kind']}, con orizzonte indicativo di {l['eta']} sedute e R/R {l['rr']:.2f}. È uno scenario da verificare su chiusura/retest, non una promessa."
    return narrative

def _chart(items,path,classic_items=()):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    import pandas as pd
    import numpy as np
    from matplotlib.lines import Line2D
    fig,axes=plt.subplots(5,2,figsize=(17,22),sharex=False)
    fig.subplots_adjust(bottom=.082,top=.77)
    handles=[Line2D([0],[0],label="Prezzo storico"),Line2D([0],[0],linestyle="--",label="Traiettoria ipotetica"),
             Line2D([0],[0],linestyle="-.",label="Target condizionale"),Line2D([0],[0],linestyle=":",label="Invalidazione")]
    panels=[("verified",a,l) for a,l in items[:10]]
    for candidate in classic_items:
        if len(panels)>=10: break
        panels.append(("classic",candidate,None))
    for index,ax in enumerate(axes.flat):
        if index>=len(panels):
            ax.axis("off")
            continue
        kind,a,l=panels[index]
        if kind=="classic":
            ax.axis("off")
            ax.text(.5,.76,"CLASSIFICA CLASSICA",ha="center",va="center",fontsize=13,weight="bold")
            ax.text(.5,.57,f"{a['symbol']} · {a['side']}",ha="center",va="center",fontsize=17,weight="bold")
            ax.text(.5,.39,f"Score scanner {a['score']:.0f}/100",ha="center",va="center",fontsize=11)
            ax.text(.5,.23,"NON CONFERMATO · SOLO RIFERIMENTO GRAFICO",ha="center",va="center",fontsize=8,weight="bold")
            ax.barh([0],[a["score"]],height=.22)
            ax.set_xlim(0,100)
            ax.set_ylim(-.5,.5)
            continue
        f=l["frame"].tail(45).copy();idx=pd.DatetimeIndex(f.index)
        if idx.tz is not None:idx=idx.tz_localize(None)
        ax.plot(idx,f.Close,label="Prezzo storico",linewidth=1.6)
        last=idx[-1];future=pd.bdate_range(last,periods=l["eta"]+1)[1:]
        if len(future):
            # A smooth, transparent scenario line from current close to conditional target.
            x=[last]+list(future);y=np.linspace(l["price"],l["target"],len(x))
            ax.plot(x,y,"--",linewidth=1.8,label=f"Proiezione {l['kind']}")
            ax.scatter([future[-1]],[l["target"]],marker="*",s=90,label="Punto finale")
            ax.annotate(f"TARGET {l['target']:.3f}\n{future[-1]:%d/%m} · ~{l['eta']} sedute",(future[-1],l["target"]),xytext=(-8,12),textcoords="offset points",ha="right",fontsize=8,weight="bold")
        ax.axhline(l["target"],linestyle="-.",linewidth=1.2,label="Livello target finale")
        ax.axhline(l["stop"],linestyle=":",linewidth=1.2,label=f"Invalidazione €{l['stop']:.2f}")
        ax.axhline(l["price"],linewidth=.9,alpha=.7,label=f"Riferimento €{l['price']:.2f}")
        vp=a.get("volume_confirmation",{})
        if vp.get("available"):
            # These are current intraday reference levels, shown explicitly as
            # such on the daily chart; they are not historical daily levels.
            ax.axhline(vp["vwap"],color="#32c5ff",linestyle="--",linewidth=1.0,
                       label=f"VWAP intraday {vp['vwap']:.2f}")
            ax.axhline(vp["poc"],color="#f5c451",linestyle="-.",linewidth=1.0,
                       label=f"POC profilo {vp['poc']:.2f}")
            ax.axhspan(vp["val"],vp["vah"],color="#f5c451",alpha=.06,label="Area volume 70% (intraday)")
        ax.set_title(f"{a['symbol']} · {a['side']} · ranking {a['score']}/100 | {l['kind']}",fontsize=10)
        ax.set_ylabel("Prezzo");ax.grid(alpha=.23);ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m"))
        ax.tick_params(axis="x",labelsize=8)
    if items:
        fig.legend(handles=handles,loc="center",bbox_to_anchor=(.585,.79,.40,.17),mode="expand",ncol=2,fontsize=7.5,frameon=False)
    add_project_logo(fig,"TOP TEN  |  SETUP VERIFICATI + CLASSIFICA NON CONFERMATA")
    fig.tight_layout(rect=[0,.01,1,.77]);fig.savefig(path,dpi=145,facecolor="white");plt.close(fig)

def _collect_top_context():
    """Reuse /contesto sources for TOP without duplicating sector context."""
    context = None
    sections = []

    def cross_asset():
        return collect_context(), format_context

    def geopolitical():
        from geopolitical_context import collect_geopolitical_context, format_geopolitical_context
        return collect_geopolitical_context(12, 5), format_geopolitical_context

    def news():
        from market_news_context import collect_news_sources_context, format_news_sources_context
        return collect_news_sources_context(10), format_news_sources_context

    jobs = [("cross-asset", cross_asset), ("ISPI", geopolitical),
            ("fonti macro/news", news)]
    # Context lookups are sequential: TOP already has a bounded scanner pool.
    for name, fn in jobs:
        try:
            data, formatter = fn()
            section = formatter(data)
            if name == "cross-asset":
                context = data
                # format_context already includes sector implications; keep one copy.
                section = (
                    f"🌍 Regime cross-asset: {context['bias']} "
                    f"({context['score']}/100).\n"
                    + section
                    + "\nOverlay TOP: benchmark cross-asset/settoriale "
                      "limitato; non può salvare una tesi invalidata."
                )
            sections.append(section)
        except Exception as exc:
            logging.warning("TOP context source %s unavailable: %s", name, type(exc).__name__)
            # Feed assente: dettaglio diagnostico nei log, non contenuto per l’utente.
            continue
    return context, "\n\n".join(section for section in sections if section)
def _reserve_indicator_candidates(records, context=None):
    """Strict Cloud+Bands rescue: strong aligned state, fresh feed, no independent vote inflation."""
    by={}
    for source,x in records:
        if source not in ("direction","trend","breakout","candle"): continue
        symbol=str(x.get("symbol") or x.get("ticker") or "").upper()
        side=str(x.get("side") or x.get("direction") or x.get("trend") or "").upper()
        if symbol and side in ("LONG","SHORT"):
            by.setdefault((symbol,side),[]).append((source,x))
    out=[]
    for (symbol,side),ev in by.items():
        if len({s for s,_ in ev})<1: continue
        if not any(_has_aligned_1h(source,item,side) for source,item in ev):
            continue
        try:
            ic=indicator_confirmation(symbol,side)
            age=float(ic.get("age_min",1e9))
            state=ic.get("cloud_state")
            cloud_ok=(state=="above" if side=="LONG" else state=="below")
            tk=float(ic.get("tenkan",0));kj=float(ic.get("kijun",0))
            line_ok=(tk>kj if side=="LONG" else tk<kj)
            band_ok=not bool(ic.get("squeeze")) and ((side=="LONG" and state=="above") or (side=="SHORT" and state=="below"))
            # Require genuinely strong Ichimoku alignment and a directional band regime.
            if not ic.get("available") or age>180 or int(ic.get("adjustment",0))<4 or not (cloud_ok and line_ok and band_ok): continue
            price=float(ic.get("price",0))
            if price<=0: continue
            scores=[]
            for s,x in ev:
                try:scores.append(float(x.get("score",x.get("ranking",55))))
                except (TypeError,ValueError):pass
            score=min(88,max(78,int(round((sum(scores)/len(scores) if scores else 65)+8))))
            candidate={"symbol":symbol,"side":side,"score":score,"families":{"cloud_bands_reserve"},
                      "sources":{s:x for s,x in ev},"evidence":ev,"conflicts":[],"price":price,
                      "exceptional_indicator":True,"indicator_confirmation":ic}
            out.append(candidate)
        except Exception as exc:
            logging.info("TOP Cloud+Bands reserve skipped %s: %s",symbol,type(exc).__name__)
    return sorted(out,key=lambda x:(-x["score"],x["symbol"]))


def _reserve_candle_candidates(records):
    """Very selective pattern-only rescue when regular TOP has no valid entries."""
    out=[]
    for source,x in records:
        if source!="candle": continue
        symbol=str(x.get("symbol") or x.get("ticker") or "").upper()
        side=str(x.get("side") or "").upper()
        patterns=x.get("patterns") or {}
        if not symbol or side not in ("LONG","SHORT") or not patterns or x.get("opp") or x.get("conflicts"): continue
        try:
            score=float(x.get("score",0));price=float(x.get("price",0))
            ages=[float(p.get("age_min",1e9)) for p in patterns.values()]
            frames={str(tf).lower() for tf in patterns}
            strong_htf=any(str(tf).lower() in ("4h","60m","1h") and int(p.get("strength",0))>=2 for tf,p in patterns.items())
            agrees={str(tf).lower() for tf in (x.get("agree") or [])}
            confirm_ltf="1h" in agrees
            if x.get("opp"): continue
            if not (agrees & {"4h","60m","1h"}) or not (agrees & {"1h","5m","1m"}): continue
            if score<78 or price<=0 or not strong_htf or not confirm_ltf or not ages or max(ages)>60: continue
            out.append({"symbol":symbol,"side":side,"score":min(88,int(score)),"families":{"candle_reserve"},
                        "sources":{"candle":x},"evidence":[("candle",x,side)],"conflicts":[],"price":price,
                        "exceptional_candle":True})
        except (TypeError,ValueError): continue
    return sorted(out,key=lambda x:(-x["score"],x["symbol"]))





def _potential_candidates(records, max_results=10):
    """Reuse scanner snapshots: one family plus an explicit aligned closed 1h read."""
    grouped = {}
    directions = {}
    for source, item in records:
        if source not in ("direction", "candle"):
            continue
        symbol = str(item.get("symbol") or item.get("ticker") or "").upper()
        side = str(item.get("side") or "").upper()
        if not symbol or side not in ("LONG", "SHORT"):
            continue
        directions.setdefault(symbol, set()).add(side)
        has_1h = False
        if source == "direction":
            sign = 1 if side == "LONG" else -1
            try:
                aligned = int(item.get("intraday_alignment", 0) or 0) == sign
            except (TypeError, ValueError):
                aligned = False
            if not aligned:
                continue
            for detail in item.get("intraday_detail") or []:
                token = str(detail).split(" ", 1)[0]
                if token.startswith("1h:"):
                    try:
                        has_1h = int(token.split(":", 1)[1]) == sign
                    except (TypeError, ValueError):
                        has_1h = False
                    break
        else:
            has_1h = _has_aligned_1h(source,item,side)
            patterns = item.get("patterns") or {}
            pattern_1h = next((v for k,v in patterns.items() if str(k).lower()=="1h"),None)
            if has_1h and pattern_1h:
                try:
                    has_1h = (str(pattern_1h.get("side","")).upper()==side
                               and float(pattern_1h.get("age_min",1e9))<=50)
                except (TypeError,ValueError):
                    has_1h=False
        if not has_1h:
            continue
        try:
            price = float(item.get("price", 0) or 0)
            score = float(item.get("score", item.get("evidence_score", 50)) or 50)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        grouped.setdefault((symbol, side), []).append((source, item, price, score))

    out = []
    for (symbol, side), rows in grouped.items():
        # A symbol with live 1h evidence on both sides is ambiguous, not a fallback.
        if len(directions.get(symbol, ())) != 1:
            continue
        source, item, price, score = max(rows, key=lambda row: row[3])
        out.append({
            "symbol": symbol, "side": side, "price": price,
            "score": min(79, max(0, int(round(score)))),
            "families": {source}, "independent_confirmations": 1,
            "sources": {source: item}, "evidence": [(source, item, side)],
            "conflicts": [], "potential_label": "IN OSSERVAZIONE · conferma 1h, consenso multi-scanner insufficiente",
            "selection_note": "Una sola famiglia scanner; conferma 1h coerente. Non è un setup operativo confermato.",
        })
    return sorted(out, key=lambda x: (-x["score"], x["symbol"]))[:max(0, int(max_results))]


def _potential_levels(candidate):
    """Use only the source's existing stop/target; do not make another market-data request."""
    side = candidate["side"]
    item = candidate["sources"].get("direction") or candidate["sources"].get("candle") or {}
    try:
        price = float(candidate["price"])
        stop = float(item.get("stop", 0) or 0)
        target = float(item.get("target2", item.get("target", 0)) or 0)
    except (TypeError, ValueError):
        return None
    if price <= 0 or stop <= 0 or target <= 0:
        return None
    if side == "LONG" and not (stop < price < target):
        return None
    if side == "SHORT" and not (target < price < stop):
        return None
    risk = abs(price - stop)
    reward = abs(target - price)
    rr = reward / risk if risk else 0
    if rr < 1.5:
        return None
    return {
        "price": price, "target": target, "stop": stop, "eta": 1,
        "kind": "livelli già calcolati dallo scanner · da riconfermare",
        "rr": rr, "frame": None, "source_validated": False,
    }


def _weak_watchlist(records, exclude_symbols=(), limit=5):
    """Show incomplete evidence separately; never promote it into the TOP 10."""
    excluded = {str(x).upper() for x in exclude_symbols}
    best = {}
    for source, item in records:
        if source not in ("direction", "candle"):
            continue
        symbol = str(item.get("symbol") or item.get("ticker") or "").upper()
        side = str(item.get("side") or "").upper()
        if not symbol or side not in ("LONG", "SHORT") or symbol in excluded:
            continue
        try:
            score = float(item.get("score", item.get("evidence_score", 0)) or 0)
        except (TypeError, ValueError):
            score = 0
        if source == "direction":
            details = [str(x) for x in (item.get("intraday_detail") or [])]
            try:
                aligned = int(item.get("intraday_alignment", 0) or 0) == (1 if side == "LONG" else -1)
            except (TypeError, ValueError):
                aligned = False
            has_1h = any(x.startswith("1h:") for x in details)
            if has_1h and aligned:
                continue
            reason = "1h assente o non allineato"
        else:
            agrees = {str(x).lower() for x in (item.get("agree") or [])}
            if "1h" in agrees:
                continue
            reason = "conferma 1h non documentata"
        current = best.get(symbol)
        row = {"symbol": symbol, "side": side, "score": score, "reason": reason}
        if current is None or score > current["score"]:
            best[symbol] = row
    return sorted(best.values(), key=lambda x: (x["score"], x["symbol"]))[:max(0, int(limit))]

def _classic_candidates(records, exclude_symbols=(), limit=10):
    """Visual-only fallback from the classic directional ranking; never an operational vote."""
    excluded={str(value).upper() for value in exclude_symbols}
    by_symbol={}
    for source,item in records:
        if source!="direction": continue
        symbol=str(item.get("symbol") or item.get("ticker") or "").upper()
        side=str(item.get("side") or "").upper()
        if not symbol or symbol in excluded or side not in ("LONG","SHORT"): continue
        try:
            score=float(item.get("score",0) or 0)
            price=float(item.get("price",0) or 0)
        except (TypeError,ValueError):
            continue
        if price<=0: continue
        sides=by_symbol.setdefault(symbol,{})
        sides[side]={"symbol":symbol,"side":side,"score":score,"price":price}
    candidates=[]
    for symbol,sides in by_symbol.items():
        # Opposing classic LONG/SHORT readings are ambiguous and stay out.
        if len(sides)!=1: continue
        candidates.append(next(iter(sides.values())))
    return sorted(candidates,key=lambda row:(-row["score"],row["symbol"]))[:max(0,int(limit))]


def _deep_review(candidate):
    """Run the expensive multi-timeframe review only after central selection."""
    try:
        from technical_analysis import analyze
        report,_=analyze(candidate["symbol"])
        stats=report.get("stats",{})
        order=("Weekly","Daily","4H","1H","1h","5m","1m")
        frames={tf:stats.get(tf,{}) for tf in order}
        valid=int(report.get("valid",0) or 0)
        final_side=str(report.get("side","NO TRADE")).upper()
        chosen=str(candidate.get("side","")).upper()
        if final_side==chosen and valid>=6:
            status="CONFERMA MULTI-TF PIENA"
        elif final_side in ("LONG","SHORT") and final_side!=chosen:
            status="CONFLITTO MULTI-TF"
            candidate.setdefault("conflicts",[]).append("analisi finale multi-timeframe contraria")
        elif valid>=6:
            status="TIMEFRAME DISCORDANTI (6/6)"
        else:
            status=f"CONFERMA PARZIALE ({valid}/6)"
        daily=frames.get("Daily",{})
        tf_text=" | ".join(f"{tf}: {data.get('direction','n/d')}" for tf,data in frames.items())
        note=(f"{status}: {tf_text}. Qualità dati {report.get('quality','parziale')}; "
              f"RSI Daily {float(daily.get('rsi',0)):.1f}" if isinstance(daily.get("rsi"),(int,float))
              else f"{status}: {tf_text}. Qualità dati {report.get('quality','parziale')}; RSI Daily n/d")
        missing=report.get("missing") or []
        if missing:
            note+=f"; timeframe mancanti: {', '.join(missing)}"
        consob=report.get("consob_pnc") or {}
        if consob.get("available"):
            note+="; verifica PNC CONSOB disponibile"
        candidate["deep_analysis"]={
            "side":final_side,"status":status,"valid":valid,"quality":report.get("quality"),
            "eligible":bool(final_side==chosen and valid>=6),
            "missing":missing,"timeframes":{tf:data.get("direction") for tf,data in frames.items()},
            "daily_rsi":daily.get("rsi"),"daily_macd_hist":daily.get("macd_hist"),
            "daily_volume_ratio":daily.get("volume_ratio"),
            "consob_pnc_available":bool(consob.get("available")),
            "note":note,
        }
    except Exception as exc:
        candidate["deep_analysis"]={"status":"NON DISPONIBILE","eligible":False,
            "note":f"Analisi finale multi-timeframe non disponibile ({type(exc).__name__}); nessuna conferma aggiunta."}
    return candidate

def run_top():
    # One shared scanner pass and one bounded context pass; no second scan for fallback.
    with ThreadPoolExecutor(max_workers=2,thread_name_prefix="top-main") as pool:
        scan_future=pool.submit(_collect)
        context_future=pool.submit(_collect_top_context)
        records=scan_future.result()
        context,context_text=context_future.result()
    merged=_merge(records,context)

    def indicator_overlay(a):
        try:
            ic=indicator_confirmation(a["symbol"],a["side"])
        except Exception as exc:
            logging.info("TOP Ichimoku/Bands context skipped %s: %s",a["symbol"],type(exc).__name__)
            ic={"available":False,"adjustment":0,"note":"indicator feed non disponibile"}
        try:
            from volume_profile_vwap import confirmation
            vp=confirmation(a["symbol"],a["side"])
        except Exception as exc:
            logging.info("TOP VWAP/Profile context skipped %s: %s",a["symbol"],type(exc).__name__)
            vp={"available":False,"adjustment":0,"note":"feed intraday non disponibile"}
        return a,ic,vp

    with ThreadPoolExecutor(max_workers=2,thread_name_prefix="top-indicators") as pool:
        for a,ic,vp in pool.map(indicator_overlay,merged[:15]):
            a["indicator_confirmation"]=ic
            a["volume_confirmation"]=vp
            raw=(int(ic.get("adjustment",0)) if ic.get("available") else 0)+(int(vp.get("adjustment",0)) if vp.get("available") else 0)
            combined=max(-6,min(6,raw))
            a["overlay_adjustment"]=combined
            if ic.get("available") or vp.get("available"):
                a["score"]=max(0,min(99,a["score"]+combined))
    merged.sort(key=lambda x:(-x["score"],-len(x["families"]),x["symbol"]))

    # MRC shadow uses only candidates already collected by TOP.
    # No Daily/FRATTAB/archive reader, network fetch, or persistence is invoked.
    try:
        from mrc_top import reconcile as mrc_reconcile
        mrc_shadow = mrc_reconcile(merged, limit=10)
        logging.info(
            "MRC shadow ready: input=%d shortlist=%d",
            mrc_shadow["input_count"],
            len(mrc_shadow["shortlist"]),
        )
    except Exception as exc:
        logging.warning("MRC shadow unavailable: %s", type(exc).__name__)

    ranked=[]
    def resolve_levels(a):
        try:
            levels=_levels(a)
            return (a,levels) if levels else None
        except Exception as exc:
            logging.info("TOP levels skipped %s: %s",a["symbol"],type(exc).__name__)
            return None
    # Limit expensive daily history checks and retained OHLCV frames to 30 candidates.
    with ThreadPoolExecutor(max_workers=2,thread_name_prefix="top-levels") as pool:
        for item in pool.map(resolve_levels,merged[:30]):
            if item:
                ranked.append(item)
    validated=list(ranked)
    ranked=ranked[:10]

    # Potential fallback is assembled after final review, so rejected multi-family
    # candidates cannot silently occupy a confirmed slot or re-enter as observations.
    potential_ranked=[]

    def persist_registry(selected):
        try:
            from top_registry import record_top_cycle
            record_top_cycle(records,merged,validated,selected,context)
        except Exception as exc:
            logging.error("TOP persistent registry unavailable: %s",type(exc).__name__)

    # Keep the existing exceptional reserves, but only if neither ordinary nor 1h fallback found a candidate.
    if not ranked and not potential_ranked:
        reserve=[]
        reserve.extend(_reserve_candle_candidates(records))
        reserve.extend(_reserve_indicator_candidates(records,context))
        reserve.sort(key=lambda x:(-x["score"],x["symbol"]))
        seen=set()
        for a in reserve:
            if a["symbol"] in seen:
                continue
            seen.add(a["symbol"])
            try:
                levels=_levels(a)
                if not levels or float(levels.get("rr",0))<1.5:
                    continue
                a["reserve_label"]="🕯️ Pattern candlestick eccezionale" if a.get("exceptional_candle") else "☁️ Cloud + Bands convergenti"
                ranked.append((a,levels))
                validated.append((a,levels))
                if len(ranked)>=5:
                    break
            except Exception as exc:
                logging.info("TOP reserve levels skipped %s: %s",a["symbol"],type(exc).__name__)

    if not ranked and not potential_ranked:
        persist_registry(ranked)
        weak=_weak_watchlist(records)
        lines=["🏆 TOP TEN — NESSUN SETUP OPERATIVO VALIDO"]
        if weak:
            lines += ["","DEBOLI / INCOMPLETI — solo osservazione, esclusi dalla Top 10:"]
            lines.extend(f"• {x['symbol']} {x['side']} · {x['score']:.0f}/100 · {x['reason']}" for x in weak)
        if context_text:
            lines += ["","Contesto: "+" ".join(context_text.split())[:500]]
        return "\n".join(lines),None

    # Every candidate labelled as a confirmed setup must pass the final six-timeframe gate.
    review_targets=[a for a,_ in ranked if not a.get("reserve_label")]
    with ThreadPoolExecutor(max_workers=2,thread_name_prefix="top-final-review") as pool:
        list(pool.map(_deep_review,review_targets))

    review_rejected=[]
    reviewed_ranked=[]
    for a,l in ranked:
        if a.get("reserve_label") or (a.get("deep_analysis") or {}).get("eligible") is True:
            reviewed_ranked.append((a,l))
        else:
            review_rejected.append((a,l))
    ranked=reviewed_ranked
    rejected_symbols={a["symbol"] for a,_ in review_rejected}
    confirmed_symbols={a["symbol"] for a,_ in ranked}

    # Fill open slots only with distinct one-family candidates carrying explicit aligned 1h evidence.
    if len(ranked)<10:
        excluded_symbols=confirmed_symbols | rejected_symbols
        for a in _potential_candidates(records,30):
            if a["symbol"] in excluded_symbols:
                continue
            levels=_potential_levels(a)
            if levels:
                potential_ranked.append((a,levels))
                excluded_symbols.add(a["symbol"])
                if len(ranked)+len(potential_ranked)>=10:
                    break

    persist_registry(ranked)

    if not ranked and not potential_ranked:
        weak=_weak_watchlist(records,exclude_symbols=confirmed_symbols | rejected_symbols)
        lines=["🏆 TOP TEN — NESSUN SETUP OPERATIVO VALIDO"]
        if review_rejected:
            lines += ["","🔴 ESCLUSI DOPO REVISIONE MULTI-TF — nessun livello operativo:"]
            lines.extend(f"• {a['symbol']} {a['side']} · {(a.get('deep_analysis') or {}).get('status','NON CONFERMATO')} · {((a.get('deep_analysis') or {}).get('note','')[:220])}" for a,_ in review_rejected)
        if weak:
            lines += ["","DEBOLI / INCOMPLETI — solo osservazione, esclusi dalla Top 10:"]
            lines.extend(f"• {x['symbol']} {x['side']} · {x['score']:.0f}/100 · {x['reason']}" for x in weak)
        if context_text:
            lines += ["","Contesto: "+" ".join(context_text.split())[:500]]
        return "\n".join(lines),None

    lines=[
        "🏆 TOP TEN — CANDIDATI ORDINATI DAL PIÙ DEBOLE AL PIÙ FORTE",
        "Score 0–99 = qualità euristica, non probabilità. 1h è il timeframe minimo per la selezione; 1m non genera segnali.",
    ]
    if context_text:
        compact=" ".join(context_text.split())
        if compact:
            lines += ["","🌐 Contesto sintetico: "+compact[:700]+("…" if len(compact)>700 else "")]

    weak=_weak_watchlist(records,exclude_symbols=confirmed_symbols | rejected_symbols)
    if weak:
        lines += ["","DEBOLI / INCOMPLETI — fuori dalla Top 10, nessun livello operativo:"]
        lines.extend(f"• {x['symbol']} {x['side']} · {x['score']:.0f}/100 · {x['reason']}" for x in weak)

    if review_rejected:
        lines += ["","🔴 ESCLUSI DOPO REVISIONE MULTI-TF — nessun livello operativo:"]
        lines.extend(f"• {a['symbol']} {a['side']} · {(a.get('deep_analysis') or {}).get('status','NON CONFERMATO')} · {((a.get('deep_analysis') or {}).get('note','')[:220])}" for a,_ in review_rejected)

    number=1
    if potential_ranked:
        lines += ["","🟡 OPPORTUNITÀ IN OSSERVAZIONE — una sola famiglia, 1h allineato; non sono setup confermati."]
        for a,l in sorted(potential_ranked,key=lambda pair:(pair[0]["score"],pair[0]["symbol"])):
            source=a["sources"].get("direction") or a["sources"].get("candle") or {}
            detail=" · ".join(source.get("intraday_detail",[]) or a.get("selection_note","").split(";"))
            lines += [
                f"{number}. {a['symbol']} · {a['side']} · {a['score']}/99 · 1 famiglia",
                f"Prezzo {l['price']:.3f} | target {l['target']:.3f} | stop {l['stop']:.3f} | R/R {l['rr']:.2f}",
                "Livelli ereditati dallo scanner, non riverificati su storico daily. "+str(detail)[:220],
            ]
            number+=1

    reserve_display=sorted([(a,l) for a,l in ranked if a.get("reserve_label")],
                            key=lambda pair:(pair[0]["score"],pair[0]["symbol"]))
    if reserve_display:
        lines += ["","🟠 CANDIDATI ECCEZIONALI — non equivalgono a consenso multi-scanner."]
        for a,l in reserve_display:
            lines += [
                f"{number}. {a['symbol']} · {a['side']} · {a['score']}/99 · {a['reserve_label']}",
                f"Prezzo {l['price']:.3f} | target {l['target']:.3f} | stop {l['stop']:.3f} | R/R {l['rr']:.2f}",
            ]
            number+=1

    confirmed_display=sorted([(a,l) for a,l in ranked if not a.get("reserve_label")],
                             key=lambda pair:(pair[0]["score"],pair[0]["symbol"]))
    if confirmed_display:
        lines += ["","🟢 SETUP CON CONFERME — almeno due famiglie indipendenti e livelli verificati."]
        for a,l in confirmed_display:
            families=", ".join(sorted(a.get("families",set())))
            lines += [
                f"{number}. {a['symbol']} · {a['side']} · {a['score']}/99",
                f"Prezzo {l['price']:.3f} | target {l['target']:.3f} (~{l['eta']} sedute) | stop/invalidation {l['stop']:.3f} | R/R {l['rr']:.2f}",
                f"Target: {l['kind']} | famiglie: {families}",
                _story(a,l),
            ]
            number+=1

    # One 10-slot PNG: verified price scenarios first, then classic ranking cards.
    # Classic cards carry no projected levels and are explicitly marked non-confirmed.
    path="/tmp/simulazionario_top_ten.png"
    chart_items=[(a,l) for a,l in ranked if l.get("frame") is not None]
    used_symbols={a["symbol"] for a,_ in ranked}
    used_symbols.update(a["symbol"] for a,_ in potential_ranked)
    classic_chart_items=_classic_candidates(records,exclude_symbols=used_symbols,
                                             limit=max(0,10-len(chart_items)))
    if chart_items or classic_chart_items:
        try:
            _chart(chart_items,path,classic_items=classic_chart_items)
            if classic_chart_items:
                lines.append(f"Grafico: {len(chart_items)} pannelli con storico/livelli verificati; "
                             f"{len(classic_chart_items)} pannelli di classifica classica NON confermati, "
                             "senza target o stop operativi.")
        except Exception:
            logging.exception("TOP chart generation")
            path=None
            lines.append("Grafico non generato in questo ciclo: feed/storico o libreria grafica non disponibili.")
    else:
        path=None
    return "\n".join(lines),path
