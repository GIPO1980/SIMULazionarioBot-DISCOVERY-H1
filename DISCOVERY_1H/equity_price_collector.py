"""Free 5-minute collector for equities, indices and BNP Paribas commodities.

Yahoo Finance is the primary source for current-session 5-minute bars.
Stooq is a secondary daily fallback only when a newer daily observation exists;
it is never presented as a 5-minute quote. The master keeps the latest valid
price, while each genuinely new observation is appended to the JSONL history.
"""
from __future__ import annotations
import csv, json, logging, os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import requests
import pandas as pd
import yfinance as yf

ROOT=Path(__file__).resolve().parent
MASTER=Path(os.getenv("EQUITY_MASTER_PATH",ROOT/"data/equity_master.csv"))
HISTORY=Path(os.getenv("EQUITY_HISTORY_PATH",ROOT/"data/equity_price_history.jsonl"))
US_HISTORY=Path(os.getenv("EQUITY_US_HISTORY_PATH",ROOT/"data/equity_price_history_us.jsonl"))
US_RECENT_HISTORY=Path(os.getenv("EQUITY_US_RECENT_HISTORY_PATH",ROOT/"data/equity_price_history_us_recent.jsonl"))
PREMIUM_UNDERLYINGS=Path(os.getenv("PREMIUM_UNDERLYINGS_PATH",ROOT/"data/premium_underlyings.csv"))
BATCH_SIZE=18
NEW_YORK=ZoneInfo("America/New_York")
ITALY=ZoneInfo("Europe/Rome")
INDEX_SYMBOLS={"FTSEMIB":"FTSEMIB.MI","ITMC":"ITMC.MI","DJI":"^DJI","SPX":"^GSPC","IXIC":"^IXIC","DAX":"^GDAXI","STOXX50E":"^STOXX50E"}

def _market_tz(row):
    exchange=(row.get("exchange") or "").upper()
    if exchange in {"NASDAQ","NYSE","NYMEX","COMEX","ICE"} or row.get("ticker") in {"DJI","SPX","IXIC"}:
        return NEW_YORK
    return ITALY

def _data_symbol(row):
    return row.get("yahoo_symbol") or row.get("data_symbol") or INDEX_SYMBOLS.get(row.get("ticker")) or row.get("ticker")

def _frame_for(data,symbol):
    import pandas as pd
    if data is None or getattr(data,"empty",True): return pd.DataFrame()
    if getattr(data.columns,"nlevels",1)>1:
        for level in range(data.columns.nlevels):
            if symbol in list(data.columns.get_level_values(level).unique()):
                try:
                    part=data.xs(symbol,axis=1,level=level)
                    if not part.empty:return part
                except Exception:pass
        return pd.DataFrame()
    return data

def _latest_bar(frame):
    if frame is None or frame.empty or "Close" not in frame:return None
    series=frame["Close"].dropna()
    if series.empty:return None
    stamp=series.index[-1];price=float(series.iloc[-1])
    if price<=0:return None
    volume=None
    if "Volume" in frame:
        try:
            raw=frame.loc[stamp,"Volume"];volume=int(raw) if raw==raw else None
        except Exception:pass
    return stamp,price,volume


def _closed_ohlcv_bars(frame, now, market_tz):
    """Return every unseen-session candidate 5m bar that is fully closed."""
    if frame is None or frame.empty or not all(k in frame.columns for k in ("Open", "High", "Low", "Close")):
        return []
    market_day = now.astimezone(market_tz).date()
    bars = []
    for raw_stamp, bar_row in frame.iterrows():
        try:
            if pd.isna(bar_row["Close"]):
                continue
            stamp = pd.Timestamp(raw_stamp)
            stamp = stamp.tz_localize(market_tz) if stamp.tzinfo is None else stamp.tz_convert(market_tz)
            if stamp.date() > market_day or (market_day - stamp.date()).days > 5:
                continue
            stamp_utc = stamp.to_pydatetime().astimezone(timezone.utc)
            age = (now - stamp_utc).total_seconds() / 60
            # Yahoo timestamps identify the start of a 5m candle. Keep only closed bars.
            if age < 5 or age > 5 * 24 * 60:
                continue
            values = {key: float(bar_row[key]) for key in ("Open", "High", "Low", "Close")}
            if any(not pd.notna(value) or value <= 0 for value in values.values()):
                continue
            if values["High"] < max(values["Open"], values["Close"]) or values["Low"] > min(values["Open"], values["Close"]):
                continue
            raw_volume = bar_row.get("Volume")
            volume = int(raw_volume) if raw_volume is not None and pd.notna(raw_volume) and raw_volume >= 0 else None
            bars.append((stamp, values["Open"], values["High"], values["Low"], values["Close"], volume, age))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return sorted(bars, key=lambda item: item[0])


def _latest_ohlcv_bar(frame):
    """Return the latest complete OHLCV fields; never infer missing candle prices."""
    if frame is None or frame.empty or not all(k in frame.columns for k in ("Open", "High", "Low", "Close")):
        return None
    series = frame["Close"].dropna()
    if series.empty:
        return None
    stamp = series.index[-1]
    try:
        row = frame.loc[stamp]
        values = {key: float(row[key]) for key in ("Open", "High", "Low", "Close")}
        if any(value <= 0 for value in values.values()):
            return None
        if values["High"] < max(values["Open"], values["Close"]) or values["Low"] > min(values["Open"], values["Close"]):
            return None
        raw_volume = row.get("Volume")
        volume = int(raw_volume) if raw_volume is not None and raw_volume == raw_volume else None
        return stamp, values["Open"], values["High"], values["Low"], values["Close"], volume
    except (KeyError, TypeError, ValueError):
        return None


def _stooq_daily_quote(symbol,session):
    """Return a verified newer Stooq daily close; no intraday freshness implied."""
    if not symbol:return None
    try:
        params={"s":symbol,"i":"d"}
        api_key=os.getenv("STOOQ_API_KEY","").strip()
        if api_key:
            params["apikey"]=api_key
        response=requests.get("https://stooq.com/q/d/l/",params=params,timeout=12,headers={"User-Agent":"SIMULazionario-market-archive/1.0"})
        response.raise_for_status()
        lines=response.text.strip().splitlines()
        if len(lines)<2 or lines[0].strip().lower()!="date,open,high,low,close,volume":return None
        latest=next((line.split(",") for line in reversed(lines[1:]) if line.strip()),None)
        if not latest or len(latest)<5:return None
        day=datetime.strptime(latest[0],"%Y-%m-%d").date()
        price=float(latest[4])
        if price<=0 or day.isoformat()<=session:return None
        return day,price
    except Exception:
        return None


def _update_recent_us_history(path,new_observations,now,days=14):
    """Refresh a compact 14-day cache; the full USA ledger remains append-only."""
    records={}
    cutoff=now-timedelta(days=days)
    if Path(path).exists():
        for raw in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                item=json.loads(raw)
                stamp=datetime.fromisoformat(item["quote_time"])
                if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
                if stamp.astimezone(timezone.utc)>=cutoff and item.get("interval")=="5m":
                    records[(item.get("ticker"),stamp.astimezone(timezone.utc).isoformat())]=item
            except Exception:
                continue
    for item in new_observations:
        try:
            stamp=datetime.fromisoformat(item["quote_time"])
            if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone.utc)
            if stamp.astimezone(timezone.utc)>=cutoff:
                records[(item.get("ticker"),stamp.astimezone(timezone.utc).isoformat())]=item
        except Exception:
            continue
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    temp=Path(str(path)+".tmp")
    with temp.open("w",encoding="utf-8") as stream:
        for _,item in sorted(records.items(),key=lambda pair:(pair[0][1],pair[0][0] or "")):
            stream.write(json.dumps(item,ensure_ascii=False,sort_keys=True)+"\n")
        stream.flush();os.fsync(stream.fileno())
    os.replace(temp,path)
    return len(records)




def _premium_italy_tickers(path=PREMIUM_UNDERLYINGS):
    """Only underlyings explicitly listed as Italy in the PREMIUM catalogue."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return {
            (row.get("master_ticker") or "").strip().upper()
            for row in csv.DictReader(stream)
            if (row.get("market") or "").strip().casefold() == "italia"
            and (row.get("master_ticker") or "").strip()
        }


def _history_identity(item):
    """Stable bar identity: ISIN first, ticker fallback, interval and UTC bar time."""
    instrument = (item.get("isin") or item.get("ticker") or "").strip().upper()
    interval = (item.get("interval") or "").strip().lower()
    raw_time = item.get("quote_time") or item.get("quote_date")
    if not instrument or not interval or not raw_time:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        normalized = stamp.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None
    return instrument, interval, normalized


def _observation_signature(item):
    return tuple(item.get(field) for field in ("open", "high", "low", "price", "volume"))


def _filter_new_unique_observations(path, observations, isin_by_ticker):
    """Never append a second observation for an already-seen instrument/bar key."""
    known = {}
    if Path(path).exists():
        with Path(path).open(encoding="utf-8") as stream:
            for raw in stream:
                try:
                    item = json.loads(raw)
                    if not item.get("isin"):
                        item["isin"] = isin_by_ticker.get(str(item.get("ticker", "")).upper())
                    key = _history_identity(item)
                    if key is not None:
                        known.setdefault(key, _observation_signature(item))
                except (json.JSONDecodeError, TypeError):
                    continue
    accepted, duplicates, conflicts = [], 0, 0
    for item in observations:
        if not item.get("isin"):
            item["isin"] = isin_by_ticker.get(str(item.get("ticker", "")).upper())
        key = _history_identity(item)
        if key is None:
            conflicts += 1
            continue
        signature = _observation_signature(item)
        if key in known:
            if known[key] == signature:
                duplicates += 1
            else:
                conflicts += 1
            continue
        known[key] = signature
        accepted.append(item)
    return accepted, duplicates, conflicts


def collect(master_path=MASTER,history_path=HISTORY,now=None,us_history_path=US_HISTORY,us_recent_history_path=US_RECENT_HISTORY,premium_underlyings_path=PREMIUM_UNDERLYINGS):
    now=(now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    with Path(master_path).open(encoding="utf-8-sig",newline="") as stream:
        reader=csv.DictReader(stream);fieldnames=list(reader.fieldnames or []);rows=list(reader)
    for field in ("data_symbol","yahoo_symbol","stooq_symbol","stooq_status","asset_class","bnp_label","price_unit","quote_date","quote_time","captured_at","last_price","quote_source","quote_kind","change_pct"):
        if field not in fieldnames:
            fieldnames.append(field)
            for row in rows:row[field]=""
    premium_italy = _premium_italy_tickers(premium_underlyings_path)
    targets=[r for r in rows if r.get("ticker") and r.get("ticker","").upper() in premium_italy and (r.get("exchange") or "").strip().casefold()=="borsa italiana"]
    observations=[];errors=[]
    for offset in range(0,len(targets),BATCH_SIZE):
        batch=targets[offset:offset+BATCH_SIZE];symbols=[_data_symbol(r) for r in batch]
        try:
            data=yf.download(tickers=symbols,period="5d",interval="5m",group_by="ticker",auto_adjust=False,prepost=False,progress=False,threads=False,timeout=25)
        except Exception as exc:
            data=None;errors.append({"symbols":symbols,"error":type(exc).__name__})
        for row,symbol in zip(batch,symbols):
            tz=_market_tz(row)
            bars=_closed_ohlcv_bars(_frame_for(data,symbol),now,tz)
            previous=row.get("quote_time") or ""
            previous_dt=None
            if previous:
                try:
                    previous_dt=datetime.fromisoformat(previous)
                    if previous_dt.tzinfo is None:previous_dt=previous_dt.replace(tzinfo=timezone.utc)
                    previous_dt=previous_dt.astimezone(timezone.utc)
                except ValueError:
                    previous_dt=None
            added_bars=0
            for stamp,open_price,high_price,low_price,price,volume,age in bars:
                stamp_utc=stamp.astimezone(timezone.utc)
                if previous_dt is not None and stamp_utc<=previous_dt:
                    continue
                captured=now.isoformat();stamp_text=stamp.isoformat()
                row.update(last_price=f"{price:.8f}".rstrip("0").rstrip("."),quote_date=stamp.date().isoformat(),quote_time=stamp_text,captured_at=captured,quote_source="Yahoo Finance (yfinance)",quote_kind="5m_bar_close_unofficial_delayed")
                observations.append({"ticker":row["ticker"],"data_symbol":symbol,"isin":row.get("isin") or None,"open":open_price,"high":high_price,"low":low_price,"price":price,"currency":row.get("currency"),"quote_date":stamp.date().isoformat(),"quote_time":stamp_text,"captured_at":captured,"source":"Yahoo Finance (yfinance)","interval":"5m","volume":volume,"age_minutes_at_capture":round(age-5,2)})
                previous_dt=stamp_utc
                added_bars+=1
            if added_bars:
                continue
            # Stooq fallback: daily only, and only for catalogued commodities.
            stooq=row.get("stooq_symbol")
            if row.get("universe")=="COMMODITY" and stooq:
                quote=_stooq_daily_quote(stooq,row.get("quote_date") or "")
                if quote:
                    day,price=quote;captured=now.isoformat()
                    row.update(last_price=f"{price:.8f}".rstrip("0").rstrip("."),quote_date=day.isoformat(),quote_time="",captured_at=captured,quote_source=f"Stooq ({stooq})",quote_kind="daily_close_fallback")
                    row["stooq_status"]="validated"
                    observations.append({"ticker":row["ticker"],"data_symbol":symbol,"stooq_symbol":stooq,"price":price,"currency":row.get("currency"),"quote_date":day.isoformat(),"quote_time":None,"captured_at":captured,"source":f"Stooq ({stooq})","interval":"1d","volume":None})
    isin_by_ticker={str(r.get("ticker","")).upper():r.get("isin") for r in rows if r.get("ticker")}
    observations, duplicates_skipped, conflicts_skipped = _filter_new_unique_observations(history_path, observations, isin_by_ticker)
    us_observations=[]
    us_recent_rows=0
    if observations:
        Path(history_path).parent.mkdir(parents=True,exist_ok=True)
        with Path(history_path).open("a",encoding="utf-8") as stream:
            for item in observations:stream.write(json.dumps(item,ensure_ascii=False,sort_keys=True)+"\n")
            stream.flush();os.fsync(stream.fileno())
        with Path(master_path).open("w",encoding="utf-8",newline="") as stream:
            writer=csv.DictWriter(stream,fieldnames=fieldnames);writer.writeheader();writer.writerows(rows)
    result={"captured_at":now.isoformat(),"master_rows":len(rows),"symbols_requested":len(targets),"index_symbols_requested":sum(r.get("universe")=="INDEX" for r in targets),"commodity_symbols_requested":sum(r.get("universe")=="COMMODITY" for r in targets),"new_observations":len(observations),"duplicates_skipped":duplicates_skipped,"conflicts_skipped":conflicts_skipped,"us_5m_observations":0,"us_recent_rows":0,"errors":errors,"history_path":str(history_path),"us_history_path":str(us_history_path)}
    print(json.dumps(result,ensure_ascii=False));return result

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO);collect()
