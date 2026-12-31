import csv,json,argparse
from datetime import datetime,timezone
from pathlib import Path
import yfinance as yf
def run(master,out,force=False):
 p=Path(out)
 if p.exists() and not force: raise RuntimeError("Year Zero already exists; refusing overwrite")
 rows=list(csv.DictReader(open(master,encoding="utf-8-sig")))
 captured=datetime.now(timezone.utc).isoformat(); obs=[]
 for r in rows:
  try:
   h=yf.Ticker(r["ticker"]).history(period="5d",interval="1d",auto_adjust=False)
   if h.empty: raise ValueError("No daily quote returned")
   bar=h.iloc[-1]; stamp=h.index[-1]
   obs.append({**r,"quote":float(bar["Close"]),"session_date":stamp.strftime("%Y-%m-%d"),"source_timestamp":stamp.to_pydatetime().isoformat(),"captured_at":captured,"source":"Yahoo Finance/yfinance","quote_kind":"latest daily close/bar","baseline":"YEAR_ZERO","status":"OK"})
  except Exception as e: obs.append({**r,"captured_at":captured,"baseline":"YEAR_ZERO","status":"ERROR","error":str(e)[:180]})
 record={"schema_version":1,"baseline":"YEAR_ZERO","captured_at":captured,"records":len(obs),"quotes_ok":sum(x["status"]=="OK" for x in obs),"observations":obs}
 p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
 print(f"YEAR ZERO {record['quotes_ok']}/{record['records']} -> {p}")
 if not record["quotes_ok"]: raise SystemExit("Provider returned no prices; baseline attempt has zero valid quotes")
if __name__=="__main__":
 a=argparse.ArgumentParser();a.add_argument("--master",default="data/equity_master.csv");a.add_argument("--output",default="data/equity_year_zero.json");a.add_argument("--force",action="store_true");x=a.parse_args();run(x.master,x.output,x.force)
