"""Multi-timeframe trend/breakout scan with broad and confirmed setups."""
import market_data_hub
import csv
import logging, yaml
from pathlib import Path
import numpy as np
import pandas as pd
import yfinance as yf

_LAST_DIAGNOSTICS={}


def _load_premium_policy():
    try:
        path=Path(__file__).resolve().parent/"config"/"premium_us_trend.yaml"
        with path.open(encoding="utf-8") as stream:
            return yaml.safe_load(stream) or {}
    except Exception as exc:
        logging.warning("USA PREMIUM policy unavailable; safe defaults active: %s",type(exc).__name__)
        return {}


_PREMIUM_POLICY=_load_premium_policy()

def _get(symbol,period,interval):
    """Daily/weekly context from Yahoo; 5m/1h/1h prefer the append-only OHLCV ledger."""
    if interval in {"5m","1h","1h"}:
        try:
            from equity_history_provider import history as ledger_history
            frame=ledger_history(symbol,interval=interval,min_rows=8)
            if frame is not None and len(frame)>=8:
                frame=frame.rename(columns=str.title)
                cols=[c for c in ("Open","High","Low","Close","Volume") if c in frame]
                frame=frame[cols].apply(pd.to_numeric,errors="coerce").dropna()
                if len(frame)>=8:
                    frame.attrs["source"]=frame.attrs.get("source","USA append-only ledger")
                    return frame.iloc[:-1] if len(frame)>1 else frame
        except Exception as exc:
            logging.debug("Ledger trend feed %s/%s: %s",symbol,interval,type(exc).__name__)
    try:
        frame=market_data_hub.history(symbol,period=period,interval=interval,auto_adjust=False,timeout=12)
        if frame is not None and len(frame)>=8:
            frame=frame.rename(columns=str.title)
            cols=[c for c in ("Open","High","Low","Close","Volume") if c in frame]
            frame=frame[cols].apply(pd.to_numeric,errors="coerce").dropna()
            if len(frame)>=8:
                frame.attrs["source"]="Yahoo Finance (yfinance)"
                return frame.iloc[:-1] if len(frame)>1 else frame
    except Exception as exc:
        logging.debug("Yahoo trend feed %s/%s: %s",symbol,interval,type(exc).__name__)
    if interval=="1d":
        try:
            from market_data_fallback import daily_fallback
            frame=daily_fallback(symbol,min_rows=55)
            if frame is not None and len(frame)>=55:
                frame.attrs["source"]="Stooq EOD"
                return frame
        except Exception as exc:
            logging.debug("Stooq trend backup %s: %s",symbol,type(exc).__name__)
    if interval=="1wk":
        try:
            from market_data_fallback import daily_fallback
            daily_backup=daily_fallback(symbol,min_rows=300)
            if daily_backup is not None and len(daily_backup)>=300:
                weekly_backup=daily_backup.resample("W-FRI").agg({
                    "Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"
                }).dropna(subset=["Open","High","Low","Close"])
                if len(weekly_backup)>=52:
                    weekly_backup.attrs["source"]="Stooq EOD aggregated weekly"
                    return weekly_backup.iloc[:-1] if len(weekly_backup)>1 else weekly_backup
        except Exception as exc:
            logging.debug("Stooq weekly trend backup %s: %s",symbol,type(exc).__name__)
    return None


def premium_universe():
    """All canonical underlying tickers in the PREMIUM catalog, without truncation."""
    path = Path(__file__).resolve().parent / "data" / "premium_underlyings.csv"
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.DictReader(stream)
            symbols = [
                str(row.get("master_ticker") or "").strip().upper()
                for row in rows
                if str(row.get("master_ticker") or "").strip()
            ]
        return list(dict.fromkeys(symbols))
    except Exception as exc:
        logging.warning("PREMIUM underlying catalog unavailable: %s", type(exc).__name__)
        return []


def configured_universe():
    """Complete configured universe in stable order, including commodities."""
    try:
        with open("config.yaml", encoding="utf-8") as stream:
            cfg = yaml.safe_load(stream) or {}
        return list(dict.fromkeys(
            cfg.get("watchlist_it", []) + cfg.get("watchlist_us", []) + cfg.get("watchlist_commodities", [])
        ))
    except Exception as exc:
        logging.warning("Trend watchlists unavailable: %s", type(exc).__name__)
        return []


def _select_universe(cfg,market="ALL"):
    """Keep the default cross-market universe; allow a focused US PREMIUM pass."""
    if str(market).upper() in {"US","USA","PREMIUM_US"}:
        key=_PREMIUM_POLICY.get("universe",{}).get("source_key","watchlist_us")
        if key not in {"watchlist_us"}:
            key="watchlist_us"
        return list(dict.fromkeys(cfg.get(key,[])))
    return list(dict.fromkeys(cfg.get("watchlist_it",[])+cfg.get("watchlist_us",[])+cfg.get("watchlist_commodities",[])))


def _priority_key(item):
    """Rank trendline phase using the canonical USA PREMIUM policy thresholds."""
    distance=abs(float(item.get("distance",99))) if item.get("distance") is not None else 99.0
    age=item.get("age")
    phases={x.get("name"):x for x in _PREMIUM_POLICY.get("ranking",{}).get("phases",[]) if isinstance(x,dict)}
    fresh=phases.get("fresh_confirmed_break",{})
    pre=phases.get("near_prebreak",{})
    partial=phases.get("fresh_break_partial",{})
    confirmed_other=phases.get("other_confirmed",{})
    watch=phases.get("watch",{})
    if item.get("confirmed") and age is not None and age<=fresh.get("max_daily_bars_since_cross",2) and distance<=fresh.get("max_distance_pct",2.5):
        phase=fresh.get("priority",1)
    elif item.get("prebreak") and distance<=pre.get("max_distance_pct",1.25):
        phase=pre.get("priority",2)
    elif item.get("fresh_break") and age is not None and age<=partial.get("max_daily_bars_since_cross",3) and distance<=partial.get("max_distance_pct",2.5):
        phase=partial.get("priority",3)
    elif item.get("confirmed"):
        phase=confirmed_other.get("priority",4)
    elif item.get("prebreak"):
        phase=watch.get("priority",5)
    else:
        phase=watch.get("priority",5)+1
    return (int(phase),-int(item.get("score",0)),distance,age if age is not None else 999)

def _pct(series,bars=1):
    return float((series.iloc[-1]/series.iloc[-1-bars]-1)*100) if series is not None and len(series)>bars else None

def _rsi(series,period=14):
    delta=series.diff(); gain=delta.clip(lower=0).ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    loss=(-delta.clip(upper=0)).ewm(alpha=1/period,adjust=False,min_periods=period).mean()
    if len(loss) and loss.iloc[-1]==0:return 100.0
    val=100-100/(1+gain/loss.replace(0,np.nan))
    return float(val.iloc[-1]) if len(val) and pd.notna(val.iloc[-1]) else None

def _vol(frame):
    if frame is None or len(frame)<5:return None
    avg=float(frame.Volume.iloc[:-1].tail(20).mean())
    return float(frame.Volume.iloc[-1]/avg) if avg>0 else None

def _trendline(frame,side):
    """Fit a descending resistance (LONG) or ascending support (SHORT)."""
    d=frame.tail(60); col="High" if side=="LONG" else "Low"
    values=d[col].to_numpy(float); piv=[]
    for i in range(2,len(values)-2):
        neighborhood=values[i-2:i+3]; neighbors=np.r_[neighborhood[:2],neighborhood[3:]]
        if values[i]>neighbors.max() if side=="LONG" else values[i]<neighbors.min():
            piv.append((i,float(values[i])))
    piv=piv[-6:]
    # Two clean swing points are enough for a provisional line; previously
    # three were required, which silently dropped valid names such as STLAM.
    if len(piv)>=2:
        x=np.array([p[0] for p in piv]); y=np.array([p[1] for p in piv])
        m,b=np.polyfit(x,y,1)
    else:
        # Fallback: robust linear fit of the last ~30 daily highs/lows.
        sample=values[-30:]; x=np.arange(len(sample))
        m,b=np.polyfit(x,sample,1); b=b-(len(values)-len(sample))*m
    if (side=="LONG" and m>=0) or (side=="SHORT" and m<=0):return None
    now=len(values)-1
    line=float(m*now+b); close=d.Close.to_numpy(float)
    above=close>m*np.arange(len(close))+b if side=="LONG" else close<m*np.arange(len(close))+b
    held=bool(above[-1])
    distance=(close[-1]-line)/max(abs(line),1e-9)*100 if side=="LONG" else (line-close[-1])/max(abs(line),1e-9)*100
    # Age is measured from the most recent actual crossing, not the current
    # held candle (the old loop always returned zero for every held breakout).
    age=None; crossed=False
    for k in range(len(close)-1,0,-1):
        if side=="LONG": transition=(not above[k-1]) and above[k]
        else: transition=(not above[k-1]) and above[k]
        if transition:
            age=len(close)-1-k; crossed=(age==0); break
    return {"cross":crossed,"held":held,"distance":float(distance),"age_bars":age,"slope":float(m),"level":line}


def _break(df,side):
    """Compatibility helper: reports a recent daily trendline crossing."""
    trend=_trendline(df,side)
    if not trend:return False,0.0,None
    return bool(trend["cross"]),float(trend["distance"]),0 if trend["cross"] else None

def _benchmark(symbol):
    if symbol.endswith(".MI"):return "FTSEMIB.MI","FTSE MIB (indice cash, proxy del future)"
    if symbol.endswith((".PA",".AS",".DE",".F")):return "^GDAXI","DAX (indice proxy; future non sempre disponibile nel feed)"
    if symbol.endswith("=F"):return symbol,"future della stessa materia prima"
    if symbol in {"NVDA","AMD","AVGO","MU","INTC","ASPI","LAES","QTEX","QCLS"}:return "NQ=F","Nasdaq-100 future"
    return "ES=F","S&P 500 future"

def _market_context(symbol,cache):
    ticker,label=_benchmark(symbol)
    if ticker not in cache:
        f=_get(ticker,"5d","1h")
        cache[ticker]=_pct(f.Close,4) if f is not None else None
    change=cache[ticker]
    return ticker,label,change

def _scanner_benchmarks(daily, f15, f5, h1, side, trendline_distance):
    """Reuse scanner logic on already-fetched frames; no duplicate universe scan."""
    sign = 1 if side == "LONG" else -1
    feedback = {}
    explanations = {}

    # 1) Structural pressure: price is approaching an unbroken line and short TFs lean into it.
    proximity = abs(float(trendline_distance)) <= 2.5
    p15 = _pct(f15.Close, 4) if f15 is not None and len(f15) > 5 else None
    p5 = _pct(f5.Close, 3) if f5 is not None and len(f5) > 4 else None
    pressure = any(v is not None and sign * v > 0 for v in (p15, p5))
    feedback["Trendline"] = bool(proximity and pressure)
    explanations["Trendline"] = (
        f"linea a {abs(float(trendline_distance)):.2f}% e pressione breve coerente"
        if feedback["Trendline"] else "linea non abbastanza vicina o pressione breve non concorde"
    )

    # 2) Candles scanner: prefer the upper 4h/60m pattern; lower TF may refine it.
    candle_ok = False
    candle_name = "nessun pattern direzionale confermato"
    try:
        h4 = h1.resample("4h").agg({"Open":"first","High":"max","Low":"min","Close":"last","Volume":"sum"}).dropna().iloc[:-1] if h1 is not None else None
        high_patterns = []
        for frame in (h4, h1):
            if frame is not None and len(frame) >= 4:
                pat = _pattern(frame)
                if pat and pat.get("side") == side:
                    high_patterns.append(pat.get("name", "pattern"))
        candle_ok = bool(high_patterns)
        if high_patterns:
            candle_name = ", ".join(dict.fromkeys(high_patterns))
        elif f15 is not None and len(f15) >= 4:
            pat = _pattern(f15)
            if pat and pat.get("side") == side:
                candle_name = f"{pat.get('name')} (1h, conferma secondaria)"
    except Exception:
        candle_ok = False
    feedback["Candles"] = candle_ok
    explanations["Candles"] = candle_name

    # 3) Ichimoku Cloud daily: price and Tenkan/Kijun aligned on the requested side.
    cloud_ok = False
    cloud_note = "Cloud non allineata"
    try:
        hi, lo, close = daily.High, daily.Low, daily.Close
        ten = (hi.rolling(9).max() + lo.rolling(9).min()) / 2
        kij = (hi.rolling(26).max() + lo.rolling(26).min()) / 2
        span_a = (ten + kij) / 2
        span_b = (hi.rolling(52).max() + lo.rolling(52).min()) / 2
        top = max(float(span_a.shift(26).iloc[-1]), float(span_b.shift(26).iloc[-1]))
        bottom = min(float(span_a.shift(26).iloc[-1]), float(span_b.shift(26).iloc[-1]))
        price = float(close.iloc[-1])
        aligned = (price > top and float(ten.iloc[-1]) > float(kij.iloc[-1])) if side == "LONG" else (price < bottom and float(ten.iloc[-1]) < float(kij.iloc[-1]))
        cloud_ok = bool(np.isfinite(top) and np.isfinite(bottom) and aligned)
        cloud_note = f"prezzo {'sopra' if side == 'LONG' else 'sotto'} Kumo e Tenkan/Kijun coerenti" if cloud_ok else f"prezzo/Kumo o Tenkan-Kijun non pienamente concordi"
    except Exception:
        pass
    feedback["Cloud"] = cloud_ok
    explanations["Cloud"] = cloud_note

    # 4) Bands hourly: price on the directional side of BB/Keltner midlines,
    # with channel width expanding (squeeze alone is neutral, never directional).
    bands_ok = False
    bands_note = "bande senza espansione direzionale"
    try:
        close = h1.Close
        high, low = h1.High, h1.Low
        bb_mid = close.rolling(20).mean()
        bb_std = close.rolling(20).std(ddof=0)
        bb_up, bb_dn = bb_mid + 2 * bb_std, bb_mid - 2 * bb_std
        tr = pd.concat([high-low, (high-close.shift()).abs(), (low-close.shift()).abs()], axis=1).max(axis=1)
        atr = tr.rolling(20).mean()
        kc_mid = close.ewm(span=20, adjust=False).mean()
        kc_up, kc_dn = kc_mid + 1.5*atr, kc_mid - 1.5*atr
        width = (bb_up-bb_dn) / bb_mid.abs().replace(0, np.nan)
        price = float(close.iloc[-1])
        directional = (price > float(bb_mid.iloc[-1]) and price > float(kc_mid.iloc[-1]) and bb_mid.iloc[-1] > bb_mid.iloc[-3]) if side == "LONG" else (price < float(bb_mid.iloc[-1]) and price < float(kc_mid.iloc[-1]) and bb_mid.iloc[-1] < bb_mid.iloc[-3])
        expanding = float(width.iloc[-1]) > float(width.iloc[-3])
        bands_ok = bool(len(h1) >= 25 and np.isfinite(width.iloc[-1]) and directional and expanding)
        bands_note = "Bollinger/Keltner orientate e ampiezza in espansione" if bands_ok else "direzione o espansione delle bande non confermata"
    except Exception:
        pass
    feedback["Bands"] = bands_ok
    explanations["Bands"] = bands_note

    positives = sum(bool(v) for v in feedback.values())
    return {"feedback": feedback, "feedback_count": positives, "feedback_total": 4,
            "feedback_4of4": positives == 4, "feedback_notes": explanations,
            "pressure": pressure, "proximity": proximity}


def _is_fresh_break(tl):
    """Only treat a held daily trendline break from the last two sessions as fresh."""
    if not tl or not tl.get("held"):
        return False
    age = tl.get("age_bars")
    distance = tl.get("distance")
    return age is not None and age <= 2 and distance is not None and 0 <= distance <= 5.5


def _select_scan_results(items, max_results=60, min_confirmed=5, side="ALL"):
    """Prioritize actionable pre-break formations, then partial and confirmed breaks."""
    side = str(side or "ALL").upper()
    eligible = [item for item in items if side == "ALL" or str(item.get("side", "")).upper() == side]
    unique = {}
    for item in eligible:
        symbol = item.get("symbol")
        if not symbol:
            continue
        key = symbol
        previous = unique.get(key)
        phase_rank = lambda value: 0 if value.get("prebreak") else 1 if value.get("fresh_break") and not value.get("confirmed") else 2
        if previous is None or phase_rank(item) < phase_rank(previous):
            unique[key] = item

    def ranked(values):
        # Weaker formations first; nearest line and strongest evidence appear last.
        return sorted(values, key=_priority_key, reverse=True)

    prebreak = ranked(x for x in unique.values() if x.get("prebreak"))
    partial = ranked(
        x for x in unique.values()
        if not x.get("confirmed") and not x.get("prebreak") and x.get("fresh_break")
    )
    confirmed = ranked(x for x in unique.values() if x.get("confirmed"))
    # Formations always precede completed breakouts in /trend.
    return (prebreak + partial + confirmed)[:max(0, int(max_results))]


def scan(max_results=60, market="ALL", side="ALL", symbols=None):
    global _LAST_DIAGNOSTICS
    try:
        with open("config.yaml", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}
        universe = list(dict.fromkeys(symbols)) if symbols is not None else _select_universe(cfg, market)
    except Exception:
        universe = []
    out = []
    bench_cache = {}
    diag = {
        "universe": len(universe), "market": str(market).upper(),
        "daily_missing": 0, "intraday_missing": 0, "short_history": 0,
        "invalid_indicators": 0, "no_trendline": 0,
        "stlam_seen": "STLAM.MI" in universe,
    }
    for ticker in universe:
        daily = _get(ticker, "3mo", "1d")
        if daily is None:
            diag["daily_missing"] += 1
            continue
        if len(daily) < 30:
            diag["short_history"] += 1
            continue
        # Avoid expensive Weekly/intraday requests for symbols without a
        # fresh trendline break or a documented near-prebreak setup.
        candidate_trendlines = {}
        for candidate_side in ("LONG", "SHORT"):
            candidate_line = _trendline(daily, candidate_side)
            if candidate_line is None:
                diag["no_trendline"] += 1
                continue
            candidate_fresh = _is_fresh_break(candidate_line)
            phases = _PREMIUM_POLICY.get("ranking", {}).get("phases", [])
            prebreak_policy = next((p for p in phases if p.get("name") == "near_prebreak"), {})
            max_prebreak_distance = float(prebreak_policy.get("max_distance_pct", 1.25))
            candidate_near = (
                not candidate_line["held"]
                and abs(candidate_line["distance"]) <= max_prebreak_distance
            )
            if candidate_fresh or candidate_near:
                candidate_trendlines[candidate_side] = (candidate_line, candidate_fresh, candidate_near)
        if not candidate_trendlines:
            continue
        weekly = _get(ticker, "5y", "1wk")
        weekly_return = _pct(weekly.Close, 12) if weekly is not None and len(weekly) > 12 else None
        weekly_min = _PREMIUM_POLICY.get("timeframes", {}).get("weekly", {}).get("minimum_complete_bars", 52)
        weekly_available = weekly is not None and len(weekly) >= weekly_min and weekly_return is not None
        weekly_close = float(weekly.Close.iloc[-1]) if weekly_available else None
        weekly_ema20 = float(weekly.Close.ewm(span=20, adjust=False).mean().iloc[-1]) if weekly_available else None
        weekly_ema50 = float(weekly.Close.ewm(span=50, adjust=False).mean().iloc[-1]) if weekly_available else None
        close = daily.Close
        price = float(close.iloc[-1])
        day = _pct(close)
        macro_return = _pct(close, 42)
        ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
        ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
        long_stack = price > ema20 > ema50
        short_stack = price < ema20 < ema50
        weekly_long = bool(weekly_available and weekly_return > 0 and weekly_close > weekly_ema20 > weekly_ema50)
        weekly_short = bool(weekly_available and weekly_return < 0 and weekly_close < weekly_ema20 < weekly_ema50)
        rsi = _rsi(close)
        vd = _vol(daily)
        if daily.attrs.get("source") == "Stooq EOD":
            f15 = f5 = None
        else:
            f15 = _get(ticker, "5d", "1h")
            f5 = _get(ticker, "2d", "5m")
        if f15 is None or f5 is None:
            diag["intraday_missing"] += 1
            # EOD-only data can never prove a live trendline break.
            continue
        c15 = _pct(f15.Close, 4)
        c5 = _pct(f5.Close, 3)
        v15 = _vol(f15)
        v5 = _vol(f5)
        if None in (day, macro_return, rsi, vd, c15, c5, v15, v5):
            diag["invalid_indicators"] += 1
            continue
        e15 = f15.Close.ewm(span=20, adjust=False).mean()
        e5 = f5.Close.ewm(span=20, adjust=False).mean()
        direction15 = 1 if f15.Close.iloc[-1] > e15.iloc[-1] else -1
        direction5 = 1 if f5.Close.iloc[-1] > e5.iloc[-1] else -1
        for current_side in ("LONG", "SHORT"):
            if current_side not in candidate_trendlines:
                continue
            tl, fresh_break, near_prebreak = candidate_trendlines[current_side]
            sign = 1 if current_side == "LONG" else -1
            macro = macro_return is not None and sign * macro_return > 0 and (long_stack if sign > 0 else short_stack)
            micro15 = sign * c15 > 0 and direction15 == sign
            micro5 = sign * c5 > 0 and direction5 == sign
            micro1 = None
            f1 = _get(ticker, "1d", "1m")
            if f1 is not None and len(f1) >= 8:
                c1 = _pct(f1.Close, 3)
                micro1 = (
                    c1 is not None and sign * c1 > 0
                    and (1 if f1.Close.iloc[-1] > f1.Close.ewm(span=9, adjust=False).mean().iloc[-1] else -1) == sign
                )
            volume = v15 >= 1.15 or v5 >= 1.15 or vd >= 1.4
            h1 = _get(ticker, "10d", "1h")
            cloud_daily = daily if len(daily) >= 80 else _get(ticker, "1y", "1d")
            scanner_bench = _scanner_benchmarks(
                cloud_daily if cloud_daily is not None else daily, f15, f5, h1, current_side, tl["distance"]
            )
            bt, bl, bc = _market_context(ticker, bench_cache)
            market_support = bc is not None and sign * bc > 0
            weekly_side_aligned = weekly_long if current_side == "LONG" else weekly_short
            weekly_side_conflict = bool(weekly_available and not weekly_side_aligned)
            confirmations = sum((
                bool(macro), bool(weekly_available and weekly_side_aligned),
                bool(micro15), bool(micro5), micro1 is True, bool(volume), bool(market_support),
            ))
            confirmed = (
                fresh_break and macro and not weekly_side_conflict
                and micro15 and micro5 and micro1 is True and volume and market_support
            )
            developing = (
                fresh_break and not weekly_side_conflict and confirmations >= 2
                and (micro15 or micro5 or micro1 is True)
            )
            phases = _PREMIUM_POLICY.get("ranking", {}).get("phases", [])
            prebreak_policy = next((p for p in phases if p.get("name") == "near_prebreak"), {})
            min_prebreak_feedback = int(prebreak_policy.get("minimum_scanner_feedback", 2))
            prebreak = (
                near_prebreak and not tl["held"] and not weekly_side_conflict
                and bool(scanner_bench.get("pressure"))
                and scanner_bench.get("feedback_count", 0) >= min_prebreak_feedback
            )
            if not (confirmed or developing or prebreak):
                continue
            missing = []
            if not macro:
                missing.append("trend Daily 2 mesi")
            if not weekly_available:
                missing.append("contesto Weekly")
            elif not weekly_side_aligned:
                missing.append("allineamento Weekly")
            if not micro15:
                missing.append("1h")
            if not micro5:
                missing.append("5m")
            if micro1 is not True:
                missing.append("1m")
            if not volume:
                missing.append("volume")
            if not market_support:
                missing.append("mercato guida")
            if prebreak:
                missing.insert(0, "superamento e mantenimento della trendline")
            tier = (
                "PRE-BREAKOUT IN FORMAZIONE"
                if prebreak
                else "BREAKOUT CONFERMATO"
                if confirmed
                else "ROTTURA RECENTE — CONFERME INCOMPLETE"
            )
            score = int(np.clip(
                30 + confirmations * 8 + scanner_bench["feedback_count"] * 3
                + (5 if fresh_break else 0) + (4 if macro else 0)
                + (5 if weekly_side_aligned else -5 if weekly_side_conflict else 0)
                + (5 if market_support else 0),
                30, 98,
            ))
            if bc is not None and sign * bc < 0:
                score = max(25, score - 5)
            out.append(dict(
                symbol=ticker, side=current_side, tier=tier, confirmed=confirmed,
                score=score, price=price, daily=macro_return, day_change=day,
                c15=c15, c5=c5, c1=_pct(f1.Close, 3) if f1 is not None and len(f1) > 3 else None,
                vday=vd, v15=v15, v5=v5, rsi=rsi, trendline=tl["level"],
                distance=tl["distance"], age=tl["age_bars"], macro=macro,
                H1=micro15, m5=micro5, m1=micro1, volume=volume,
                benchmark=bt, benchmark_label=bl, benchmark_change=bc,
                benchmark_support=market_support, timestamp=str(daily.index[-1])[:16],
                fresh_break=fresh_break, prebreak=prebreak,
                feedback_count=scanner_bench["feedback_count"], feedback_total=4,
                feedback_4of4=scanner_bench["feedback_4of4"],
                feedback=scanner_bench["feedback"], feedback_notes=scanner_bench["feedback_notes"],
                missing_confirmations=missing,
                intraday_sources={
                    "5m": f5.attrs.get("source", "n/d"),
                    "1h": f15.attrs.get("source", "n/d"),
                    "1h": h1.attrs.get("source", "n/d") if h1 is not None else "n/d",
                },
                daily_source=daily.attrs.get("source", "Yahoo Finance (yfinance)"),
                weekly_return=weekly_return, weekly_available=weekly_available,
                weekly_aligned=weekly_side_aligned,
                weekly_source=weekly.attrs.get("source", "Yahoo Finance (yfinance)") if weekly is not None else "n/d",
                # Keep the exact closed candles used by the scan so Telegram can
                # render a chart without a second market-data request.
                chart_daily=daily.tail(80).copy(),
                chart_intraday=f15.tail(72).copy(),
            ))
    selected = _select_scan_results(out, max_results=max_results, min_confirmed=5, side=side)
    diag["confirmed_candidates"] = sum(1 for x in out if x["confirmed"] and (str(side).upper() == "ALL" or x["side"] == str(side).upper()))
    diag["partial_candidates"] = sum(1 for x in selected if not x["confirmed"])
    _LAST_DIAGNOSTICS = diag
    return selected

def format_report(items, market="ALL"):
    premium = str(market).upper() in {"US", "USA", "PREMIUM", "PREMIUM_US"}
    title = "📈 /TREND USA PREMIUM" if premium else "📈 /TREND"
    if not items:
        return title + "\nNessuna formazione o rottura con prezzo e condizioni operative verificabili."
    lines = [
        title,
        "Priorità: formazioni → rotture recenti → breakout confermati.",
        "",
    ]
    prebreak = [x for x in items if x.get("prebreak")]
    partial = [x for x in items if not x.get("confirmed") and not x.get("prebreak")]
    confirmed = [x for x in items if x.get("confirmed")]

    def render_candidate(x, phase):
        marker = "🟡" if x["side"] == "LONG" else "🔴"
        direction = "sopra la resistenza" if x["side"] == "LONG" else "sotto il supporto"
        c15 = f"{x['c15']:+.2f}%" if x.get("c15") is not None else None
        c5 = f"{x['c5']:+.2f}%" if x.get("c5") is not None else None
        v15 = f"{x['v15']:.2f}x" if x.get("v15") is not None else None
        v5 = f"{x['v5']:.2f}x" if x.get("v5") is not None else None
        lines.append(f"{marker} *{x['symbol']} — {x['side']} | {phase}*")
        lines.append(f"Prezzo {x['price']:.3f} · trendline {x['trendline']:.3f} · distanza {x['distance']:+.2f}%")
        if c15 is not None and c5 is not None:
            lines.append(f"Pressione breve: 1h {c15} · 5m {c5}")
        if v15 is not None and v5 is not None:
            lines.append(f"Volumi relativi: 1h {v15} · 5m {v5}")
        if x.get("weekly_available"):
            lines.append("Weekly: " + ("allineato" if x.get("weekly_aligned") else "in conflitto"))
        if x.get("benchmark_label") and x.get("benchmark_change") is not None:
            lines.append(
                f"Mercato guida: {x['benchmark_label']} — "
                + ("sostiene" if x.get("benchmark_support") else "non sostiene")
            )
        positive = [name for name, ok in x.get("feedback", {}).items() if ok]
        if positive:
            lines.append("Conferme presenti: " + ", ".join(positive))
        missing = list(x.get("missing_confirmations", []))
        if missing:
            lines.append("Da attendere/verificare: " + ", ".join(missing))
        if x.get("rsi") is not None and (
            (x["side"] == "LONG" and x["rsi"] > 70)
            or (x["side"] == "SHORT" and x["rsi"] < 30)
        ):
            lines.append("Attenzione: RSI in zona estrema; aumenta il rischio di ritracciamento o rimbalzo.")
        if x.get("prebreak"):
            lines.append(f"Condizione d'innesco: chiusura e mantenimento {direction} a {x['trendline']:.3f}.")
        elif x.get("confirmed"):
            lines.append("Rottura mantenuta e conferme richieste presenti.")
        else:
            age = "oggi" if x.get("age") == 0 else "nelle sedute recenti"
            lines.append(f"Rottura avvenuta {age}, ma non tutte le conferme sono presenti.")
        lines.append("")

    if prebreak:
        lines.append("🟡 ROTTURE IN CORSO DI FORMAZIONE")
        for item in prebreak:
            render_candidate(item, "PRE-BREAKOUT")

    if partial:
        lines.append("🟠 ROTTURE RECENTI, ANCORA DA CONFERMARE")
        for item in partial:
            render_candidate(item, "ROTTURA PARZIALE")
    if confirmed:
        lines.append("🟢 BREAKOUT CONFERMATI")
        for item in confirmed:
            render_candidate(item, "CONFERMATO")
    return "\n".join(lines)

def scan_recent_breakouts(limit=30, market="ALL", side="ALL", symbols=None):
    """Find only held, volume-backed intraday crosses aligned across 1h/1h/5m/1m and market guide."""
    try:
        with open("config.yaml", encoding="utf-8") as fh:
            cfg = yaml.safe_load(fh) or {}
        universe = list(dict.fromkeys(symbols)) if symbols is not None else (
            _select_universe(cfg, market) if str(market).upper() in {"US", "USA", "PREMIUM_US"}
            else list(dict.fromkeys(cfg.get("watchlist_it", []) + cfg.get("watchlist_us", []) + cfg.get("watchlist_commodities", [])))
        )
    except Exception:
        universe = []
    symbols = universe
    sides = [str(side).upper()] if str(side).upper() in {"LONG", "SHORT"} else ["LONG", "SHORT"]
    found = []
    for symbol in symbols:
        daily = _get(symbol, "3mo", "1d")
        if daily is None or len(daily) < 35:
            continue
        for current_side in sides:
            tl = _trendline(daily, current_side)
            if not tl or tl.get("age_bars") is None or tl["age_bars"] > 2 or abs(tl["distance"]) > 5.5:
                continue
            sign = 1 if current_side == "LONG" else -1
            f1 = _get(symbol, "1d", "1m")
            f5 = _get(symbol, "2d", "5m")
            f15 = _get(symbol, "5d", "1h")
            if f1 is None or f5 is None or f15 is None or len(f1) < 65:
                continue
            price = float(f1.Close.iloc[-1])
            last_hour = f1.tail(60)
            pct_hour = _pct(last_hour.Close, min(59, len(last_hour) - 1))
            pct1 = _pct(f1.Close, 14)
            pct15 = _pct(f15.Close, 3)
            pct5 = _pct(f5.Close, 11)
            level = tl["level"]
            closes = pd.to_numeric(last_hour.Close, errors="coerce").dropna().to_numpy(float)
            crossed = any(
                (closes[i - 1] <= level and closes[i] > level)
                if current_side == "LONG"
                else (closes[i - 1] >= level and closes[i] < level)
                for i in range(1, len(closes))
            )
            held = price > level if current_side == "LONG" else price < level
            volume = _vol(f1)
            bt, bl, bc = _market_context(symbol, {})
            aligned = all(
                value is not None and sign * value > 0
                for value in (pct_hour, pct15, pct5, pct1)
            )
            if not (crossed and held and aligned and volume is not None and volume >= 1.15 and bc is not None and sign * bc > 0):
                continue
            found.append({
                "symbol": symbol, "side": current_side, "price": price, "level": level,
                "distance": tl["distance"], "hour": pct_hour, "H1": pct15,
                "m5": pct5, "m1": pct1,
                "stance": "rialzista" if current_side == "LONG" else "ribassista",
                "crossed": crossed, "time": str(last_hour.index[-1])[:16],
                "volume": volume, "benchmark": bt, "benchmark_label": bl,
                "benchmark_change": bc,
                # Reuse the closed frames already checked by the intraday scanner.
                "chart_daily": daily.tail(80).copy(),
                "chart_intraday": f15.tail(72).copy(),
            })
    # The strongest confirmations are shown last.
    found.sort(key=lambda x: (x["volume"], abs(x["hour"]), abs(x["H1"]), abs(x["m5"]), abs(x["m1"])))
    return found[:limit]

def format_recent_breakouts(items):
    if not items:
        return "Nessuna rottura intraday pienamente confermata nell'ultima ora; servono cross mantenuto, direzione concorde 1h/1h/5m/1m, volume e mercato guida."
    lines = [
        "🚨 *ROTTURE INTRADAY CONFERMATE — ultima ora*",
        "Cross Daily verificato candela per candela, prezzo ancora oltre la trendline, volumi relativi almeno 1,15x e mercato guida concorde.",
    ]
    for x in items:
        lines += [
            "",
            f"*{x['symbol']} — breakout {x['side']}*",
            f"PREZZO {x['price']:.3f} | trendline {x['level']:.3f} | distanza {x['distance']:+.2f}%",
            f"Ultima ora {x['hour']:+.2f}% · 1h {x['H1']:+.2f}% · 5m {x['m5']:+.2f}% · 1m {x['m1']:+.2f}%",
            f"Volume relativo 1m {x['volume']:.2f}x",
            f"Mercato guida: {x['benchmark_label']} ({x['benchmark']}) {x['benchmark_change']:+.2f}%",
            f"Ultimo aggiornamento: {x['time']}",
        ]
    return "\n".join(lines)


def scan_premium_recent_breakouts(limit=30, side="ALL"):
    """Fallback for /trend: retain recent daily breaks even when intraday confirmation is incomplete.

    A closed daily trendline cross held beyond the line for at most two sessions
    is reportable as a partial break. Intraday, weekly, volume and benchmark
    evidence determine confirmation status; missing feeds never erase the
    underlying recent-break candidate.
    """
    symbols = premium_universe()
    if not symbols:
        return []

    side = str(side or "ALL").upper()
    sides = [side] if side in {"LONG", "SHORT"} else ["LONG", "SHORT"]
    found = []
    for symbol in symbols:
        daily = _get(symbol, "3mo", "1d")
        if daily is None or len(daily) < 30:
            continue
        candidate_lines = {
            current_side: line
            for current_side in sides
            for line in [_trendline(daily, current_side)]
            if _is_fresh_break(line)
        }
        if not candidate_lines:
            continue
        close = daily.Close
        price = float(close.iloc[-1])
        day = _pct(close)
        macro_return = _pct(close, 42)
        ema20 = close.ewm(span=20, adjust=False).mean().iloc[-1]
        ema50 = close.ewm(span=50, adjust=False).mean().iloc[-1]
        long_stack = price > ema20 > ema50
        short_stack = price < ema20 < ema50
        rsi = _rsi(close)
        vd = _vol(daily)

        weekly = _get(symbol, "5y", "1wk")
        weekly_return = _pct(weekly.Close, 12) if weekly is not None and len(weekly) > 12 else None
        weekly_min = _PREMIUM_POLICY.get("timeframes", {}).get("weekly", {}).get("minimum_complete_bars", 52)
        weekly_available = weekly is not None and len(weekly) >= weekly_min and weekly_return is not None
        weekly_close = float(weekly.Close.iloc[-1]) if weekly_available else None
        weekly_ema20 = float(weekly.Close.ewm(span=20, adjust=False).mean().iloc[-1]) if weekly_available else None
        weekly_ema50 = float(weekly.Close.ewm(span=50, adjust=False).mean().iloc[-1]) if weekly_available else None

        f15 = _get(symbol, "5d", "1h")
        f5 = _get(symbol, "2d", "5m")
        f1 = _get(symbol, "1d", "1m")
        c15 = _pct(f15.Close, 4) if f15 is not None and len(f15) > 5 else None
        c5 = _pct(f5.Close, 3) if f5 is not None and len(f5) > 4 else None
        c1 = _pct(f1.Close, 3) if f1 is not None and len(f1) > 3 else None
        v15 = _vol(f15)
        v5 = _vol(f5)
        direction15 = (1 if f15.Close.iloc[-1] > f15.Close.ewm(span=20, adjust=False).mean().iloc[-1] else -1) if f15 is not None and len(f15) >= 20 else None
        direction5 = (1 if f5.Close.iloc[-1] > f5.Close.ewm(span=20, adjust=False).mean().iloc[-1] else -1) if f5 is not None and len(f5) >= 20 else None
        direction1 = (1 if f1.Close.iloc[-1] > f1.Close.ewm(span=9, adjust=False).mean().iloc[-1] else -1) if f1 is not None and len(f1) >= 9 else None
        bt, bl, bc = _market_context(symbol, {})
        volume = bool((v15 is not None and v15 >= 1.15) or (v5 is not None and v5 >= 1.15) or (vd is not None and vd >= 1.4))

        for current_side, tl in candidate_lines.items():
            sign = 1 if current_side == "LONG" else -1
            macro = macro_return is not None and sign * macro_return > 0 and (long_stack if sign > 0 else short_stack)
            micro15 = c15 is not None and sign * c15 > 0 and direction15 == sign
            micro5 = c5 is not None and sign * c5 > 0 and direction5 == sign
            micro1 = c1 is not None and sign * c1 > 0 and direction1 == sign
            weekly_aligned = bool(
                weekly_available and weekly_return is not None and sign * weekly_return > 0
                and (weekly_close > weekly_ema20 > weekly_ema50 if sign > 0 else weekly_close < weekly_ema20 < weekly_ema50)
            )
            weekly_conflict = bool(weekly_available and not weekly_aligned)
            market_support = bc is not None and sign * bc > 0
            confirmed = bool(
                macro and weekly_aligned and not weekly_conflict and micro15
                and micro5 and micro1 and volume and market_support
            )

            missing = []
            if not macro:
                missing.append("trend Daily 2 mesi")
            if not weekly_available:
                missing.append("contesto Weekly")
            elif not weekly_aligned:
                missing.append("allineamento Weekly")
            if not micro15:
                missing.append("1h")
            if not micro5:
                missing.append("5m")
            if not micro1:
                missing.append("1m")
            if not volume:
                missing.append("volume")
            if not market_support:
                missing.append("mercato guida")

            found.append({
                "symbol": symbol, "side": current_side,
                "tier": "BREAKOUT CONFERMATO" if confirmed else "ROTTURA RECENTE — CONFERME INCOMPLETE",
                "confirmed": confirmed, "prebreak": False, "fresh_break": True,
                "score": 70 if confirmed else 45, "price": price, "daily": macro_return,
                "day_change": day, "c15": c15, "c5": c5, "c1": c1,
                "vday": vd, "v15": v15, "v5": v5, "rsi": rsi,
                "trendline": tl["level"], "distance": tl["distance"], "age": tl["age_bars"],
                "macro": bool(macro), "H1": bool(micro15), "m5": bool(micro5), "m1": bool(micro1),
                "volume": volume, "benchmark": bt, "benchmark_label": bl,
                "benchmark_change": bc, "benchmark_support": market_support,
                "timestamp": str(daily.index[-1])[:16], "feedback_count": 0, "feedback_total": 4,
                "feedback_4of4": False, "feedback": {}, "feedback_notes": {},
                "missing_confirmations": missing,
                "intraday_sources": {
                    "5m": f5.attrs.get("source", "n/d") if f5 is not None else "n/d",
                    "1h": f15.attrs.get("source", "n/d") if f15 is not None else "n/d",
                    "1h": "n/d",
                },
                "daily_source": daily.attrs.get("source", "Yahoo Finance (yfinance)"),
                "weekly_return": weekly_return, "weekly_available": weekly_available,
                "weekly_aligned": weekly_aligned,
                "weekly_source": weekly.attrs.get("source", "Yahoo Finance (yfinance)") if weekly is not None else "n/d",
                "chart_daily": daily.tail(80).copy(),
                "chart_intraday": f15.tail(72).copy() if f15 is not None else None,
            })
    return _select_scan_results(found, max_results=limit, side=side)
