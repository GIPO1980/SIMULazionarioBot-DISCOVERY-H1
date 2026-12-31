# -*- coding: utf-8 -*-
"""BUSINESS H1 - scoring Fernan a 24 indicatori."""

from __future__ import annotations

VERSION = "2.1.0"
PROJECT = "BUSINESS"

INDICATORS = (
    "EMA 3/7", "EMA 9/21", "EMA 50/100", "EMA 150/200",
    "SMA20", "SMA50", "SMA200",
    "RSI14", "MACD", "MACD Signal", "MACD Histogram", "ROC8",
    "ADX14", "DI+", "DI-", "Stocastico", "CCI20",
    "Williams %R", "MFI14", "OBV", "Relative Volume",
    "CMF20", "Bollinger %B", "ATR14",
)

POSES = (
    "Ariete", "Toro", "Gemelli", "Cancro", "Leone", "Vergine",
    "Bilancia", "Scorpione", "Sagittario", "Capricorno", "Acquario", "Pesci",
)

DIRECTIONAL_SHARE = 65.0
CONTEXTUAL_SHARE = 35.0
WEIGHT_BASE = 0.96

# ADX misura la forza del trend, Relative Volume la partecipazione.
# Sono contestuali e non decidono autonomamente la direzione.
CONTEXTUAL = ("ADX14", "Relative Volume")

DIRECTIONAL = tuple(
    name for name in INDICATORS
    if name not in CONTEXTUAL and name != "ATR14"
)

PRIORITY = {
    "EMA 3/7": 1.15,
    "EMA 9/21": 1.15,
    "EMA 50/100": 1.20,
    "EMA 150/200": 1.20,
    "SMA20": 0.80,
    "SMA50": 0.90,
    "SMA200": 1.00,
    "RSI14": 0.90,
    "MACD": 1.00,
    "MACD Signal": 0.80,
    "MACD Histogram": 1.00,
    "ROC8": 0.90,
    "DI+": 0.80,
    "DI-": 0.80,
    "Stocastico": 0.65,
    "CCI20": 0.65,
    "Williams %R": 0.65,
    "MFI14": 0.80,
    "OBV": 0.80,
    "CMF20": 0.80,
    "Bollinger %B": 0.65,
    "ADX14": 1.00,
    "Relative Volume": 1.00,
}

FAMILIES = {
    "EMA 3/7": "trend_breve",
    "EMA 9/21": "trend_breve",
    "EMA 50/100": "trend_medio",
    "EMA 150/200": "trend_lungo",
    "SMA20": "trend_medio",
    "SMA50": "trend_medio",
    "SMA200": "trend_lungo",
    "RSI14": "momentum",
    "MACD": "momentum",
    "MACD Signal": "momentum",
    "MACD Histogram": "momentum",
    "ROC8": "momentum",
    "ADX14": "forza_trend",
    "DI+": "direzionale",
    "DI-": "direzionale",
    "Stocastico": "oscillatori",
    "CCI20": "oscillatori",
    "Williams %R": "oscillatori",
    "MFI14": "flussi",
    "OBV": "flussi",
    "Relative Volume": "volumi",
    "CMF20": "flussi",
    "Bollinger %B": "volatilita",
}

MIN_DIRECTIONAL_FAMILIES = 3

def weight_for_distance(n: int) -> float:
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("Distanza temporale non valida.")
    return WEIGHT_BASE ** n

def _normalise_values(value):
    if value is None:
        return []
    if isinstance(value, bool):
        raise TypeError("Valore booleano non ammesso.")
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, (list, tuple)):
        result = []
        for item in value:
            if item is None:
                continue
            if isinstance(item, bool):
                raise TypeError("Valore booleano non ammesso.")
            result.append(float(item))
        return result
    raise TypeError("Evidenza non numerica.")

def _clamp(value):
    value = float(value)
    if not (-float("inf") < value < float("inf")):
        raise ValueError("Valore non finito.")
    return max(-1.0, min(1.0, value))

def temporal_signal(value):
    values = _normalise_values(value)
    if not values:
        return None
    numerator = denominator = 0.0
    for distance, raw in enumerate(values):
        weight = weight_for_distance(distance)
        numerator += _clamp(raw) * weight
        denominator += weight
    return numerator / denominator if denominator else None

def _group_score(evidence, names):
    available = []
    for name in names:
        if name not in evidence:
            continue
        signal = temporal_signal(evidence[name])
        if signal is not None:
            available.append((name, signal, PRIORITY[name]))

    if not available:
        return None, {}, set()

    total_weight = sum(item[2] for item in available)
    score = sum(signal * weight for _, signal, weight in available) / total_weight
    details = {
        name: {"signal": signal, "priority": weight}
        for name, signal, weight in available
    }
    families = {
        FAMILIES[name] for name, _, _ in available
        if name in FAMILIES
    }
    return score, details, families

def score_pose(evidence):
    if not isinstance(evidence, dict):
        raise TypeError("evidence deve essere un dizionario.")

    unknown = set(evidence) - set(INDICATORS)
    if unknown:
        raise ValueError("Indicatori sconosciuti: " + ", ".join(sorted(unknown)))

    directional, ddetails, families = _group_score(evidence, DIRECTIONAL)
    contextual, cdetails, _ = _group_score(evidence, CONTEXTUAL)

    atr = temporal_signal(evidence.get("ATR14"))

    # ATR isolato o assenza di evidenze valutabili.
    if directional is None and contextual is None:
        return {
            "status": "DATI INSUFFICIENTI",
            "score": None,
            "signed_score": None,
            "directional_score": None,
            "contextual_score": None,
            "directional_families": 0,
            "volatility_evidence": atr,
            "details": {"directional": {}, "contextual": {}},
        }

    # I gruppi disponibili mantengono il rapporto nominale 65/35.
    # Il gruppo assente viene escluso e il peso residuo rinormalizzato.
    active_weight = (
        (DIRECTIONAL_SHARE if directional is not None else 0.0)
        + (CONTEXTUAL_SHARE if contextual is not None else 0.0)
    )
    signed = (
        (directional * DIRECTIONAL_SHARE if directional is not None else 0.0)
        + (contextual * CONTEXTUAL_SHARE if contextual is not None else 0.0)
    ) / active_weight

    enough_direction = (
        directional is not None
        and len(families) >= MIN_DIRECTIONAL_FAMILIES
    )

    if not enough_direction:
        status = "DATI INSUFFICIENTI"
    elif directional > 0.12:
        status = "BULLISH"
    elif directional < -0.12:
        status = "BEARISH"
    else:
        status = "NEUTRALE"

    return {
        "status": status,
        "score": round((signed + 1.0) * 50.0, 4),
        "signed_score": round(signed, 6),
        "directional_score": round(directional, 6) if directional is not None else None,
        "contextual_score": round(contextual, 6) if contextual is not None else None,
        "directional_families": len(families),
        "volatility_evidence": atr,
        "details": {"directional": ddetails, "contextual": cdetails},
    }

def rank_poses(pose_evidence):
    if not isinstance(pose_evidence, dict):
        raise TypeError("pose_evidence deve essere un dizionario.")
    unknown = set(pose_evidence) - set(POSES)
    if unknown:
        raise ValueError("Pose sconosciute: " + ", ".join(sorted(unknown)))

    results = []
    for pose in POSES:
        evidence = pose_evidence.get(pose)
        if not isinstance(evidence, dict):
            continue
        result = score_pose(evidence)
        if result["status"] == "DATI INSUFFICIENTI":
            continue
        results.append({"pose": pose, **result})
    return sorted(results, key=lambda item: item["score"], reverse=True)

def validate():
    assert len(INDICATORS) == 24
    assert INDICATORS[-1] == "ATR14"
    assert len(POSES) == 12
    assert "ATR14" not in DIRECTIONAL
    assert abs(weight_for_distance(1) - 0.96) < 1e-12
    assert abs(weight_for_distance(2) - 0.9216) < 1e-12

    # Test specifico che aveva causato il rollback precedente.
    atr_only = score_pose({"ATR14": [1.0]})
    assert atr_only["status"] == "DATI INSUFFICIENTI"
    assert atr_only["score"] is None
    assert atr_only["volatility_evidence"] == 1.0

    # Le due EMA brevi appartengono alla stessa famiglia:
    # non possono bastare da sole a produrre una direzione.
    short_only = score_pose({
        "EMA 3/7": [1.0],
        "EMA 9/21": [1.0],
    })
    assert short_only["status"] == "DATI INSUFFICIENTI"

    sample = score_pose({
        "EMA 3/7": [0.8],
        "EMA 50/100": [0.7],
        "RSI14": [0.6],
        "ATR14": [0.4],
    })
    assert sample["status"] == "BULLISH"
    assert sample["directional_families"] >= 3
    return True

if __name__ == "__main__":
    validate()
    print("SCORING FERNAN OK", VERSION)
    print("Indicatori:", len(INDICATORS))
    print("Pose:", len(POSES))
    print("Direzionale:", DIRECTIONAL_SHARE, "%")
    print("Contestuale:", CONTEXTUAL_SHARE, "%")
    print("ATR escluso dal voto.")
