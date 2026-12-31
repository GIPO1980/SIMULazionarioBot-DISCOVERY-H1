# -*- coding: utf-8 -*-
"""
BUSINESS - Sistema visivo condiviso.
Unica legenda cromatica per PDF, tabelle e grafici.
Non modifica calcoli o indicatori.
"""

from dataclasses import dataclass
import re

# Palette ufficiale BUSINESS
STATUS_COLORS = {
    "BULLISH": "#16803C",
    "NEUTRAL": "#D6A400",
    "BEARISH": "#A61B1B",
}

STATUS_LABELS = {
    "BULLISH": "Rialzista",
    "NEUTRAL": "Neutrale",
    "BEARISH": "Ribassista",
}

STATUS_ALIASES = {
    "BULLISH": "BULLISH",
    "BULL": "BULLISH",
    "RIALZISTA": "BULLISH",
    "LONG": "BULLISH",
    "POSITIVE": "BULLISH",
    "NEUTRAL": "NEUTRAL",
    "NEUTRO": "NEUTRAL",
    "NEUTRALE": "NEUTRAL",
    "SIDEWAYS": "NEUTRAL",
    "BEARISH": "BEARISH",
    "BEAR": "BEARISH",
    "RIBASSISTA": "BEARISH",
    "SHORT": "BEARISH",
    "NEGATIVE": "BEARISH",
}

@dataclass(frozen=True)
class BusinessStatus:
    key: str
    label: str
    color: str

def normalize_status(value):
    """Normalizza un segnale senza modificarne il significato."""
    if value is None:
        return None

    raw = str(value).strip().upper()
    raw = re.sub(r"[\s\-]+", "_", raw)

    # Non classificare automaticamente valori ambigui.
    return STATUS_ALIASES.get(raw)

def get_status(value):
    """Restituisce la classificazione grafica o None."""
    key = normalize_status(value)

    if key is None:
        return None

    return BusinessStatus(
        key=key,
        label=STATUS_LABELS[key],
        color=STATUS_COLORS[key],
    )

def get_color(value, fallback=None):
    status = get_status(value)
    return status.color if status else fallback

def draw_status_dot(
    canvas,
    x,
    y,
    value,
    radius=3.2,
    stroke=False,
):
    """
    Disegna un pallino PDF.
    x e y sono coordinate ReportLab in punti.
    Non crea fondi o riquadri colorati.
    """
    status = get_status(value)

    if status is None:
        return False

    from reportlab.lib.colors import HexColor

    canvas.saveState()
    canvas.setFillColor(HexColor(status.color))

    if stroke:
        canvas.setStrokeColor(HexColor("#333333"))
        canvas.circle(x, y, radius, stroke=1, fill=1)
    else:
        canvas.circle(x, y, radius, stroke=0, fill=1)

    canvas.restoreState()
    return True

def draw_status_text(
    canvas,
    x,
    y,
    value,
    text=None,
    font="Helvetica",
    size=8,
    dot_radius=3.0,
    gap=5,
):
    """
    Pallino + testo.
    Il testo rimane nero: il colore è affidato al pallino.
    """
    status = get_status(value)

    if status is None:
        return False

    draw_status_dot(
        canvas,
        x + dot_radius,
        y + size * 0.35,
        value,
        radius=dot_radius,
    )

    label = text if text is not None else status.label

    canvas.saveState()
    canvas.setFillColorRGB(0, 0, 0)
    canvas.setFont(font, size)
    canvas.drawString(
        x + dot_radius * 2 + gap,
        y,
        str(label),
    )
    canvas.restoreState()

    return True

def matplotlib_colors():
    """Colori condivisi con i grafici Matplotlib."""
    return dict(STATUS_COLORS)

def legend_items():
    """Legenda ufficiale nell'ordine richiesto."""
    return [
        {
            "key": key,
            "label": STATUS_LABELS[key],
            "color": STATUS_COLORS[key],
        }
        for key in ("BULLISH", "NEUTRAL", "BEARISH")
    ]

def self_test():
    assert get_status("BULLISH").color == "#16803C"
    assert get_status("NEUTRAL").color == "#D6A400"
    assert get_status("BEARISH").color == "#A61B1B"

    assert get_status("rialzista").label == "Rialzista"
    assert get_status("neutrale").label == "Neutrale"
    assert get_status("ribassista").label == "Ribassista"

    assert get_status("UNKNOWN") is None
    assert get_status(None) is None

    assert len(legend_items()) == 3

    return "BUSINESS VISUAL STYLE: TEST OK"

if __name__ == "__main__":
    print(self_test())
    for item in legend_items():
        print(
            item["key"],
            item["label"],
            item["color"],
        )
