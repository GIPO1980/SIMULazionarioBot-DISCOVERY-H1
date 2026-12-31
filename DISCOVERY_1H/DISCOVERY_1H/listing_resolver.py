"""Deterministic, fail-closed listing resolver for the 211-listing H1 perimeter.

The resolver is provider-neutral. SDK objects are normalized without losing
fields; a requested market/segment is selected only when both venue and any
required segment evidence are present. An ISIN identifies the instrument, not
the trading venue or segment.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Callable, Iterable, Mapping
import re
import unicodedata


SearchFn = Callable[[str], Iterable[Any]]


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.upper()
    return re.sub(r"[^A-Z0-9]", "", text)


def _isin(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


def _object_mapping(raw: Any) -> Mapping[str, Any] | None:
    """Accept mappings and SDK model objects (e.g. tradingview_sdk.SymbolInfo)."""
    if isinstance(raw, Mapping):
        return raw
    try:
        values = vars(raw)
    except (TypeError, AttributeError):
        return None
    return values if isinstance(values, Mapping) else None


def tradingview_search_adapter(
    tv: Any, *, country: str = "", search_type: str = "stocks", lang: str = "en"
) -> SearchFn:
    """Adapt the existing TradingView SDK search to the resolver contract.

    country='' deliberately requests a global search instead of the SDK's US
    default. SymbolInfo instances are converted to dictionaries by the resolver.
    """
    def search(query: str) -> Iterable[Any]:
        return tv.search_symbols(
            query, search_type=search_type, country=country, lang=lang
        ) or ()
    return search


def _get(row: Mapping[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


@dataclass(frozen=True)
class ListingRequest:
    listing_id: str
    name: str
    ticker: str
    market: str
    isin: str = ""
    isin_aliases: tuple[str, ...] = ()
    area: str = "BASE169"
    currency: str = ""
    asset_class: str = "stock"
    # Provider exchange names explicitly approved for this market.
    accepted_exchanges: tuple[str, ...] = ()
    # Required sub-market segment, e.g. GEM on Borsa Italiana.
    required_segment: str = ""


@dataclass(frozen=True)
class Candidate:
    symbol: str
    name: str
    exchange: str
    segment: str
    isin: str
    asset_type: str
    currency: str
    raw: Mapping[str, Any] = field(compare=False, repr=False)
    name_similarity: float = 0.0
    isin_match: bool = False
    historical_isin_match: bool = False
    market_match: bool = False
    segment_match: bool = True
    type_match: bool = False


@dataclass(frozen=True)
class Resolution:
    listing_id: str
    status: str
    selected: Candidate | None
    candidates: tuple[Candidate, ...]
    queries: tuple[str, ...]
    reason: str


def _candidate(raw: Mapping[str, Any], request: ListingRequest) -> Candidate:
    symbol = _get(raw, "full_symbol", "symbol", "ticker")
    name = _get(raw, "description", "name", "long_name")
    exchange = _get(raw, "exchange", "market", "mic")
    segment = _get(raw, "market_segment", "segment", "trading_segment")
    isin = _isin(_get(raw, "isin"))
    asset_type = _get(raw, "type", "asset_class").lower()
    currency = _get(raw, "currency").upper()
    current_isin = _isin(request.isin)
    old_isins = {_isin(x) for x in request.isin_aliases if _isin(x)}
    accepted = {_norm(x) for x in request.accepted_exchanges}
    target_market = _norm(request.market)
    exchange_norm = _norm(exchange)
    if target_market == "GEM":
        # TradingView's MIL is the broad Milan venue; BGEM is the GEM segment
        # MIC. Neither XETR, GETTEX nor EUROTLX can stand in for this venue.
        market_match = exchange_norm in {"MIL", "BGEM"}
    else:
        market_match = bool(
            exchange_norm and (
                exchange_norm == target_market
                or exchange_norm in accepted
                or target_market in accepted
            )
        )
    required_segment = _norm(
        request.required_segment or ("GEM" if target_market == "GEM" else "")
    )
    segment_match = (
        not required_segment
        or _norm(segment) == required_segment
    )
    requested_type = request.asset_class.lower()
    type_match = (
        asset_type in {"stock", "equity", "common stock"}
        if requested_type in {"stock", "equity", "shares"}
        else asset_type == requested_type
    )
    sim = SequenceMatcher(None, _norm(request.name), _norm(name)).ratio()
    return Candidate(
        symbol=symbol,
        name=name,
        exchange=exchange,
        segment=segment,
        isin=isin,
        asset_type=asset_type,
        currency=currency,
        raw=dict(raw),
        name_similarity=sim,
        isin_match=bool(current_isin and isin == current_isin),
        historical_isin_match=bool(isin and isin in old_isins and isin != current_isin),
        market_match=market_match,
        segment_match=segment_match,
        type_match=type_match,
    )


def resolve_listing(request: ListingRequest, search: SearchFn) -> Resolution:
    """Resolve only a unique candidate matching identity, venue, segment and type."""
    queries = tuple(dict.fromkeys(q for q in (request.name, request.ticker) if q))
    raw_by_key: dict[tuple[str, str, str, str], Mapping[str, Any]] = {}
    for query in queries:
        try:
            results = search(query) or ()
        except Exception as exc:
            return Resolution(
                request.listing_id, "API_ERROR", None, (), queries,
                f"search_failed:{type(exc).__name__}:{exc}",
            )
        for item in results:
            raw = _object_mapping(item)
            if raw is None:
                continue
            c = _candidate(raw, request)
            key = (c.symbol, c.exchange, c.segment, c.isin)
            if c.symbol:
                raw_by_key[key] = raw

    candidates = tuple(_candidate(raw, request) for raw in raw_by_key.values())
    if not candidates:
        return Resolution(
            request.listing_id, "UNRESOLVED", None, (), queries,
            "no_search_candidates",
        )

    eligible = [
        c for c in candidates
        if c.market_match and c.segment_match and c.type_match and c.symbol
    ]
    if request.isin:
        eligible = [c for c in eligible if c.isin_match]
        historical = [c for c in candidates if c.historical_isin_match]
        if not eligible and historical:
            return Resolution(
                request.listing_id, "HISTORICAL_ISIN_ONLY", None,
                candidates, queries,
                "only_historical_isin_found;current_listing_not_proven",
            )
        if not eligible:
            reason = (
                "required_market_segment_not_proven"
                if any(c.market_match and c.type_match and not c.segment_match for c in candidates)
                else "current_isin_and_market_not_jointly_matched"
            )
            return Resolution(
                request.listing_id, "IDENTITY_UNVERIFIED", None,
                candidates, queries, reason,
            )
    else:
        eligible = [c for c in eligible if _norm(c.name) == _norm(request.name)]

    if request.currency:
        eligible = [c for c in eligible if c.currency == request.currency.upper()]

    unique = {(c.symbol, c.exchange, c.segment, c.isin): c for c in eligible}
    if len(unique) == 1:
        selected = next(iter(unique.values()))
        return Resolution(
            request.listing_id, "RESOLVED", selected,
            candidates, queries, "unique_identity_market_segment_type_match",
        )
    if len(unique) > 1:
        return Resolution(
            request.listing_id, "AMBIGUOUS", None,
            candidates, queries, "multiple_eligible_listings",
        )
    return Resolution(
        request.listing_id, "UNRESOLVED", None,
        candidates, queries, "no_candidate_passed_all_constraints",
    )


def resolution_record(result: Resolution) -> dict[str, Any]:
    """JSON-safe audit row; preserves accepted and rejected candidates."""
    return {
        "listing_id": result.listing_id,
        "resolver_status": result.status,
        "resolved_symbol": result.selected.symbol if result.selected else "",
        "resolved_exchange": result.selected.exchange if result.selected else "",
        "resolved_segment": result.selected.segment if result.selected else "",
        "resolved_isin": result.selected.isin if result.selected else "",
        "resolved_type": result.selected.asset_type if result.selected else "",
        "queries": list(result.queries),
        "reason": result.reason,
        "candidate_count": len(result.candidates),
        "candidates": [
            {
                "symbol": c.symbol,
                "name": c.name,
                "exchange": c.exchange,
                "segment": c.segment,
                "isin": c.isin,
                "type": c.asset_type,
                "currency": c.currency,
                "name_similarity": round(c.name_similarity, 4),
                "current_isin_match": c.isin_match,
                "historical_isin_match": c.historical_isin_match,
                "market_match": c.market_match,
                "segment_match": c.segment_match,
                "type_match": c.type_match,
            }
            for c in result.candidates
        ],
    }


def resolve_catalog(
    requests: Iterable[ListingRequest],
    search: SearchFn,
    *,
    expected_count: int = 211,
) -> list[Resolution]:
    """Resolve the complete perimeter in input order; reject silent omissions."""
    items = list(requests)
    ids = [item.listing_id for item in items]
    if len(items) != expected_count:
        raise ValueError(
            f"listing_count_mismatch:expected={expected_count}:received={len(items)}"
        )
    if any(not value for value in ids) or len(set(ids)) != len(ids):
        raise ValueError("listing_ids_must_be_nonempty_and_unique")
    return [resolve_listing(item, search) for item in items]
