"""Canonical identity helpers for market listing series (not issuer identity).

A series is identified by its listing/ticker. Different venues and ADR tickers
remain distinct; universe memberships are metadata and never create new series.
"""
from __future__ import annotations

import re

_SUFFIX_VENUES = {
    "MI": "XMIL", "L": "XLON", "DE": "XETR", "F": "XFRA",
    "AS": "XAMS", "PA": "XPAR", "MC": "XMAD", "SW": "XSWX",
    "TO": "XTSE", "V": "XTSX", "HK": "XHKG", "T": "XTKS",
}
_SAFE = re.compile(r"^[A-Z0-9][A-Z0-9._:-]{0,63}$")


def normalize_listing_ticker(ticker: str, currency: str | None = None) -> str:
    """Strip a Yahoo-style .PA suffix only when the source quote is in EUR.

    This normalizes the listing symbol, not the venue or quote currency. Callers
    must retain/pass the Paris venue (XPAR) separately so LAES Paris remains a
    distinct series from LAES Nasdaq. USD quotes are never rewritten.
    """
    symbol = str(ticker or "").strip().upper()
    quote_currency = str(currency or "").strip().upper()
    if symbol.endswith(".PA") and quote_currency in {"EUR", "€"}:
        return symbol[:-3]
    return symbol


def canonical_series_id(
    ticker: str,
    *,
    venue: str | None = None,
    listing_id: str | None = None,
) -> str:
    """Return a stable listing-series key; never collapse by issuer/company."""
    symbol = str(ticker or "").strip().upper()
    if not symbol:
        raise ValueError("ticker_required")
    if listing_id:
        value = str(listing_id).strip().upper()
        if not _SAFE.fullmatch(value):
            raise ValueError("invalid_listing_id")
        return "LISTING:" + value

    exchange = str(venue or "").strip().upper()
    if not exchange:
        suffix = symbol.rsplit(".", 1)[-1] if "." in symbol else ""
        exchange = _SUFFIX_VENUES.get(suffix, "UNKNOWN")
    if not _SAFE.fullmatch(symbol) or not _SAFE.fullmatch(exchange):
        raise ValueError("invalid_series_identity")
    return f"{exchange}:{symbol}"


def normalize_memberships(values) -> tuple[str, ...]:
    """Normalize membership tags without affecting the underlying series key."""
    if values is None:
        return ()
    if isinstance(values, str):
        values = (values,)
    normalized = {
        str(value).strip().upper()
        for value in values
        if str(value).strip()
    }
    return tuple(sorted(normalized))


def instrument_record(
    ticker: str,
    *,
    venue: str | None = None,
    listing_id: str | None = None,
    memberships=(),
    collection_status: str = "ACTIVE",
) -> dict:
    """Build the minimal identity/membership/collection metadata contract."""
    status = str(collection_status or "").strip().upper()
    if status not in {"ACTIVE", "ARCHIVED_ONLY", "CONTINUE_FEEDING", "PAUSED"}:
        raise ValueError("invalid_collection_status")
    return {
        "series_id": canonical_series_id(ticker, venue=venue, listing_id=listing_id),
        "ticker": str(ticker).strip().upper(),
        "venue": str(venue or "").strip().upper() or None,
        "memberships": list(normalize_memberships(memberships)),
        "collection_status": status,
    }
