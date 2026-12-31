"""Intraday VWAP and volume-at-price context for the TOP scanner.

Yahoo intraday bars are treated as delayed/indicative. Session VWAP resets by
exchange-local session date; a volume profile is built from recent 1-hour
bars. This module provides context only, never an independent scanner vote.
"""
from __future__ import annotations
import market_data_hub
from datetime import datetime, timezone
import numpy as np
import pandas as pd


def _intraday_frame(symbol, period="60d", interval="1h"):
    import yfinance as yf
    frame=market_data_hub.history(symbol,period=period,interval=interval,auto_adjust=True,timeout=15)
    if frame is None or frame.empty:
        raise ValueError("Yahoo intraday senza barre")
    frame=frame.rename(columns=str.title).dropna(subset=["High","Low","Close","Volume"])
    frame=frame[(frame["Volume"]>0)&(frame["High"]>=frame["Low"])]
    if len(frame)<20:
        raise ValueError("Barre intraday insufficienti per VWAP/Profile")
    stamp=pd.Timestamp(frame.index[-1])
    stamp=stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    age=max(0,(datetime.now(timezone.utc)-stamp.to_pydatetime()).total_seconds()/60)
    frame.attrs.update(stamp=stamp.strftime("%Y-%m-%d %H:%M UTC"),age_min=age)
    return frame


def calculate(frame, side, bins=48, max_age_minutes=180):
    """Calculate session VWAP and a recent volume-at-price profile from OHLCV."""
    side=str(side).upper()
    if side not in ("LONG","SHORT"):
        return {"available":False,"adjustment":0,"note":"direzione non valida"}
    d=frame.copy()
    d=d.dropna(subset=["High","Low","Close","Volume"])
    d=d[(d.Volume>0)&(d.High>=d.Low)]
    if len(d)<20:
        return {"available":False,"adjustment":0,"note":"storico intraday insufficiente"}
    stamp=pd.Timestamp(d.index[-1])
    stamp=stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
    age=float(d.attrs.get("age_min",max(0,(datetime.now(timezone.utc)-stamp.to_pydatetime()).total_seconds()/60)))
    if age>max_age_minutes:
        return {"available":False,"adjustment":0,"note":f"feed intraday datato ({age:.0f} min), escluso dalla conferma"}
    typical=(d.High+d.Low+d.Close)/3
    # Yahoo timestamps preserve exchange timezone where available; group by that
    # local date so VWAP restarts at each trading session.
    dates=pd.Index(d.index.date)
    last_date=dates[-1]
    current=d.loc[dates==last_date]
    current_typical=typical.loc[current.index]
    cum_vol=current.Volume.astype(float).cumsum()
    session_vwap=float((current_typical*current.Volume.astype(float)).sum()/cum_vol.iloc[-1])
    price=float(current.Close.iloc[-1])
    recent=d.tail(20*26)  # at most about 20 regular sessions of 1-hour bars
    recent_typical=typical.loc[recent.index].to_numpy(float)
    recent_volume=recent.Volume.to_numpy(float)
    low=float(recent.Low.min());high=float(recent.High.max())
    if not np.isfinite(low+high) or high<=low:
        return {"available":False,"adjustment":0,"note":"range prezzo non valido per Volume Profile"}
    edges=np.linspace(low,high,max(12,int(bins))+1)
    centers=(edges[:-1]+edges[1:])/2
    # Assign each bar's traded volume to its typical price. This is an OHLCV
    # approximation, not tick-by-tick exchange volume-at-price.
    slots=np.clip(np.digitize(recent_typical,edges)-1,0,len(centers)-1)
    profile=np.bincount(slots,weights=recent_volume,minlength=len(centers)).astype(float)
    poc_idx=int(profile.argmax());poc=float(centers[poc_idx])
    total=float(profile.sum());target=total*.70
    left=right=poc_idx;covered=float(profile[poc_idx])
    while covered<target and (left>0 or right<len(profile)-1):
        lv=profile[left-1] if left>0 else -1
        rv=profile[right+1] if right<len(profile)-1 else -1
        if rv>lv and right<len(profile)-1:right+=1;covered+=float(profile[right])
        elif left>0:left-=1;covered+=float(profile[left])
        else:break
    val=float(edges[left]);vah=float(edges[right+1])
    # Recent session VWAP slope is a directional clue only when not flat.
    sessions=[]
    for date in dict.fromkeys(dates[-min(len(d),26*5):]):
        mask=dates==date
        part=d.loc[mask]
        if len(part)>=3:
            tp=typical.loc[part.index]
            sessions.append(float((tp*part.Volume).sum()/part.Volume.sum()))
    slope=(sessions[-1]-sessions[-2]) if len(sessions)>=2 else 0.0
    dist=price-session_vwap
    dist_pct=dist/max(abs(price),1e-12)*100
    aligned=(dist>0 and slope>=0) if side=="LONG" else (dist<0 and slope<=0)
    opposed=(dist<0 and slope<0) if side=="LONG" else (dist>0 and slope>0)
    adjustment=2 if aligned else -2 if opposed else 0
    location=("sopra" if price>vah else "sotto" if price<val else "dentro") 
    note=(f"VWAP sessione {session_vwap:.3f}: prezzo {dist:+.3f} ({dist_pct:+.2f}%) "
          f"{'sopra' if dist>0 else 'sotto' if dist<0 else 'sulla'} VWAP; "
          f"profilo volume ~20 sessioni: POC {poc:.3f}, area 70% {val:.3f}–{vah:.3f} "
          f"(prezzo {location} area); VWAP {'in salita' if slope>0 else 'in discesa' if slope<0 else 'quasi piatta'}. "
          f"Conferma {side} {adjustment:+d}/2, contesto correlato e non voto autonomo.")
    return {"available":True,"adjustment":adjustment,"note":note,"price":price,
            "vwap":session_vwap,"vwap_distance":dist,"vwap_distance_pct":dist_pct,
            "vwap_slope":slope,"poc":poc,"vah":vah,"val":val,
            "profile_method":"typical-price × bar-volume approximation",
            "stamp":d.attrs.get("stamp",stamp.strftime("%Y-%m-%d %H:%M UTC")),"age_min":age}


def confirmation(symbol,side,frame=None):
    """Fetch or accept intraday OHLCV; fail closed when bars are stale."""
    try:
        data=frame if frame is not None else _intraday_frame(symbol)
        return calculate(data,side)
    except Exception as exc:
        return {"available":False,"adjustment":0,"note":f"VWAP/Profile non disponibili ({type(exc).__name__})"}
