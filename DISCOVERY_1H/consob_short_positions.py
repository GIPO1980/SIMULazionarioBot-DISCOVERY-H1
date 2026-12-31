"""Italian CONSOB disclosed net short positions (PNC), best-effort feed.

CONSOB is the primary register. This module reads a public machine-readable mirror
which states that it republishes regulator disclosures; direct CONSOB downloads
may be protected by an anti-bot challenge. Values are issuer-level sums of the
currently disclosed positions (thresholded disclosures), not all short exposure.
"""
from __future__ import annotations
import gzip
import logging
import re
import threading
import time
from io import BytesIO
import requests

DATA_URL="https://www.quivad.it/api/positions.jsonl.gz"
_lock=threading.Lock()
_cache={"at":0.0,"rows":[],"generation":None}
TTL=1800

def _norm(value):
    return re.sub(r"[^A-Z0-9]","",str(value or "").upper())

def _field(row,*names):
    for name in names:
        if row.get(name) is not None: return row[name]
    # tolerate documented/renamed casing in the public feed
    lookup={str(k).lower().replace("_",""):v for k,v in row.items()}
    for name in names:
        key=name.lower().replace("_","")
        if key in lookup: return lookup[key]
    return None

def _load():
    now=time.time()
    with _lock:
        if _cache["rows"] and now-_cache["at"]<TTL:
            return _cache["rows"],_cache["generation"]
    response=requests.get(DATA_URL,headers={"User-Agent":"SimulazionarioBot/1.0","Accept":"application/gzip"},timeout=20)
    response.raise_for_status()
    raw=gzip.decompress(response.content).decode("utf-8-sig")
    rows=[]
    for line in raw.splitlines():
        if not line.strip(): continue
        import json
        obj=json.loads(line)
        if isinstance(obj,dict): rows.append(obj)
    generation=response.headers.get("x-quivad-generation") or response.headers.get("x-quivad-built-on")
    with _lock:
        _cache.update(at=now,rows=rows,generation=generation)
    return rows,generation

def get_consob_short_positions(symbol: str, issuer_name: str|None=None, isin: str|None=None) -> dict:
    ticker=(symbol or "").strip().upper()
    try:
        rows,generation=_load()
        matches=[]
        target_isin=_norm(isin)
        target_name=_norm(issuer_name)
        for row in rows:
            regulator=_norm(_field(row,"regulator","authority","market","source","register"))
            country=_norm(_field(row,"country","market_country","jurisdiction"))
            if regulator and not any(x in regulator for x in ("CONSOB","ITALY","ITALIA","IT")):
                continue
            if country and country not in ("IT","ITA","ITALY","ITALIA"):
                continue
            row_isin=_norm(_field(row,"isin","issuer_isin","security_isin"))
            name=_norm(_field(row,"issuer","issuer_name","company","company_name","name"))
            if target_isin and row_isin and row_isin==target_isin:
                matches.append(row); continue
            if target_name and name and (name in target_name or target_name in name):
                matches.append(row)
        if not matches:
            return {"available":False,"source":"CONSOB PNC (mirror pubblico QuiVad)","reason":"ticker/ISIN/emittente non abbinato al registro"}
        # Open/active records only; mirror provides position state, issuer, percent and date.
        active=[]
        for row in matches:
            state=_norm(_field(row,"status","state","position_status"))
            if state and any(x in state for x in ("CLOSED","CLOSE","INACTIVE","BELOWTHRESHOLD")):
                continue
            pct_raw=_field(row,"percentage","short_percentage","net_short_position_pct","position_pct","percent","value")
            try: pct=float(str(pct_raw).replace("%","").replace(",","."))
            except (TypeError,ValueError): continue
            if pct>0: active.append((row,pct))
        if not active:
            return {"available":False,"source":"CONSOB PNC (mirror pubblico QuiVad)","reason":"record abbinati ma percentuale PNC non riconosciuta"}
        total=sum(pct for _,pct in active)
        dates=[str(_field(row,"position_date","date","date_of_position","updated_at","last_update") or "") for row,_ in active]
        newest=max(dates) if dates else "n/d"
        # PNC is already net short per holder; sum the publicly disclosed issuer positions.
        if total>=5: risk="PNC aggregate elevata (>=5%): rischio di ricoperture/squeeze da monitorare, non previsione"
        elif total>=2: risk="PNC aggregate significativa (>=2%): monitorare variazioni e liquidità; squeeze non automatico"
        elif total>=0.5: risk="PNC pubblicate presenti: pressione short rilevante da contestualizzare"
        else: risk="PNC pubblicate sotto soglia aggregata; il registro non mostra tutte le posizioni"
        return {"available":True,"source":"CONSOB PNC via QuiVad public mirror",
                "issuer":issuer_name or ticker,"isin":isin or "n/d",
                "aggregate_pct":round(total,4),"holders_count":len(active),
                "latest_position_date":newest,"data_generation":generation or "n/d",
                "squeeze_risk":risk,
                "note":"PNC pubblicate per detentore, soglia di disclosure 0,5%; somma delle posizioni divulgate, non short totale di mercato. Data non real-time; verificare su CONSOB."}
    except Exception as exc:
        logging.warning("CONSOB PNC unavailable for %s: %s",ticker,type(exc).__name__)
        return {"available":False,"source":"CONSOB PNC (mirror pubblico QuiVad)","reason":f"feed PNC non raggiungibile ({type(exc).__name__})"}
