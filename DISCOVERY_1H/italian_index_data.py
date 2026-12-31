"""Official Borsa Italiana benchmark snapshot for FTSE Italia Mid Cap (ITMC)."""
from __future__ import annotations
import html
import re
import requests

URL = "https://www.borsaitaliana.it/borsa/indici/indici-in-continua/dettaglio.html?indexCode=ITMC&lang=it"


def _number(value):
    try:
        return float(value.strip().replace(".", "").replace(",", "."))
    except (TypeError, ValueError):
        return None


def parse_itmc_page(page):
    """Parse a quote explicitly associated with the official ITMC index page."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", page))
    text = re.sub(r"\s+", " ", text)
    match = re.search(
        r"FTSE Italia Mid Cap.{0,250}?([0-9]{1,3}(?:\.[0-9]{3})*,[0-9]{2})\s+([+-]?[0-9]+,[0-9]{2})\s*%",
        text, re.I,
    )
    if not match:
        return None
    stamp = re.search(
        r"Data\s*[-–]\s*Ora Ultimo Valore:?\s*([0-3]?[0-9]/[0-3]?[0-9]/20[0-9]{2}\s*[-–]\s*[0-2]?[0-9]\.[0-5][0-9]\.[0-5][0-9])",
        text, re.I,
    )
    return {
        "symbol": "ITMC",
        "price": _number(match.group(1)),
        "change_pct": _number(match.group(2)),
        "stamp": stamp.group(1) if stamp else "Borsa Italiana · timestamp non individuato",
        "url": URL,
        "source": "Borsa Italiana",
    }


def fetch_ftse_italia_mid_cap(timeout=12):
    try:
        response = requests.get(
            URL, timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 SimulAZIONARIOBOT/1.0"},
        )
        response.raise_for_status()
        return parse_itmc_page(response.text)
    except Exception:
        return None
