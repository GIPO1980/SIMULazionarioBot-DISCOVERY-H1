"""FINRA consolidated equity short interest and cautious squeeze-risk context."""
from __future__ import annotations
import logging
import requests

API="https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"

def get_short_interest(symbol: str) -> dict:
    """Fetch official bi-monthly reported short interest. No credentials; never equate short volume with positions."""
    ticker=symbol.strip().upper()
    payload={
        "fields":[
            "symbolCode","issueName","settlementDate","currentShortPositionQuantity",
            "previousShortPositionQuantity","changePercent","changePreviousNumber",
            "averageDailyVolumeQuantity","daysToCoverQuantity"
        ],
        "compareFilters":[{"compareType":"EQUAL","fieldName":"symbolCode","fieldValue":ticker}],
        "limit":100,
    }
    try:
        response=requests.post(API,json=payload,headers={"Accept":"application/json","Content-Type":"application/json","User-Agent":"SimulazionarioBot/1.0"},timeout=15)
        response.raise_for_status()
        data=response.json()
        if isinstance(data,dict):
            data=data.get("data",data.get("rows",[]))
        if not isinstance(data,list): raise ValueError("Formato FINRA non riconosciuto")
        rows=[r for r in data if str(r.get("symbolCode","")).upper()==ticker]
        if not rows:
            return {"available":False,"source":"FINRA Consolidated Short Interest","reason":"nessun record per ticker (coverage/provider non confermati)"}
        row=max(rows,key=lambda x:str(x.get("settlementDate","")))
        short=float(row.get("currentShortPositionQuantity") or 0)
        previous=float(row.get("previousShortPositionQuantity") or 0)
        avg=float(row.get("averageDailyVolumeQuantity") or 0)
        dtc=float(row.get("daysToCoverQuantity") or (short/avg if avg>0 else 0))
        change=float(row.get("changePercent") or 0)
        delta=float(row.get("changePreviousNumber") or (short-previous))
        # Cautious indicators; no float % unless reliable float denominator is separately available.
        if dtc>=5 and change>=20: risk="Elevato potenziale squeeze (short elevato rispetto ai volumi e aumento recente); non è un trigger"
        elif dtc>=3 and change>=10: risk="Potenziale squeeze da monitorare (days-to-cover e short in crescita); non è un trigger"
        elif dtc>=5: risk="Days-to-cover elevato: possibili ricoperture lente, ma squeeze non confermato"
        else: risk="Nessun indicatore FINRA sufficiente da solo a definire un rischio squeeze elevato"
        return {
            "available":True,"source":"FINRA Consolidated Short Interest",
            "settlement_date":str(row.get("settlementDate","n/d")),
            "shares_short":int(short),"previous_shares_short":int(previous),
            "change_pct":change,"change_shares":int(delta),
            "average_daily_volume":int(avg),"days_to_cover":dtc,
            "squeeze_risk":risk,
            "note":"Short interest = posizioni short aggregate riportate alla settlement date (dato periodico e ritardato). Non è short volume giornaliero né misura tutte le esposizioni sintetiche. Squeeze possibile, mai prevedibile/garantito."
        }
    except Exception as exc:
        logging.warning("FINRA short interest unavailable for %s: %s",ticker,type(exc).__name__)
        return {"available":False,"source":"FINRA Consolidated Short Interest","reason":f"feed FINRA non raggiungibile ({type(exc).__name__})"}
