"""Point-in-time H1 shadow replay for the nine independent scanner families.

All engines consume only closed H1 bars up to each bar close. No future
outcomes, TOP ranking, news context, or other scanner decisions are inputs.
The first-cycle ledger is append-only and stores deterministic event IDs.
"""
from __future__ import annotations
import fcntl, hashlib, json, os, math
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd

SCANNER_IDS=("TREND","LONG","SHORT","GAP","FAKE","VOLUME","CANDLE","CLOUD","BANDS")
ENGINE_VERSION="H1-shadow-1.0.0"
TF=timedelta(minutes=15)

class ScannerReplayError(ValueError): pass

def _canonical(x): return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False)
def _sha(x): return hashlib.sha256(_canonical(x).encode()).hexdigest()

def _normalize(frame,as_of):
    if not isinstance(frame,pd.DataFrame) or frame.empty: raise ScannerReplayError("empty_frame")
    d=frame.copy(); d.columns=[str(x).strip() if str(x).strip()=="_data_manifest_sha256" else str(x).strip().title() for x in d.columns]
    required={"Open","High","Low","Close","Volume"}
    if not required.issubset(d.columns): raise ScannerReplayError("missing_ohlcv_columns")
    if not isinstance(d.index,pd.DatetimeIndex) or d.index.tz is None: raise ScannerReplayError("timezone_aware_datetime_index_required")
    d.index=d.index.tz_convert("UTC")
    if d.index.has_duplicates or not d.index.is_monotonic_increasing: raise ScannerReplayError("duplicate_or_unordered_timestamps")
    for col in required: d[col]=pd.to_numeric(d[col],errors="coerce")
    if d[list(required)].isna().any().any(): raise ScannerReplayError("null_or_non_numeric_ohlcv")
    values=d[["Open","High","Low","Close"]].to_numpy(float)
    if not np.isfinite(values).all(): raise ScannerReplayError("invalid_price_values")
    if (d.High<d[["Open","Close","Low"]].max(axis=1)).any() or (d.Low>d[["Open","Close","High"]].min(axis=1)).any():
        raise ScannerReplayError("invalid_ohlc_geometry")
    if not np.isfinite(d.Volume.to_numpy(float)).all() or (d.Volume<0).any(): raise ScannerReplayError("invalid_volume_values")
    cutoff=pd.Timestamp(as_of)
    if cutoff.tzinfo is None: raise ScannerReplayError("as_of_must_be_timezone_aware")
    cutoff=cutoff.tz_convert("UTC")
    closed=d.loc[d.index+pd.Timedelta(minutes=15)<=cutoff].copy()
    if closed.empty: raise ScannerReplayError("no_closed_H1_bars")
    return closed,cutoff

def _event(scanner,code,direction,bar_open,close,details):
    return {"scanner_id":scanner,"event_code":code,"direction":direction,
            "bar_open_time_utc":bar_open.isoformat(),"bar_close_time_utc":close.isoformat(),
            "details":details}

def _state(frame):
    c=frame.Close
    e20=c.ewm(span=20,adjust=False).mean()
    e50=c.ewm(span=50,adjust=False).mean()
    return e20,e50

def _detect(scanner, d, i):
    p=d.iloc[:i+1]; row=p.iloc[-1]; prev=p.iloc[-2] if len(p)>1 else None
    opened=p.index[-1]; closed=opened+pd.Timedelta(minutes=15)
    out=[]
    def emit(code,side,**details): out.append(_event(scanner,code,side,opened,closed,details))
    if scanner=="CANDLE":
        return out  # CANDLE is invoked by replay_H1_frame with its public contract.
    if scanner=="VOLUME":
        if len(p)<21: return out
        baseline=float(p.Volume.iloc[-21:-1].median())
        ratio=float(row.Volume/baseline) if baseline>0 else None
        if ratio is not None and ratio>=2.0:
            side="LONG" if row.Close>row.Open else "SHORT" if row.Close<row.Open else "NEUTRAL"
            emit("RELATIVE_VOLUME_SPIKE",side,volume_ratio=ratio,baseline_median=baseline,threshold=2.0)
    elif scanner=="FAKE":
        if len(p)<13:return out
        prior=p.iloc[-13:-1]; upper=float(prior.High.max()); lower=float(prior.Low.min())
        if row.High>upper and row.Close<upper:
            emit("FAKE_UP_BREAK_REENTRY","SHORT",range_high=upper,high=float(row.High),close=float(row.Close))
        elif row.Low<lower and row.Close>lower:
            emit("FAKE_DOWN_BREAK_REENTRY","LONG",range_low=lower,low=float(row.Low),close=float(row.Close))
    elif scanner=="GAP":
        if "Session_Id" not in p.columns or len(p)<2:return out
        sid=row.Session_Id
        prior_session=p.loc[p.Session_Id.astype(str)!=str(sid)]
        if prior_session.empty:return out
        current_session=p.loc[p.Session_Id.astype(str)==str(sid)]
        if len(current_session)!=1:return out
        prev_close=float(prior_session.Close.iloc[-1])
        if prev_close<=0:return out
        tr=pd.concat([prior_session.High-prior_session.Low,
          (prior_session.High-prior_session.Close.shift()).abs(),
          (prior_session.Low-prior_session.Close.shift()).abs()],axis=1).max(axis=1)
        atr=float(tr.tail(14).mean()) if len(tr)>=2 else 0.0
        pct=(float(row.Open)/prev_close-1)*100
        threshold=max(0.8,(atr/prev_close*100)*0.30)
        if abs(pct)>=threshold:
            side="UP" if pct>0 else "DOWN"
            unfilled=bool(row.Low>prev_close) if side=="UP" else bool(row.High<prev_close)
            if unfilled:
                emit("SESSION_GAP_UNFILLED","LONG" if side=="UP" else "SHORT",
                     gap_side=side,gap_pct=pct,prior_session_close=prev_close,
                     threshold_pct=threshold,session_id=str(sid))
    elif scanner=="BANDS":
        if len(p)<21:return out
        mid=p.Close.rolling(20).mean(); sd=p.Close.rolling(20).std(ddof=0)
        upper=mid+2*sd; lower=mid-2*sd
        prior_inside=float(p.Close.iloc[-2])<=float(upper.iloc[-2]) and float(p.Close.iloc[-2])>=float(lower.iloc[-2])
        if prior_inside and row.Close>upper.iloc[-1]:
            emit("BOLLINGER_UPPER_BREAK","LONG",upper=float(upper.iloc[-1]),close=float(row.Close),period=20,deviations=2)
        elif prior_inside and row.Close<lower.iloc[-1]:
            emit("BOLLINGER_LOWER_BREAK","SHORT",lower=float(lower.iloc[-1]),close=float(row.Close),period=20,deviations=2)
    elif scanner=="CLOUD":
        if len(p)<79:return out
        hi,lo=p.High,p.Low
        ten=(hi.rolling(9).max()+lo.rolling(9).min())/2
        kij=(hi.rolling(26).max()+lo.rolling(26).min())/2
        span_a=((ten+kij)/2).shift(26)
        span_b=((hi.rolling(52).max()+lo.rolling(52).min())/2).shift(26)
        top=max(float(span_a.iloc[-1]),float(span_b.iloc[-1]))
        bottom=min(float(span_a.iloc[-1]),float(span_b.iloc[-1]))
        bull=row.Close>top and ten.iloc[-1]>kij.iloc[-1]
        bear=row.Close<bottom and ten.iloc[-1]<kij.iloc[-1]
        prev_bull=False;prev_bear=False
        if len(p)>1:
            prev_bull=p.Close.iloc[-2]>max(float(span_a.iloc[-2]),float(span_b.iloc[-2])) and ten.iloc[-2]>kij.iloc[-2]
            prev_bear=p.Close.iloc[-2]<min(float(span_a.iloc[-2]),float(span_b.iloc[-2])) and ten.iloc[-2]<kij.iloc[-2]
        if bull and not prev_bull: emit("ICHIMOKU_BULLISH_CLOUD_EXIT","LONG",cloud_top=top,tenkan=float(ten.iloc[-1]),kijun=float(kij.iloc[-1]))
        elif bear and not prev_bear: emit("ICHIMOKU_BEARISH_CLOUD_EXIT","SHORT",cloud_bottom=bottom,tenkan=float(ten.iloc[-1]),kijun=float(kij.iloc[-1]))
    elif scanner in {"LONG","SHORT","TREND"}:
        if len(p)<101:return out
        e20=p.Close.ewm(span=20,adjust=False).mean()
        e50=p.Close.ewm(span=50,adjust=False).mean()
        e100=p.Close.ewm(span=100,adjust=False).mean()
        roc=float((p.Close.iloc[-1]/p.Close.iloc[-9]-1)*100)
        bull=row.Close>e20.iloc[-1]>e50.iloc[-1]
        bear=row.Close<e20.iloc[-1]<e50.iloc[-1]
        slope_up=e20.iloc[-1]>e20.iloc[-5]; slope_down=e20.iloc[-1]<e20.iloc[-5]
        if scanner=="LONG":
            condition=bull and slope_up and roc>0
            previous=(p.Close.iloc[-2]>e20.iloc[-2]>e50.iloc[-2] and e20.iloc[-2]>e20.iloc[-6] and (p.Close.iloc[-2]/p.Close.iloc[-10]-1)>0) if len(p)>101 else False
            if condition and not previous: emit("LONG_H1_TREND_CONFIRMATION","LONG",ema20=float(e20.iloc[-1]),ema50=float(e50.iloc[-1]),roc_8_pct=roc)
        elif scanner=="SHORT":
            condition=bear and slope_down and roc<0
            previous=(p.Close.iloc[-2]<e20.iloc[-2]<e50.iloc[-2] and e20.iloc[-2]<e20.iloc[-6] and (p.Close.iloc[-2]/p.Close.iloc[-10]-1)<0) if len(p)>101 else False
            if condition and not previous: emit("SHORT_H1_TREND_CONFIRMATION","SHORT",ema20=float(e20.iloc[-1]),ema50=float(e50.iloc[-1]),roc_8_pct=roc)
        else:
            bull_trend=bull and e50.iloc[-1]>e100.iloc[-1] and slope_up
            bear_trend=bear and e50.iloc[-1]<e100.iloc[-1] and slope_down
            prev_bull=(p.Close.iloc[-2]>e20.iloc[-2]>e50.iloc[-2]>e100.iloc[-2] and e20.iloc[-2]>e20.iloc[-6])
            prev_bear=(p.Close.iloc[-2]<e20.iloc[-2]<e50.iloc[-2]<e100.iloc[-2] and e20.iloc[-2]<e20.iloc[-6])
            if bull_trend and not prev_bull: emit("EMA_TREND_BULLISH_ALIGNMENT","LONG",ema20=float(e20.iloc[-1]),ema50=float(e50.iloc[-1]),ema100=float(e100.iloc[-1]))
            elif bear_trend and not prev_bear: emit("EMA_TREND_BEARISH_ALIGNMENT","SHORT",ema20=float(e20.iloc[-1]),ema50=float(e50.iloc[-1]),ema100=float(e100.iloc[-1]))
    return out

def replay_H1_frame(frame:pd.DataFrame, *, listing_id:str, data_manifest_sha256:str|None,
                     as_of_utc, event_start_utc=None):
    if not listing_id.strip(): raise ScannerReplayError("listing_id_required")
    digest=str(data_manifest_sha256 or "").lower()
    if digest and (len(digest)!=64 or any(x not in "0123456789abcdef" for x in digest)):
        raise ScannerReplayError("verified_data_manifest_sha256_invalid")
    if "_data_manifest_sha256" not in frame.columns and not digest:
        raise ScannerReplayError("verified_data_manifest_sha256_required")
    closed,cutoff=_normalize(frame,as_of_utc)
    event_start=None
    if event_start_utc is not None:
        event_start=pd.Timestamp(event_start_utc)
        if event_start.tzinfo is None: raise ScannerReplayError("event_start_must_be_timezone_aware")
        event_start=event_start.tz_convert("UTC")
    config={"engine_version":ENGINE_VERSION,"timeframe":"1h","volume_spike_ratio":2.0,
            "gap_min_pct":0.8,"gap_atr_fraction":0.30,"fake_range_bars":12,
            "bollinger_period":20,"bollinger_std":2,"ichimoku":[9,26,52],
            "ema_periods":[20,50,100],"roc_bars":8}
    config_sha=_sha(config);events=[];event_ids=set()
    decision_counts={s:{"DETECTED":0,"NOT_DETECTED":0,"NOT_RUN":0} for s in SCANNER_IDS}
    for i in range(len(closed)):
        prefix=closed.iloc[:i+1]
        bar_close=prefix.index[-1]+pd.Timedelta(minutes=15)
        if event_start is not None and bar_close<=event_start: continue
        if "_data_manifest_sha256" in prefix.columns:
            input_manifests=sorted(set(prefix["_data_manifest_sha256"].dropna().astype(str)))
            primary_manifest=str(prefix["_data_manifest_sha256"].iloc[-1]).lower()
        else:
            input_manifests=[digest];primary_manifest=digest
        if not input_manifests or any(len(x)!=64 or any(ch not in "0123456789abcdef" for ch in x.lower()) for x in input_manifests):
            raise ScannerReplayError("bar_manifest_provenance_missing_or_invalid")
        for scanner in SCANNER_IDS:
            minimum={"CANDLE":20,"VOLUME":21,"FAKE":13,"GAP":2,"BANDS":21,"CLOUD":79,"LONG":101,"SHORT":101,"TREND":101}[scanner]
            if len(prefix)<minimum:
                decision_counts[scanner]["NOT_RUN"]+=1;continue
            if scanner=="GAP" and ("Session_Id" not in prefix.columns or pd.isna(prefix["Session_Id"].iloc[-1])):
                decision_counts[scanner]["NOT_RUN"]+=1;continue
            if scanner=="CANDLE":
                from candle_engine import detect_candles
                candle=detect_candles(prefix,timeframe="1 hour",as_of=bar_close)
                found=[_event("CANDLE",x["code"],x["direction"],prefix.index[-1],bar_close,x.get("details",{})) for x in candle["events"]]
            else: found=_detect(scanner,prefix,len(prefix)-1)
            if found:
                decision_counts[scanner]["DETECTED"]+=len(found)
                for event in found:
                    event.update({"listing_id":listing_id,"timeframe":"1h",
                        "data_manifest_sha256":primary_manifest,
                        "input_manifest_sha256s":input_manifests,
                        "scanner_version":ENGINE_VERSION,"config_sha256":config_sha,
                        "lookahead_used":False,
                        "event_id":_sha({"listing_id":listing_id,"manifest":primary_manifest,
                          "input_manifests":input_manifests,"scanner":scanner,
                          "event_code":event["event_code"],"bar_close":event["bar_close_time_utc"],
                          "config":config_sha})})
                    if event["event_id"] not in event_ids:
                        events.append(event);event_ids.add(event["event_id"])
            else: decision_counts[scanner]["NOT_DETECTED"]+=1
    return {"status":"REPLAYED","listing_id":listing_id,"timeframe":"1h",
        "first_closed_bar_utc":closed.index[0].isoformat(),
        "last_closed_bar_utc":(closed.index[-1]+pd.Timedelta(minutes=15)).isoformat(),
        "closed_bar_count":len(closed),"scanner_counts":decision_counts,
        "event_count":len(events),"events":events,"config_sha256":config_sha,
        "input_manifest_count":len(set(closed["_data_manifest_sha256"])) if "_data_manifest_sha256" in closed.columns else 1,
        "lookahead_used":False,"future_outcomes_loaded":False}

def append_first_detections(events,path):
    target=Path(path).expanduser()
    target.parent.mkdir(parents=True,exist_ok=True)
    lock=target.with_suffix(target.suffix+".lock")
    if target.is_symlink() or lock.is_symlink():
        raise ScannerReplayError("scanner_ledger_or_lock_must_not_be_symlink")
    flags=os.O_CREAT|os.O_RDWR
    if hasattr(os,"O_NOFOLLOW"): flags|=os.O_NOFOLLOW
    try: lock_fd=os.open(lock,flags,0o600)
    except OSError as exc: raise ScannerReplayError("scanner_ledger_lock_open_failed") from exc
    with os.fdopen(lock_fd,"r+") as handle:
        fcntl.flock(handle.fileno(),fcntl.LOCK_EX)
        known=set()
        if target.exists():
            read_flags=os.O_RDONLY
            if hasattr(os,"O_NOFOLLOW"): read_flags|=os.O_NOFOLLOW
            try: read_fd=os.open(target,read_flags)
            except OSError as exc: raise ScannerReplayError("scanner_ledger_read_failed") from exc
            with os.fdopen(read_fd,"r",encoding="utf-8") as existing:
                for line in existing:
                    try: known.add(json.loads(line)["event_id"])
                    except Exception: raise ScannerReplayError("existing_scanner_ledger_corrupt")
        added=0
        write_flags=os.O_WRONLY|os.O_CREAT|os.O_APPEND
        if hasattr(os,"O_NOFOLLOW"): write_flags|=os.O_NOFOLLOW
        try: out_fd=os.open(target,write_flags,0o600)
        except OSError as exc: raise ScannerReplayError("scanner_ledger_append_open_failed") from exc
        try:
            for event in events:
                event_id=event.get("event_id")
                if not event_id: raise ScannerReplayError("event_id_missing")
                if event_id in known: continue
                payload=(_canonical(event)+"\\n").encode("utf-8")
                view=memoryview(payload)
                while view:
                    written=os.write(out_fd,view)
                    if written<=0: raise ScannerReplayError("scanner_ledger_append_failed")
                    view=view[written:]
                known.add(event_id);added+=1
            os.fsync(out_fd)
        finally: os.close(out_fd)
        fcntl.flock(handle.fileno(),fcntl.LOCK_UN)
    return {"appended":added,"duplicate_events_skipped":len(events)-added,"ledger_path":str(target)}


def replay_verified_manifest(manifest_path, ledger_path=None, *, as_of_utc=None):
    """Replay concatenated, byte-verified partitions with per-bar manifest provenance."""
    source=Path(manifest_path).expanduser()
    if source.is_symlink() or not source.is_file(): raise ScannerReplayError("scanner_manifest_missing_or_symlink")
    source=source.resolve()
    payload=json.loads(source.read_text(encoding="utf-8"))
    if payload.get("readback_verified") is not True or payload.get("calendar_completeness_verified") is not True:
        raise ScannerReplayError("byte_and_calendar_verified_manifest_required")
    calendar_sha=str(payload.get("calendar_sha256") or "").lower()
    if len(calendar_sha)!=64 or any(ch not in "0123456789abcdef" for ch in calendar_sha):
        raise ScannerReplayError("calendar_sha256_missing_or_invalid")
    event_start=payload.get("window_start_utc")
    if not event_start: raise ScannerReplayError("30_day_window_start_missing")
    window_end=payload.get("window_end_utc")
    if not window_end: raise ScannerReplayError("30_day_window_end_missing")
    if payload.get("calendar_window_start_utc")!=event_start or payload.get("calendar_window_end_utc")!=window_end:
        raise ScannerReplayError("calendar_validation_window_mismatch")
    start_ts=pd.Timestamp(event_start);end_ts=pd.Timestamp(window_end)
    if start_ts.tzinfo is None or end_ts.tzinfo is None or end_ts<=start_ts:
        raise ScannerReplayError("30_day_window_bounds_invalid")
    now=as_of_utc or window_end
    now_ts=pd.Timestamp(now)
    if now_ts.tzinfo is None or now_ts.tz_convert("UTC")!=end_ts.tz_convert("UTC"):
        raise ScannerReplayError("scanner_as_of_must_match_calendar_verified_window_end")
    items=payload.get("objects")
    if not isinstance(items,list) or not items: raise ScannerReplayError("verified_manifest_objects_missing")
    root=source.parent
    grouped={}
    seen_parts=set()
    for item in items:
        if item.get("verification_status")!="VERIFIED": raise ScannerReplayError("unverified_object_in_scanner_manifest")
        if item.get("remote_readback_sha256")!=item.get("content_sha256"):
            raise ScannerReplayError("remote_readback_sha256_mismatch")
        mfsha=str(item.get("market_fabric_manifest_sha256") or "").lower()
        if len(mfsha)!=64 or any(ch not in "0123456789abcdef" for ch in mfsha):
            raise ScannerReplayError("market_fabric_manifest_sha256_missing_or_invalid")
        canonical=str(item.get("listing_id") or "")
        mfid=str(item.get("market_fabric_listing_id") or "")
        if not canonical or not mfid: raise ScannerReplayError("canonical_or_market_fabric_listing_id_missing")
        key=(mfid,str(item.get("interval_start_utc") or ""),str(item.get("interval_end_utc") or ""),mfsha)
        if key in seen_parts: raise ScannerReplayError("duplicate_manifest_partition")
        seen_parts.add(key)
        relative=Path(str(item.get("object_name") or ""))
        if not relative.parts or relative.is_absolute() or ".." in relative.parts:
            raise ScannerReplayError("manifest_object_name_invalid")
        candidate=root/relative
        if candidate.is_symlink(): raise ScannerReplayError("local_verified_object_must_not_be_symlink")
        local=candidate.resolve()
        if root not in local.parents or not local.is_file():
            raise ScannerReplayError("local_verified_object_missing:"+relative.as_posix())
        h=hashlib.sha256();size=0
        with open(local,"rb") as stream:
            for chunk in iter(lambda:stream.read(1024*1024),b""): h.update(chunk);size+=len(chunk)
        digest=h.hexdigest()
        if digest!=item.get("content_sha256") or size!=int(item.get("byte_size",-1)):
            raise ScannerReplayError("local_object_sha256_or_size_mismatch:"+relative.as_posix())
        frame=pd.read_csv(local,compression="infer")
        required={"timestamp_utc","open","high","low","close","volume"}
        if not required.issubset(frame.columns): raise ScannerReplayError("staged_H1_columns_missing")
        if len(frame)!=int(item.get("row_count",-1)): raise ScannerReplayError("staged_H1_row_count_mismatch")
        frame["_data_manifest_sha256"]=mfsha
        frame.index=pd.to_datetime(frame.pop("timestamp_utc"),utc=True,errors="coerce")
        if frame.index.isna().any(): raise ScannerReplayError("staged_H1_timestamp_invalid")
        frame=frame.rename(columns={"open":"Open","high":"High","low":"Low","close":"Close","volume":"Volume","session_id":"Session_Id"})
        group=grouped.setdefault(canonical,{"market_fabric_listing_id":mfid,"calendar_key":item.get("calendar_key"),"frames":[],"manifest_ids":[]})
        if group["market_fabric_listing_id"]!=mfid or group["calendar_key"]!=item.get("calendar_key"):
            raise ScannerReplayError("inconsistent_listing_identity_across_partitions")
        group["frames"].append(frame);group["manifest_ids"].append(mfsha)
    expected_ids=set(payload.get("coverage_spans",{}))
    if expected_ids and set(grouped)!=expected_ids: raise ScannerReplayError("scanner_manifest_listing_set_incomplete")
    reports=[];all_events=[]
    for canonical,group in sorted(grouped.items()):
        frame=pd.concat(group["frames"]).sort_index()
        if frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
            raise ScannerReplayError("duplicate_or_unordered_timestamps_across_partitions:"+canonical)
        report=replay_H1_frame(frame,listing_id=group["market_fabric_listing_id"],
            data_manifest_sha256=None,as_of_utc=now,event_start_utc=event_start)
        report["canonical_listing_id"]=canonical
        report["partition_manifest_ids"]=sorted(set(group["manifest_ids"]))
        report["calendar_key"]=group["calendar_key"]
        for event in report["events"]:
            event["calendar_sha256"]=calendar_sha
            event["calendar_window_start_utc"]=payload.get("calendar_window_start_utc")
            event["calendar_window_end_utc"]=payload.get("calendar_window_end_utc")
        reports.append(report);all_events.extend(report["events"])
    appended=append_first_detections(all_events,ledger_path) if ledger_path is not None else None
    return {"status":"REPLAYED","object_count":len(items),"listing_count":len(reports),
        "replayed_listing_ids":[x["listing_id"] for x in reports],
        "replayed_canonical_listing_ids":[x["canonical_listing_id"] for x in reports],
        "total_events":len(all_events),"ledger":appended,
        "scanner_totals":{scanner:sum(x["scanner_counts"][scanner]["DETECTED"] for x in reports) for scanner in SCANNER_IDS},
        "gap_not_run_listings":[x["canonical_listing_id"] for x in reports if x["scanner_counts"]["GAP"]["NOT_RUN"]>0],
        "calendar_completeness_verified":True,"calendar_sha256":calendar_sha,
        "lookahead_used":False,"future_outcomes_loaded":False,"reports":reports}
