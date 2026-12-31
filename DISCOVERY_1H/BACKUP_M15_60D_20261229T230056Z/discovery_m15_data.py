"""Acquisizione Yahoo H1 isolata per Discovery Termux: massimo 31 sedute."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import math
import pandas as pd
import yfinance as yf

STEP = timedelta(minutes=15)
MAX_SESSIONS = 31


def validate_frame(frame: pd.DataFrame, symbol: str) -> pd.DataFrame:
    if not isinstance(frame, pd.DataFrame) or frame.empty:
        raise ValueError(f"{symbol}: risposta Yahoo vuota")
    f = frame.copy()
    if isinstance(f.columns, pd.MultiIndex):
        # yfinance può restituire colonne multi-indice anche per un solo ticker.
        f.columns = [next((str(x) for x in col if str(x).strip().lower().replace(' ', '_') in
                           {'open','high','low','close','adj_close','volume'}), str(col[0])) for col in f.columns]
    f.columns = [str(c).strip().lower().replace(' ', '_') for c in f.columns]
    if f.columns.duplicated().any():
        raise ValueError('Colonne OHLCV duplicate dopo la normalizzazione Yahoo')
    if 'adj_close' in f.columns and 'close' not in f.columns:
        f['close'] = f['adj_close']
    required = ('open','high','low','close','volume')
    missing = [c for c in required if c not in f.columns]
    if missing:
        raise ValueError('Schema OHLCV Yahoo incompleto: ' + ', '.join(missing))
    if not isinstance(f.index, pd.DatetimeIndex):
        raise ValueError('Indice Yahoo non temporale')
    if f.index.tz is None:
        raise ValueError('Timestamp Yahoo senza fuso orario')
    f = f.loc[:, list(required)].copy()
    f.index = f.index.tz_convert('UTC')
    for c in required:
        f[c] = pd.to_numeric(f[c], errors='coerce')
    f = f.replace([float('inf'), float('-inf')], float('nan')).dropna()
    f = f[~f.index.duplicated(keep='last')].sort_index()
    if f.empty:
        raise ValueError('Nessuna barra OHLCV valida')
    if (f[['open','high','low','close']] <= 0).any().any() or (f.volume < 0).any():
        raise ValueError('Prezzi/volumi Yahoo non validi')
    if (f.high < f[['open','close','low']].max(axis=1)).any() or (f.low > f[['open','close','high']].min(axis=1)).any():
        raise ValueError('OHLC Yahoo incoerente')
    return f


def fetch_H1(symbol: str, ticker_factory=None, now=None) -> pd.DataFrame:
    symbol = str(symbol or '').strip()
    if not symbol or any(ch.isspace() for ch in symbol):
        raise ValueError('Ticker Yahoo non valido')
    factory = ticker_factory or yf.Ticker
    # Yahoo limita lo storico intraday: 3 mesi consente di coprire normalmente 31 sedute.
    raw = factory(symbol).history(period='3mo', interval='1h', auto_adjust=False,
                                  actions=False, raise_errors=True)
    f = validate_frame(raw, symbol)
    clock = pd.Timestamp(now or datetime.now(timezone.utc))
    if clock.tzinfo is None:
        clock = clock.tz_localize('UTC')
    else:
        clock = clock.tz_convert('UTC')
    # Una barra è utilizzabile solo quando sono trascorsi tutti i 1 ora.
    closed = f.loc[f.index + pd.Timedelta(minutes=15) <= clock].copy()
    if closed.empty:
        raise ValueError('Yahoo non ha restituito barre H1 già chiuse')
    # Conta soltanto sedute con barre OHLCV valide, usando il fuso restituito da Yahoo.
    market_tz = raw.index.tz
    if market_tz is None:
        raise ValueError('Yahoo ha restituito timestamp senza timezone')
    session_dates = pd.Index(closed.index.tz_convert(market_tz).date).unique()
    if len(session_dates) > MAX_SESSIONS:
        keep = set(session_dates[-MAX_SESSIONS:])
        local_dates = closed.index.tz_convert(market_tz).date
        closed = closed.loc[[day in keep for day in local_dates]].copy()
    f = closed
    if f.empty:
        raise ValueError('Campione H1 vuoto dopo il limite delle 31 sedute')
    f.attrs['timeframe'] = 'H1'
    f.attrs['sessions_requested'] = MAX_SESSIONS
    f.attrs['sessions_returned'] = int(len(pd.Index(f.index.tz_convert(market_tz).date).unique()))
    f.attrs['closed_bars_only'] = True
    f.attrs['provider'] = 'Yahoo Finance / yfinance'
    return f
