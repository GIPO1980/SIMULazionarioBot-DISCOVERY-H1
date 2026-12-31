"""Coverage and freshness report for the /statoprezzi Telegram command."""
from __future__ import annotations
import csv,json
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MASTER=ROOT/"data/equity_master.csv"
HISTORY=ROOT/"data/equity_price_history.jsonl"

def build_price_status(master_path=MASTER,history_path=HISTORY,now=None):
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None:now=now.replace(tzinfo=timezone.utc)
    now=now.astimezone(timezone.utc)
    with Path(master_path).open(encoding="utf-8-sig",newline="") as stream:rows=list(csv.DictReader(stream))
    groups={
      "FTSE MIB":[r for r in rows if r.get("universe")=="FTSE MIB"],
      "FTSE Italia Mid Cap":[r for r in rows if r.get("universe")=="FTSE Italia Mid Cap"],
      "USA":[r for r in rows if r.get("exchange") in {"NASDAQ","NYSE"} and r.get("universe")!="INDEX"],
      "INDICI":[r for r in rows if r.get("universe")=="INDEX"],
      "MATERIE PRIME":[r for r in rows if r.get("universe")=="COMMODITY"],
    }
    def has_price(r):
        try:return float(r.get("last_price") or 0)>0
        except (TypeError,ValueError):return False
    def age(r):
        raw=r.get("quote_time") or ""
        if not raw:return None
        try:
            stamp=datetime.fromisoformat(raw.replace("Z","+00:00"))
            if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
            return max(0.0,(now-stamp.astimezone(timezone.utc)).total_seconds()/60)
        except ValueError:return None
    summaries={}
    for name,members in groups.items():
        priced=[r for r in members if has_price(r)];known=[age(r) for r in priced];known=[x for x in known if x is not None]
        isin_ok=sum(1 for r in members if r.get("isin"))
        summaries[name]={"total":len(members),"priced":len(priced),"missing_price":len(members)-len(priced),"fresh_20m":sum(1 for x in known if x<=20),"isin_ok":isin_ok,"isin_missing":len(members)-isin_ok,"latest_quote_date":max((r.get("quote_date","") for r in priced),default=""),"oldest_age_minutes":round(max(known),1) if known else None,"source_counts":sorted({r.get("quote_source","n/d") for r in priced})}
    count=0;last=None
    if Path(history_path).exists():
        with Path(history_path).open(encoding="utf-8") as stream:
            for line in stream:
                if line.strip():
                    count+=1
                    try:
                        stamp=json.loads(line).get("captured_at")
                        if stamp and (last is None or stamp>last):last=stamp
                    except Exception:pass
    return {"captured_at":now.isoformat(),"master_rows":len(rows),"groups":summaries,"history_observations":count,"history_last_capture":last}

def format_price_status(report):
    lines=["📊 STATO PREZZI — master e storico separato",f"Righe master: {report['master_rows']} | osservazioni storico: {report['history_observations']}"]
    for name in ("FTSE MIB","FTSE Italia Mid Cap","USA","INDICI","MATERIE PRIME"):
        item=report["groups"].get(name,{})
        lines.append(f"• {name}: {item.get('priced',0)}/{item.get('total',0)} prezzi ({item.get('fresh_20m',0)} aggiornati entro 20 min); ISIN {item.get('isin_ok',0)}/{item.get('total',0)}")
        lines.append(f"  Ultima sessione: {item.get('latest_quote_date') or 'n/d'}; età intraday max: {item.get('oldest_age_minutes') if item.get('oldest_age_minutes') is not None else 'n/d'} min")
        if name=="MATERIE PRIME":lines.append("  Yahoo: barre 5m; Stooq: fallback giornaliero, non intraday.")
    lines.append(f"Ultima acquisizione storico: {report.get('history_last_capture') or 'nessuna'}")
    lines.append("Cadenza pianificata: 5 minuti nei giorni feriali. Yahoo Finance è un feed gratuito non ufficiale e può essere ritardato o limitato; Stooq viene usato solo come fallback daily per le materie prime.")
    return "\n".join(lines)
