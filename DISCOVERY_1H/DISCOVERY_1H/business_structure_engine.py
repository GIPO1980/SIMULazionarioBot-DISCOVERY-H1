from __future__ import annotations

import itertools
import numpy as np
import pandas as pd

VERSION = "3.0.0"
FIB_RATIOS = {
    "0.000": 0.000,
    "0.236": 0.236,
    "0.382": 0.382,
    "0.500": 0.500,
    "0.618": 0.618,
    "0.786": 0.786,
    "1.000": 1.000,
}


def find_pivots(series, left=3, right=3, kind="low"):
    values = np.asarray(series, dtype=float)
    result = []
    for i in range(left, len(values) - right):
        window = values[i-left:i+right+1]
        center = values[i]
        if not np.isfinite(window).all():
            continue
        if np.count_nonzero(window == center) != 1:
            continue
        valid = (
            center == np.min(window) if kind == "low"
            else center == np.max(window)
        )
        if valid:
            result.append({
                "index": int(i),
                "value": float(center),
                "confirmed_at": int(i + right),
                "kind": kind.upper(),
            })
    return result


def calculate_atr(data, period=14):
    previous = data["Close"].shift(1)
    ranges = pd.concat([
        data["High"] - data["Low"],
        (data["High"] - previous).abs(),
        (data["Low"] - previous).abs(),
    ], axis=1)
    return float(ranges.max(axis=1).rolling(
        period, min_periods=1
    ).mean().iloc[-1])


def line_value(line, index):
    return float(line["slope"] * index + line["intercept"])


def build_line_candidates(pivots, kind, tolerance, max_pivots=18):
    pivots = sorted(pivots, key=lambda p: p["index"])[-max_pivots:]
    candidates = []

    for p1, p2 in itertools.combinations(pivots, 2):
        x1, x2 = p1["index"], p2["index"]
        if x2 <= x1:
            continue

        slope = (p2["value"] - p1["value"]) / (x2 - x1)
        intercept = p1["value"] - slope * x1
        residuals = np.asarray([
            p["value"] - (slope * p["index"] + intercept)
            for p in pivots
        ])

        # I pivot interni al canale non sono violazioni.
        if kind == "upper":
            violations = residuals > tolerance
        else:
            violations = residuals < -tolerance

        touches = np.abs(residuals) <= tolerance
        violation_count = int(np.count_nonzero(violations))
        touch_count = int(np.count_nonzero(touches))

        violation_excess = (
            np.maximum(0, residuals - tolerance)
            if kind == "upper"
            else np.maximum(0, -residuals - tolerance)
        )
        mean_violation = float(np.mean(violation_excess))
        span = x2 - x1

        score = (
            touch_count * 3.0
            - violation_count * 3.0
            - mean_violation / max(tolerance, 1e-12)
            + min(span / 20.0, 5.0)
        )

        candidates.append({
            "kind": kind,
            "slope": float(slope),
            "intercept": float(intercept),
            "anchor_1": p1,
            "anchor_2": p2,
            "touch_count": touch_count,
            "violation_count": violation_count,
            "mean_violation": mean_violation,
            "score": float(score),
        })

    candidates.sort(
        key=lambda x: (
            x["score"], x["touch_count"], -x["violation_count"]
        ),
        reverse=True,
    )
    return candidates[:40]


def choose_structural_channel(
    upper_candidates, lower_candidates, highs, lows, tolerance
):
    n = len(highs)
    best = None

    for upper, lower in itertools.product(
        upper_candidates, lower_candidates
    ):
        start = max(
            min(upper["anchor_1"]["index"], upper["anchor_2"]["index"]),
            min(lower["anchor_1"]["index"], lower["anchor_2"]["index"]),
        )
        if start >= n - 20:
            continue
        if upper["touch_count"] < 2 or lower["touch_count"] < 2:
            continue

        indices = np.arange(start, n)
        upper_values = upper["slope"] * indices + upper["intercept"]
        lower_values = lower["slope"] * indices + lower["intercept"]
        widths = upper_values - lower_values

        if not np.isfinite(widths).all() or np.any(widths <= 0):
            continue

        actual_high = highs[start:]
        actual_low = lows[start:]
        contained = (
            (actual_high <= upper_values + tolerance)
            & (actual_low >= lower_values - tolerance)
        )
        containment = float(np.mean(contained) * 100.0)
        width_start = float(widths[0])
        width_end = float(widths[-1])
        width_change = (
            (width_end - width_start) / width_start * 100.0
        )

        duration = n - start
        score = (
            upper["score"] + lower["score"]
            + containment * 0.08
            + min(duration / 10.0, 12.0)
            - max(0.0, 35.0 - containment) * 0.15
        )

        candidate = {
            "upper": upper,
            "lower": lower,
            "start_index": int(start),
            "duration_bars": int(duration),
            "width_start": width_start,
            "width_end": width_end,
            "width_change_pct": float(width_change),
            "containment_pct": containment,
            "score": float(score),
        }

        if best is None or score > best["score"]:
            best = candidate

    return best


def classify_channel(channel):
    change = float(channel["width_change_pct"])
    upper = channel["upper"]
    lower = channel["lower"]
    duration = max(1, int(channel["duration_bars"]))
    mean_width = max(
        (channel["width_start"] + channel["width_end"]) / 2.0,
        1e-12,
    )
    relative_slope_gap = (
        abs(upper["slope"] - lower["slope"])
        * duration / mean_width
    )

    if abs(change) <= 8.0 and relative_slope_gap <= 0.12:
        return "PARALLEL"
    if change > 8.0:
        return "DIVERGENT"
    if change < -8.0:
        return "CONVERGENT"
    if relative_slope_gap > 0.12:
        return "DIVERGENT"
    return "PARALLEL"


def select_fibonacci_swing(highs, lows, channel):
    start = channel["start_index"]
    events = [
        {**p, "kind": "HIGH"} for p in highs if p["index"] >= start
    ] + [
        {**p, "kind": "LOW"} for p in lows if p["index"] >= start
    ]
    events.sort(key=lambda p: p["index"])

    alternating = []
    for event in events:
        if alternating and alternating[-1]["kind"] == event["kind"]:
            previous = alternating[-1]
            if (
                event["kind"] == "HIGH"
                and event["value"] > previous["value"]
            ) or (
                event["kind"] == "LOW"
                and event["value"] < previous["value"]
            ):
                alternating[-1] = event
        else:
            alternating.append(event)

    if len(alternating) < 2:
        return None

    average_slope = (
        channel["upper"]["slope"] + channel["lower"]["slope"]
    ) / 2.0
    preferred = "UP" if average_slope >= 0 else "DOWN"

    pairs = list(zip(alternating[:-1], alternating[1:]))
    matching = []
    for first, second in pairs:
        direction = (
            "UP" if first["kind"] == "LOW" else "DOWN"
        )
        if direction == preferred:
            matching.append((first, second))

    first, second = matching[-1] if matching else pairs[-1]
    if first["kind"] == second["kind"]:
        return None

    if first["kind"] == "LOW":
        low, high, direction = first, second, "UP"
    else:
        high, low, direction = first, second, "DOWN"

    if high["value"] <= low["value"]:
        return None

    return {
        "direction": direction,
        "start_pivot": first,
        "end_pivot": second,
        "low": low,
        "high": high,
    }


def calculate_fibonacci(swing):
    low = float(swing["low"]["value"])
    high = float(swing["high"]["value"])
    distance = high - low
    if distance <= 0:
        return None

    if swing["direction"] == "UP":
        levels = {
            key: float(high - distance * ratio)
            for key, ratio in FIB_RATIOS.items()
        }
    else:
        levels = {
            key: float(low + distance * ratio)
            for key, ratio in FIB_RATIOS.items()
        }

    return {
        "direction": swing["direction"],
        "start_pivot": swing["start_pivot"],
        "end_pivot": swing["end_pivot"],
        "swing_low": low,
        "swing_high": high,
        "levels": levels,
    }


def calculate_confluence(close, upper, lower, fibonacci, width):
    if fibonacci is None or width <= 0:
        return None

    ratio, fib_price = min(
        fibonacci["levels"].items(),
        key=lambda item: abs(item[1] - close),
    )
    upper_distance = abs(fib_price - upper) / width
    lower_distance = abs(fib_price - lower) / width

    if upper_distance <= lower_distance:
        line_name, line_price, fib_line = "UPPER", upper, upper_distance
    else:
        line_name, line_price, fib_line = "LOWER", lower, lower_distance

    price_fib = abs(close - fib_price) / width
    price_line = abs(close - line_price) / width
    threshold = 0.12

    complete = (
        fib_line <= threshold
        and price_fib <= threshold
        and price_line <= threshold
    )

    return {
        "fibonacci_ratio": ratio,
        "fibonacci_price": float(fib_price),
        "nearest_trendline": line_name,
        "fib_to_line_width_ratio": float(fib_line),
        "price_to_fib_width_ratio": float(price_fib),
        "price_to_line_width_ratio": float(price_line),
        "threshold_width_ratio": threshold,
        "components": {
            "fibonacci_near_line": bool(fib_line <= threshold),
            "price_near_fibonacci": bool(price_fib <= threshold),
            "price_near_line": bool(price_line <= threshold),
        },
        "confluence": bool(complete),
        "state": "COMPLETE" if complete else (
            "PARTIAL" if (
                fib_line <= threshold or price_fib <= threshold
                or price_line <= threshold
            ) else "ABSENT"
        ),
    }


def analyze(df, left=3, right=3, lookback=160):
    if not isinstance(df, pd.DataFrame):
        raise ValueError("È richiesto un DataFrame Pandas.")
    if left < 1 or right < 1 or lookback < 30:
        raise ValueError("Parametri di analisi non validi.")

    columns = {str(c).strip().lower(): c for c in df.columns}
    if not all(k in columns for k in ("high", "low", "close")):
        raise ValueError("Colonne richieste: High, Low, Close.")

    data = pd.DataFrame({
        "High": pd.to_numeric(df[columns["high"]], errors="coerce"),
        "Low": pd.to_numeric(df[columns["low"]], errors="coerce"),
        "Close": pd.to_numeric(df[columns["close"]], errors="coerce"),
    }, index=df.index).dropna().tail(lookback)

    if len(data) < 40:
        return {"status": "INSUFFICIENT_BARS", "bars": len(data)}

    values = data.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError("Valori non finiti.")
    if (
        (data["High"] <= 0).any()
        or (data["Low"] <= 0).any()
        or (data["Close"] <= 0).any()
        or (data["High"] < data["Low"]).any()
        or (data["Close"] > data["High"]).any()
        or (data["Close"] < data["Low"]).any()
    ):
        raise ValueError("Dati OHLC incoerenti.")

    data = data.reset_index(drop=True)
    n = len(data)
    last = n - 1
    close = float(data["Close"].iloc[-1])
    atr = calculate_atr(data)
    tolerance = max(atr * 0.35, close * 0.001)

    highs = find_pivots(data["High"], left, right, "high")
    lows = find_pivots(data["Low"], left, right, "low")
    highs = [p for p in highs if p["confirmed_at"] <= last]
    lows = [p for p in lows if p["confirmed_at"] <= last]

    if len(highs) < 2 or len(lows) < 2:
        return {
            "status": "INSUFFICIENT_PIVOTS",
            "bars": n,
            "high_pivots": len(highs),
            "low_pivots": len(lows),
        }

    upper_candidates = build_line_candidates(
        highs, "upper", tolerance
    )
    lower_candidates = build_line_candidates(
        lows, "lower", tolerance
    )
    channel = choose_structural_channel(
        upper_candidates, lower_candidates,
        data["High"].to_numpy(), data["Low"].to_numpy(),
        tolerance,
    )

    if channel is None:
        return {"status": "INVALID_CHANNEL", "bars": n}

    upper = channel["upper"]
    lower = channel["lower"]
    upper_now = line_value(upper, last)
    lower_now = line_value(lower, last)
    width = upper_now - lower_now

    if width <= 0:
        return {"status": "INVALID_CHANNEL", "bars": n}

    state = (
        "BREAKOUT_UP" if close > upper_now else
        "BREAKOUT_DOWN" if close < lower_now else
        "INSIDE_CHANNEL"
    )

    swing = select_fibonacci_swing(highs, lows, channel)
    fibonacci = calculate_fibonacci(swing) if swing else None
    confluence = calculate_confluence(
        close, upper_now, lower_now, fibonacci, width
    )

    return {
        "status": "OK",
        "version": VERSION,
        "bars": n,
        "close": close,
        "atr": atr,
        "pivot_tolerance": tolerance,
        "channel": {
            "state": state,
            "structure": classify_channel(channel),
            "start_index": channel["start_index"],
            "duration_bars": channel["duration_bars"],
            "upper": {
                "slope": upper["slope"],
                "intercept": upper["intercept"],
                "value": upper_now,
                "touch_count": upper["touch_count"],
                "violation_count": upper["violation_count"],
                "anchors": [upper["anchor_1"], upper["anchor_2"]],
            },
            "lower": {
                "slope": lower["slope"],
                "intercept": lower["intercept"],
                "value": lower_now,
                "touch_count": lower["touch_count"],
                "violation_count": lower["violation_count"],
                "anchors": [lower["anchor_1"], lower["anchor_2"]],
            },
            "width_now": width,
            "width_start": channel["width_start"],
            "width_change_pct": channel["width_change_pct"],
            "containment_pct": channel["containment_pct"],
            "structural_score": channel["score"],
        },
        "fibonacci": fibonacci,
        "confluence": confluence,
        "high_pivots": highs,
        "low_pivots": lows,
        "limitations": [
            "Sono utilizzate esclusivamente barre già chiuse.",
            "Un pivot diventa disponibile dopo le barre di conferma.",
            "La classificazione strutturale è una valutazione geometrica.",
            "La confluenza non costituisce da sola un segnale operativo.",
        ],
    }


def self_test():
    x = np.arange(240, dtype=float)
    center = 100.0 + 0.08 * x
    wave = 5.0 * np.sin(x * 0.22)
    close = center + wave
    frame = pd.DataFrame({
        "High": close + 0.4,
        "Low": close - 0.4,
        "Close": close,
    })
    result = analyze(frame, lookback=220)
    assert result["status"] == "OK", result
    assert result["channel"]["width_now"] > 0
    assert result["channel"]["upper"]["touch_count"] >= 2
    assert result["channel"]["lower"]["touch_count"] >= 2
    assert result["fibonacci"] is not None
    assert len(result["fibonacci"]["levels"]) == 7

    fib = {"levels": {"0.618": 100.0, "0.500": 101.0}}
    conf = calculate_confluence(100.0, 100.2, 90.0, fib, 10.2)
    assert conf["confluence"] is True

    pivots = find_pivots(frame["Low"], 3, 3, "low")
    assert all(p["confirmed_at"] == p["index"] + 3 for p in pivots)

    print("BUSINESS TEST: pivot confermati OK")
    print("BUSINESS TEST: doppia trendline OK")
    print("BUSINESS TEST: canale strutturale OK")
    print("BUSINESS TEST: Fibonacci direzionale OK")
    print("BUSINESS TEST: confluenza a tre condizioni OK")
    print("TUTTI I TEST BUSINESS SUPERATI")


if __name__ == "__main__":
    self_test()
