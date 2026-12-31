# -*- coding: utf-8 -*-
"""
BUSINESS - Motore di punteggio delle 12 pose.
Pesi direzionali: 65%.
Pesi contestuali: 35%.
Decadimento temporale: 0.96 ** n.
Le sequenze sono ordinate dalla candela chiusa più recente alla più remota.
I valori in ingresso sono evidenze normalizzate tra -1 e +1.
"""

from __future__ import annotations

VERSION = "1.0.0"
PROJECT = "BUSINESS"

INDICATORS = (
    "Ultima quotazione",
    "Variazione recente",
    "Massimi recenti",
    "Minimi recenti",
    "EMA 3/7",
    "EMA 20",
    "EMA 50",
    "EMA 200",
    "Distanza prezzo-EMA",
    "Pendenza EMA",
    "MACD",
    "Istogramma MACD",
    "RSI",
    "Divergenza RSI",
    "Volume recente",
    "Volume relativo",
    "OBV",
    "VWAP",
    "Supporti",
    "Resistenze",
    "Trend line",
    "Gap",
    "Opening Range",
    "ATR e volatilità",
)

POSES = (
    "Ariete", "Toro", "Gemelli", "Cancro", "Leone", "Vergine",
    "Bilancia", "Scorpione", "Sagittario", "Capricorno", "Acquario", "Pesci",
)

# Indicatori contestuali: non attribuiscono da soli una direzione.
CONTEXTUAL = (
    "Ultima quotazione",
    "Massimi recenti",
    "Minimi recenti",
    "ATR e volatilità",
)

# Importanza relativa interna al gruppo direzionale.
# EMA brevi e volumi sono i fattori con maggiore influenza.
_DIRECTIONAL_PRIORITY = {
    "Variazione recente": 4.0,
    "EMA 3/7": 16.0,
    "EMA 20": 6.0,
    "EMA 50": 5.0,
    "EMA 200": 4.0,
    "Distanza prezzo-EMA": 2.0,
    "Pendenza EMA": 5.0,
    "MACD": 4.0,
    "Istogramma MACD": 3.0,
    "RSI": 2.0,
    "Divergenza RSI": 2.0,
    "Volume recente": 14.0,
    "Volume relativo": 12.0,
    "OBV": 2.0,
    "VWAP": 2.0,
    "Supporti": 1.5,
    "Resistenze": 1.5,
    "Trend line": 1.5,
    "Gap": 1.0,
    "Opening Range": 1.0,
}

DIRECTIONAL_SHARE = 65.0
CONTEXTUAL_SHARE = 35.0
WEIGHT_BASE = 0.96
LATEST_CLOSED_BAR_WEIGHT = 1.0

_priority_total = sum(_DIRECTIONAL_PRIORITY.values())

WEIGHTS = {
    name: DIRECTIONAL_SHARE * value / _priority_total
    for name, value in _DIRECTIONAL_PRIORITY.items()
}
WEIGHTS.update({
    name: CONTEXTUAL_SHARE / len(CONTEXTUAL)
    for name in CONTEXTUAL
})

def weight_for_distance(n: int) -> float:
    """Peso temporale: 1.0 sulla candela recente, poi 0.96**n."""
    if isinstance(n, bool) or not isinstance(n, int) or n < 0:
        raise ValueError("La distanza temporale deve essere un intero >= 0.")
    return WEIGHT_BASE ** n

def _normalise_observations(value):
    if value is None:
        return []
    if isinstance(value, (int, float)):
        return [float(value)]
    if isinstance(value, (list, tuple)):
        return [float(x) for x in value if x is not None]
    raise TypeError("Ogni evidenza deve essere numerica, una lista o None.")

def _clamp(value):
    value = float(value)
    if value != value:
        raise ValueError("Valore numerico non valido.")
    return max(-1.0, min(1.0, value))

def temporal_signal(value):
    """Media temporale ponderata, con sequenza dal più recente al più remoto."""
    values = _normalise_observations(value)
    if not values:
        return None
    numerator = 0.0
    denominator = 0.0
    for n, raw in enumerate(values):
        w = weight_for_distance(n)
        numerator += _clamp(raw) * w
        denominator += w
    return numerator / denominator if denominator else None

def score_pose(evidence):
    """
    Calcola il sostegno di una configurazione.
    evidence: {nome_indicatore: valore oppure sequenza [-1,+1]}.
    Il valore positivo sostiene la posa; il negativo la contraddice.
    Gli indicatori assenti non vengono conteggiati.
    """
    if not isinstance(evidence, dict):
        raise TypeError("evidence deve essere un dizionario.")

    numerator = 0.0
    denominator = 0.0
    directional_num = directional_den = 0.0
    contextual_num = contextual_den = 0.0
    details = {}

    for name in INDICATORS:
        if name not in evidence:
            continue
        signal = temporal_signal(evidence[name])
        if signal is None:
            continue

        weight = WEIGHTS[name]
        contribution = signal * weight
        numerator += contribution
        denominator += weight
        details[name] = {
            "signal": signal,
            "weight": weight,
            "contribution": contribution,
        }

        if name in CONTEXTUAL:
            contextual_num += contribution
            contextual_den += weight
        else:
            directional_num += contribution
            directional_den += weight

    if denominator == 0:
        raise ValueError("Nessuna evidenza valida per questa configurazione.")

    signed_score = numerator / denominator
    return {
        "score": round((signed_score + 1.0) * 50.0, 4),
        "signed_score": round(signed_score, 6),
        "coverage": round(denominator, 4),
        "directional_score": (
            round(directional_num / directional_den, 6)
            if directional_den else None
        ),
        "contextual_score": (
            round(contextual_num / contextual_den, 6)
            if contextual_den else None
        ),
        "details": details,
    }

def rank_poses(pose_evidence):
    """Ordina le pose usando evidenze già estratte per ciascuna configurazione."""
    if not isinstance(pose_evidence, dict):
        raise TypeError("pose_evidence deve essere un dizionario.")
    unknown = set(pose_evidence) - set(POSES)
    if unknown:
        raise ValueError("Configurazioni sconosciute: " + ", ".join(sorted(unknown)))

    results = []
    for pose in POSES:
        evidence = pose_evidence.get(pose)
        if not evidence:
            continue
        results.append({
            "pose": pose,
            **score_pose(evidence),
        })
    return sorted(results, key=lambda item: item["score"], reverse=True)

def validate():
    assert len(INDICATORS) == 24
    assert INDICATORS[23] == "ATR e volatilità"
    assert len(POSES) == 12
    assert len(WEIGHTS) == 24
    assert abs(sum(WEIGHTS.values()) - 100.0) < 1e-8
    assert abs(sum(WEIGHTS[n] for n in INDICATORS if n not in CONTEXTUAL)
               - DIRECTIONAL_SHARE) < 1e-8
    assert abs(sum(WEIGHTS[n] for n in CONTEXTUAL)
               - CONTEXTUAL_SHARE) < 1e-8
    assert WEIGHTS["EMA 3/7"] > WEIGHTS["EMA 20"]
    assert WEIGHTS["Volume recente"] > WEIGHTS["EMA 20"]
    assert WEIGHTS["Volume relativo"] > WEIGHTS["EMA 20"]
    assert weight_for_distance(0) == 1.0
    assert abs(weight_for_distance(1) - 0.96) < 1e-12
    assert abs(weight_for_distance(2) - 0.9216) < 1e-12
    sample = score_pose({
        "EMA 3/7": [1.0, -1.0],
        "Volume recente": [1.0, 0.5],
        "Volume relativo": [1.0],
        "EMA 20": [0.5],
        "ATR e volatilità": [0.0],
    })
    assert 0.0 <= sample["score"] <= 100.0
    assert sample["coverage"] > 0
    return True

if __name__ == "__main__":
    validate()
    print("BUSINESS POSE SCORING: TEST OK")
    print("INDICATORI:", len(INDICATORS))
    print("POSE:", len(POSES))
    print("PESO DIREZIONALE:", DIRECTIONAL_SHARE, "%")
    print("PESO CONTESTUALE:", CONTEXTUAL_SHARE, "%")
    print("EMA 3/7:", round(WEIGHTS["EMA 3/7"], 3), "%")
    print("VOLUME RECENTE:", round(WEIGHTS["Volume recente"], 3), "%")
    print("VOLUME RELATIVO:", round(WEIGHTS["Volume relativo"], 3), "%")
    print("DECADIMENTO:", weight_for_distance(0), weight_for_distance(1),
          weight_for_distance(2))
