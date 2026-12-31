"""Acquisizione Yahoo Finance H1 indipendente da Discovery H1."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

H1_DAYS = 729
H1_INTERVAL = "1h"
H1_STEP = pd.Timedelta(hours=1)


def _clock_utc(now=None):
    clock = pd.Timestamp(now or datetime.now(timezone.utc))
    if clock.tzinfo is None:
        clock = clock.tz_localize("UTC")
    else:
        clock = clock.tz_convert("UTC")
    return clock


def fetch_h1(symbol: str, ticker_factory=None, now=None) -> pd.DataFrame:
    """Scarica fino a 729 giorni di dati orari Yahoo e conserva barre chiuse."""

    symbol = str(symbol or "").strip()

    if not symbol or any(ch.isspace() for ch in symbol):
        raise ValueError("Ticker Yahoo non valido")

    clock = _clock_utc(now)
    start = clock - pd.Timedelta(days=H1_DAYS)

    factory = ticker_factory or yf.Ticker

    raw = factory(symbol).history(
        start=start.to_pydatetime(),
        end=clock.to_pydatetime(),
        interval=H1_INTERVAL,
        auto_adjust=False,
        actions=False,
        raise_errors=True,
    )

    # Riutilizza la validazione OHLCV già collaudata nel modulo H1.
    from discovery_h1_validation import validate_frame

    frame = validate_frame(raw, symbol)

    # Limite temporale rigoroso: non accettare barre fuori dal periodo richiesto.
    frame = frame.loc[
        (frame.index >= start) & (frame.index < clock)
    ].copy()

    # Una barra H1 è chiusa soltanto dopo 60 minuti dal suo timestamp.
    frame = frame.loc[
        frame.index + H1_STEP <= clock
    ].copy()

    if frame.empty:
        raise ValueError(
            f"{symbol}: Yahoo non ha restituito barre H1 chiuse valide"
        )

    frame.attrs["timeframe"] = "H1"
    frame.attrs["history_days_requested"] = H1_DAYS
    frame.attrs["interval"] = H1_INTERVAL
    frame.attrs["start_requested_utc"] = start.isoformat()
    frame.attrs["end_requested_utc"] = clock.isoformat()
    frame.attrs["closed_bars_only"] = True
    frame.attrs["provider"] = "Yahoo Finance / yfinance"

    frame.attrs["bars_returned"] = len(frame)

    return frame
