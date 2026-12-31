# -*- coding: utf-8 -*-
"""Adattatore controllato per le evidenze Fernan."""

from __future__ import annotations

from business_pose_scoring import (
    INDICATORS, POSES, score_pose, rank_poses
)
from business_fernand_oroscopo import (
    get_configuration, get_pose_number
)

VERSION = "1.1.0"

def extract_evidence(rdx_result):
    if not isinstance(rdx_result, dict):
        raise TypeError("Il risultato RDX deve essere un dizionario.")

    source = rdx_result.get("fernand_evidence")
    if source is None:
        source = rdx_result.get("indicator_evidence")
    if not isinstance(source, dict):
        raise ValueError(
            "Evidenze Fernan non presenti nel risultato RDX. "
            "Nessuna conversione arbitraria dei dati."
        )

    unknown = set(source) - set(INDICATORS)
    if unknown:
        raise ValueError(
            "Indicatori non riconosciuti: " + ", ".join(sorted(unknown))
        )
    return dict(source)

def score_rdx(rdx_result):
    return score_pose(extract_evidence(rdx_result))

def rank_rdx_poses(rdx_result):
    if not isinstance(rdx_result, dict):
        raise TypeError("Il risultato RDX deve essere un dizionario.")
    source = rdx_result.get("pose_evidence")
    if not isinstance(source, dict):
        raise ValueError("RDX non fornisce pose_evidence.")
    return rank_poses(source)

def select_fernand_configuration(rdx_result):
    ranking = rank_rdx_poses(rdx_result)
    if not ranking:
        raise ValueError("DATI INSUFFICIENTI: nessuna posa selezionabile.")

    selected = ranking[0]
    configuration_number = POSES.index(selected["pose"]) + 1
    configuration = get_configuration(configuration_number)

    return {
        "ranking": ranking,
        "selected_pose": selected["pose"],
        "configuration_number": configuration_number,
        "pose_number": get_pose_number(configuration_number),
        "configuration": configuration,
        "scoring": selected,
    }

def validate():
    sample = {
        "fernand_evidence": {
            "EMA 3/7": [0.8],
            "EMA 50/100": [0.7],
            "RSI14": [0.6],
        }
    }
    assert score_rdx(sample)["status"] == "BULLISH"

    try:
        select_fernand_configuration({})
    except ValueError:
        pass
    else:
        raise AssertionError("Non deve essere inventata una posa.")

    return True

if __name__ == "__main__":
    validate()
    print("ADATTATORE FERNAN OK", VERSION)
