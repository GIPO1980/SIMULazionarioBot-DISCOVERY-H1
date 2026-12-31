"""Cross-asset market context: indices, futures, commodities, rates, FX and sector ETFs.
Yahoo Finance is a best-effort indicative feed; this module never treats stale bars as live.
"""
from __future__ import annotations
import market_data_hub
from datetime import datetime, timezone
import logging
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
import yfinance as yf
from bnp_market_data import collect_bnp_snapshot

BNP_URL="https://investimenti.bnpparibas.it/tempo-reale/indici-borsa/"
UNIVERSE={
 "Asia":[("Nikkei 225","^N225"),("Hang Seng","^HSI"),("Shanghai Composite","000001.SS"),("Kospi","^KS11")],
 "Europa":[("FTSE MIB","FTMIB.MI"),("FTSE Italia Mid Cap","ITMC"),("DAX","^GDAXI"),("Euro Stoxx 50","^STOXX50E"),("CAC 40","^FCHI"),("FTSE 100","^FTSE")],
 "USA e futures":[("S&P 500","^GSPC"),("Nasdaq 100","^NDX"),("Dow Jones","^DJI"),("S&P future","ES=F"),("Nasdaq future","NQ=F")],
 "Materie prime":[("WTI","CL=F"),("Brent","BZ=F"),("Gas naturale","NG=F"),("Rame","HG=F"),("Oro","GC=F"),("Argento","SI=F")],
 "Tassi e valute":[("Treasury 10Y yield","^TNX"),("Dollaro index","DX-Y.NYB"),("EUR/USD","EURUSD=X")],
 "Settori USA":[("Tecnologia","XLK"),("Semiconduttori","SMH"),("Industriali","XLI"),("Energia","XLE"),("Finanziari","XLF")],
 "Banche europee":[("BNP Paribas","BNP.PA"),("Intesa Sanpaolo","ISP.MI"),("UniCredit","UCG.MI"),("Santander","SAN.MC"),("Deutsche Bank","DBK.DE")]
}
SECTOR_MAP={
 "technology":{"Nasdaq 100","Tecnologia","Semiconduttori"},
 "semiconductor":{"Nasdaq 100","Tecnologia","Semiconduttori"},
 "industrial":{"DAX","FTSE MIB","Industriali","Rame","WTI","Brent"},
 "energy":{"WTI","Brent","Gas naturale","Energia"},
 "financial":{"Finanziari","Treasury 10Y yield","DAX","FTSE MIB"},
 "default":{"S&P 500","Nasdaq 100","DAX","FTSE MIB","Euro Stoxx 50"}
}

def _change(symbol,timeout=12):
    try:
        f=market_data_hub.history(symbol,period="5d",interval="1h",auto_adjust=True,timeout=timeout)
        if f is not None and len(f)>=3:
            f=f.dropna(subset=["Close"])
            if len(f)>=3:
                ts=pd.Timestamp(f.index[-1]);ts=ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
                age=(datetime.now(timezone.utc)-ts.to_pydatetime()).total_seconds()/60
                if age < -10 or age>24*60:return None
                close=f.Close.astype(float)
                short=float((close.iloc[-1]/close.iloc[max(0,len(close)-5)]-1)*100)
                day=float((close.iloc[-1]/close.iloc[0]-1)*100) if len(close)>=5 else short
                return {"symbol":symbol,"change":day,"short":short,"stamp":ts.strftime("%Y-%m-%d %H:%M UTC"),"age_min":max(0,int(age)),"source":"Yahoo intraday"}
    except Exception as e:
        logging.debug("context Yahoo %s: %s",symbol,type(e).__name__)
    # Stooq contributes daily context only. No daily bar is represented as a 1h move.
    try:
        from market_data_fallback import daily_fallback
        d=daily_fallback(symbol,min_rows=3)
        if d is not None and len(d)>=3:
            close=d.Close.astype(float)
            day=float((close.iloc[-1]/close.iloc[-2]-1)*100)
            stamp=pd.Timestamp(d.index[-1]).strftime("%Y-%m-%d")
            return {"symbol":symbol,"change":day,"short":None,"stamp":stamp+" (EOD)","age_min":None,"source":"Stooq EOD"}
    except Exception as e:
        logging.debug("context Stooq %s: %s",symbol,type(e).__name__)
    return None


# BNP pages are fetched afresh per scan; no cross-command quote cache.
BNP_PAGES={
 "Indici":"https://warrants.bnpparibas.com/ita/it/market-overview/indices/",
 "Materie prime":"https://warrants.bnpparibas.com/ita/it/market-overview/commodities/",
 "Tassi e valute":"https://warrants.bnpparibas.com/ita/it/market-overview/currencies/",
 "Overview":"https://warrants.bnpparibas.com/ita/it/market-overview/"
}
def collect_bnp_snapshot(timeout=14):
    """Best-effort public BNP snapshot. A fresh HTTP request per invocation; report source timestamps."""
    import requests, re, html
    from pandas import read_html
    snapshot={"provider":"BNP Paribas public indicative pages","fetched_at":datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),"items":{},"pages_ok":0,"errors":[]}
    aliases={"FTSE MIB":["FTSE MIB"],"DAX":["DAX"],"Euro Stoxx 50":["EURO STOXX 50"],"S&P 500":["S&P 500"],"Nasdaq 100":["NASDAQ 100"],"Dow Jones":["DOW JONES"],"Nikkei 225":["NIKKEI 225"],"Hang Seng":["HANG SENG"],"WTI":["WTI","PETROLIO WTI"],"Brent":["BRENT"],"Gas naturale":["NATURAL GAS","GAS NATURALE"],"Oro":["GOLD","ORO"],"Argento":["SILVER","ARGENTO"],"Rame":["COPPER","RAME"],"EUR/USD":["EUR/USD"],"EUR/JPY":["EUR/JPY"],"EUR/GBP":["EUR/GBP"],"EUR/CHF":["EUR/CHF"]}
    headers={"User-Agent":"Mozilla/5.0 (compatible; MarketContextBot/1.0)"}
    for page,url in BNP_PAGES.items():
        try:
            response=requests.get(url,headers=headers,timeout=timeout); response.raise_for_status()
            text=html.unescape(re.sub(r"<[^>]+>"," ",response.text)); text=re.sub(r"\\s+"," ",text)
            tables=[]
            try: tables=read_html(response.text)
            except Exception: pass
            lines=[re.sub(r"\\s+"," ",str(x)).strip() for x in text.split("######")]
            rawrows=[]
            for table in tables:
                for row in table.astype(str).values.tolist(): rawrows.append(" | ".join(row))
            rawrows += lines
            snapshot["pages_ok"]+=1
            for key,names in aliases.items():
                for row in rawrows:
                    upper=row.upper()
                    if not any(name in upper for name in names): continue
                    # Require an actual percentage field; do not mistake a product/strike price for a quote.
                    pct=re.search(r"([+-]?[0-9]+(?:[.,][0-9]+)?)\\s*%",row)
                    if not pct: continue
                    nums=re.findall(r"(?<![A-Z])(?:[0-9]{1,3}(?:[.,][0-9]{3})+|[0-9]+(?:[.,][0-9]+)?)(?![A-Z])",row)
                    if not nums: continue
                    # The page text typically lists latest value before its daily percentage.
                    price=nums[-1] if page=="Overview" else nums[0]
                    stamp=re.search(r"(?:[0-2]?[0-9]:[0-5][0-9](?::[0-5][0-9])?|[0-3]?[0-9]\\.[0-3]?[0-9]\\.20[0-9]{2}\\s+[0-2]?[0-9]:[0-5][0-9])",row)
                    snapshot["items"][key]={"page":page,"price_text":price,"change_pct":float(pct.group(1).replace(".","").replace(",",".") if pct.group(1).count(",")==1 and "." not in pct.group(1) else pct.group(1).replace(",",".")),"source_stamp":stamp.group(0) if stamp else "timestamp non individuato","url":url}
                    break
        except Exception as exc:
            snapshot["errors"].append(page+":"+type(exc).__name__)
    return snapshot

def collect_context():
    # Force a new BNP request on every invocation; Yahoo remains historical/technical reference.
    try:
        bnp=collect_bnp_snapshot()
    except Exception as exc:
        logging.warning("BNP live snapshot unavailable: %s",type(exc).__name__)
        bnp={"items":{},"fetched_at":datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),"pages_ok":0,"errors":["collector:"+type(exc).__name__]}
    data={group:{} for group in UNIVERSE}
    flat=[(group,name,symbol) for group,items in UNIVERSE.items() for name,symbol in items]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(lambda item:_change(item[2]),flat))
    for (group,name,symbol),v in zip(flat,results):
        data.setdefault(group,{})
        if v:data[group][name]=v
    # Borsa Italiana is the primary source for ITMC; BNP does not list this index.
    try:
        from italian_index_data import fetch_ftse_italia_mid_cap
        itmc = fetch_ftse_italia_mid_cap()
        if itmc and itmc.get("change_pct") is not None:
            data.setdefault("Europa", {})["FTSE Italia Mid Cap"] = {"symbol": "ITMC", "change": itmc["change_pct"], "short": None, "stamp": itmc.get("stamp", "Borsa Italiana · timestamp n/d"), "age_min": None, "source": "Borsa Italiana official index quote", "official_price": itmc.get("price"), "official_url": itmc.get("url")}
    except Exception as exc:
        logging.debug("Borsa ITMC quote unavailable: %s", type(exc).__name__)
    # BNP live indicative daily changes supersede Yahoo delayed daily context where matched.
    group_for={"FTSE MIB":"Europa","FTSE Italia Mid Cap":"Europa","DAX":"Europa","Euro Stoxx 50":"Europa","S&P 500":"USA e futures","Nasdaq 100":"USA e futures","Dow Jones":"USA e futures","Nikkei 225":"Asia","Hang Seng":"Asia","WTI":"Materie prime","Brent":"Materie prime","Gas naturale":"Materie prime","Oro":"Materie prime","Argento":"Materie prime","Rame":"Materie prime","EUR/USD":"Tassi e valute"}
    for name,quote in bnp.get("items",{}).items():
        group=group_for.get(name)
        if group and name in data.get(group,{}):
            data[group][name]["bnp_price"]=quote.get("price_text")
            data[group][name]["bnp_change_pct"]=quote.get("change_pct")
            data[group][name]["bnp_stamp"]=quote.get("source_stamp")
            data[group][name]["source"]="BNP indicative snapshot + Yahoo historical bars"
            # BNP publishes the daily percentage, not a rolling intraday return.
            # Keep the short-window value only when it genuinely came from intraday bars.
            data[group][name]["change"]=quote.get("change_pct",data[group][name]["change"])
            data[group][name]["source"]="BNP indicative daily + "+str(data[group][name].get("source","fallback"))
    # Macro breadth uses available equity indices only, excluding commodities/yields.
    names=["Nikkei 225","Hang Seng","Shanghai Composite","Kospi","FTSE MIB","FTSE Italia Mid Cap","DAX","Euro Stoxx 50","CAC 40","FTSE 100","S&P 500","Nasdaq 100","Dow Jones"]
    values=[data.get(g,{})[n]["change"] for g in ("Asia","Europa","USA e futures") for n in data.get(g,{}) if n in names and "change" in data[g][n]]
    score=50.0+(sum(1 if v>0 else -1 if v<0 else 0 for v in values)/max(1,len(values)))*35
    # Futures and the latest available sector/commodity cross-asset inputs are
    # modest modifiers; do not overstate causality or imply forecast certainty.
    fut=data["USA e futures"]
    if "Nasdaq future" in fut:score+=max(-5,min(5,fut["Nasdaq future"]["short"]*1.5))
    if "S&P future" in fut:score+=max(-4,min(4,fut["S&P future"]["short"]*1.2))
    score=max(0,min(100,score))
    bias="risk-on moderato" if score>=62 else "risk-off moderato" if score<=38 else "misto / selettivo"
    return {"groups":data,"score":round(score),"bias":bias,"asof":datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),"bnp":bnp}

def _fmt(v):
    pct = v.get("bnp_change_pct", v.get("change"))
    if pct is None:
        return "n/d"
    if v.get("bnp_change_pct") is not None:
        source = "BNP · variazione giornaliera"
    elif v.get("short") is None:
        source = "Stooq EOD · ultima seduta"
    else:
        source = "Yahoo · 5 sedute"
    return f"{float(pct):+.2f}% · {source}"


def format_context(c):
    lines=["🌍 CONTESTO CROSS-ASSET","Regime: "+c["bias"]+f" | score sintetico {c['score']}/100"]
    for group,items in c["groups"].items():
        valid=[(name,v) for name,v in items.items() if v.get("bnp_change_pct",v.get("change")) is not None]
        if not valid:continue
        lines.append("\n"+group+":")
        lines.extend("  • "+name+" "+_fmt(v) for name,v in valid)
    bnp=c.get("bnp",{})
    lines.append("\nBNP PARIBAS · snapshot: "+str(bnp.get("fetched_at","n/d"))+" · pagine "+str(bnp.get("pages_ok",0))+"/4")
    try:
        from sector_context import format_sector_implications
        lines.append("\n"+format_sector_implications(c))
    except Exception as exc:
        logging.debug("sector context unavailable: %s",type(exc).__name__)
        lines.append("\nSettori: lettura non disponibile in questo ciclo.")
    lines.append("Lettura condizionale, non causalità certa né previsione. Verificare sessione, timestamp e conferme del comparto.")
    return "\n".join(lines)

def ticker_overlay(symbol,context,side="LONG"):
    """Bounded sector/benchmark overlay; return follows candidate direction."""
    s=symbol.upper()
    if s.endswith(".MI"):sector={"FTSE MIB","DAX","Euro Stoxx 50"}
    elif s in {"NVDA","AMD","AVGO","MU","INTC","ASPI","LAES","QTEX","QCLS","AAPL","MSFT"}:sector={"Nasdaq 100","Tecnologia","Semiconduttori"}
    elif s in {"XOM","CVX","ENI.MI","TEN.MI"}:sector={"WTI","Brent","Energia"}
    elif s in {"CAT","GE","STM.MI"}:sector={"Industriali","Rame","DAX"}
    elif s in {"JPM","BAC","GS","ISP.MI","UCG.MI","BNP.PA","SAN.MC","DBK.DE"}:sector={"BNP Paribas","Intesa Sanpaolo","UniCredit","Santander","Deutsche Bank","Finanziari","Treasury 10Y yield","DAX"}
    else:sector={"S&P 500","Nasdaq 100"}
    flat={n:v for group in context["groups"].values() for n,v in group.items()}
    # Exclude the candidate's own quote from its peer-bank benchmark (no self-confirmation).
    peers=[]
    for n in sector:
        item=flat.get(n)
        if not item:continue
        if str(item.get("symbol","")).upper()==s:continue
        v=item.get("short") if item.get("short") is not None else item.get("change")
        if v is not None:peers.append(float(v))
    intraday_avg=sum(peers)/len(peers) if peers else None
    # BNP is a second, independently published daily snapshot. For Italian
    # equities, compare it with the live/short-window benchmark instead of
    # treating it as another technical scanner. Daily and intraday horizons
    # remain explicit and BNP contributes only a bounded confirmation.
    bnp_names=("FTSE MIB","DAX","Euro Stoxx 50") if s.endswith(".MI") else ()
    bnp_values=[]
    for name in bnp_names:
        item=flat.get(name,{})
        raw=item.get("bnp_change_pct")
        try:
            if raw is not None:bnp_values.append(float(raw))
        except (TypeError,ValueError):pass
    bnp_daily=sum(bnp_values)/len(bnp_values) if bnp_values else None
    if intraday_avg is None and bnp_daily is None:
        return 0, "benchmark settoriale e snapshot BNP non disponibili"
    # A matched BNP daily observation can nudge, never dominate, the faster
    # benchmark: 75% intraday/peer and 25% daily BNP, with total overlay capped.
    avg=(0.75*intraday_avg+0.25*bnp_daily if intraday_avg is not None and bnp_daily is not None
         else intraday_avg if intraday_avg is not None else bnp_daily)
    direction=1 if str(side).upper()=="LONG" else -1
    aligned=direction*avg
    adj=max(-6,min(6,aligned*1.25))
    stance="supporta" if aligned>0.15 else "contrasta" if aligned< -0.15 else "neutro"
    label="peer banche europee (ticker escluso)" if s in {"JPM","BAC","GS","ISP.MI","UCG.MI","BNP.PA","SAN.MC","DBK.DE"} else "benchmark/settore"
    bnp_note=(f"; BNP daily {bnp_daily:+.2f}% ({'conferma' if direction*bnp_daily>0.15 else 'divergenza' if direction*bnp_daily< -0.15 else 'neutro'})"
               if bnp_daily is not None else "; BNP daily non disponibile")
    horizon="mix 75% peer/intraday + 25% BNP daily" if intraday_avg is not None and bnp_daily is not None else ("solo peer/intraday" if intraday_avg is not None else "solo BNP daily; peso prudenziale")
    return round(adj,1),f"{label} {avg:+.2f}%: {stance} {side}; {horizon}{bnp_note}; overlay limitato"
