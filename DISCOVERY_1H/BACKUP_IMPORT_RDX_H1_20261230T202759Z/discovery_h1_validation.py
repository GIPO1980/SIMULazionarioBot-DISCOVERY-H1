"""Acquisizione Yahoo H1 isolata per Discovery Termux: massimo 31 sedute."""
from __future__ import annotations
from datetime import datetime, timedelta, timezone
import math
import pandas as pd
import yfinance as yf

STEP = timedelta(hours=1)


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


