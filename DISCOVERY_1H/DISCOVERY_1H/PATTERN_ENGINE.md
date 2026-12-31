# Shared Candlestick Pattern Engine

`pattern_engine.py` is the common classification layer for candle-based scanners.

## Public API

- `detect_pattern(frame)`: recognizes a defined candle structure and returns its direction, geometry, EMA20 context, relative volume and version.
- `evaluate_evidence(pattern, higher_frames, lower_frames)`: evaluates independent confirmations and returns an evidence score, a named checklist, missing evidence and a promotion/rejection decision.

## Integration contract

1. Pass OHLCV data with a DatetimeIndex. The caller must exclude incomplete candles and stale data before detection.
2. Treat `detect_pattern` as a shape observation, never as a trade signal.
3. Build `higher_frames` and `lower_frames` from independent timeframe trend checks; values are `LONG`, `SHORT` or `NEUTRAL`.
4. Promote only when `result["promoted"]` is true. Preserve `checks` and `missing` in scanner output so downstream bots can explain the decision.
5. The 0–100 evidence score is a transparent weighted checklist. It is **not** a historical win rate, confidence interval or probability of profit.

## Example

```python
from pattern_engine import detect_pattern, evaluate_evidence

pattern = detect_pattern(ohlcv)
if pattern:
    decision = evaluate_evidence(
        pattern,
        higher_frames={"4h": "LONG", "60m": "LONG"},
        lower_frames={"1h": "LONG", "5m": "LONG", "1m": "LONG"},
    )
    if decision["promoted"]:
        publish_candidate(pattern, decision)
```

Pattern definitions and weights are versioned in the module. Scanner-specific risk sizing, data-source priority and entry/stop/target calculations remain outside this shared classification layer.

## Version 3.0 — nomenclatura estesa

Il motore riconosce le famiglie principali a 1, 2, 3 e 5 candele: Hammer,
Hanging Man, Inverted Hammer, Shooting Star, Doji, Spinning Top, Marubozu,
Engulfing, Piercing Line, Dark Cloud Cover, Harami, Tweezer, Morning/Evening
Star, Three White Soldiers, Three Black Crows e Rising/Falling Three Methods.
Ogni pattern include contesto precedente, numero di candele, priorità relativa,
livelli estremi e spiegazione in italiano.

Doji e Spinning Top sono neutrali e non vengono promossi come direzione LONG/SHORT.
Le inversioni richiedono il contesto trend corretto; le conferme multi-timeframe,
volume e chiusure completate restano condizioni indipendenti. La priorità del
pattern ordina i candidati, ma non equivale a probabilità di successo.
