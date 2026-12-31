"""Branded per-ticker PNG charts for /trend formations and recent breaks."""
from __future__ import annotations

import os
import tempfile

import numpy as np
import pandas as pd

from chart_branding import add_project_logo, add_project_legend


def _frame(value):
    if value is None or not isinstance(value, pd.DataFrame) or value.empty:
        return None
    data = value.copy()
    data.columns = [str(column).title() for column in data.columns]
    required = ("Open", "High", "Low", "Close", "Volume")
    if any(column not in data.columns for column in required):
        return None
    data = data.loc[:, required].apply(pd.to_numeric, errors="coerce").dropna()
    return data if not data.empty else None


def plot_trend_chart(item, path=None):
    """Render one chart using the exact closed candles already evaluated by /trend."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    from matplotlib.ticker import MaxNLocator

    symbol = str(item.get("symbol") or "TICKER").upper()
    # Daily candles match the scanner's reported price and structural trendline.
    # Fall back to the already-verified 1h candles only when Daily is unavailable.
    frame = _frame(item.get("chart_daily"))
    timeframe = "Daily"
    if frame is None:
        frame = _frame(item.get("chart_intraday"))
        timeframe = "1h"
    if frame is None:
        return None
    frame = frame.tail(72)
    if frame.empty:
        return None

    price = float(item.get("price", frame["Close"].iloc[-1]))
    level = float(item.get("trendline", item.get("level")))
    side = str(item.get("side") or "LONG").upper()
    confirmed = bool(item.get("confirmed"))
    prebreak = bool(item.get("prebreak"))
    phase = (
        "BREAKOUT CONFERMATO" if confirmed
        else "PRE-BREAKOUT — DA ATTENDERE" if prebreak
        else "ROTTURA PARZIALE — DA CONFERMARE"
    )
    direction_color = "#15966b" if side == "LONG" else "#d94b55"
    line_color = "#2476c8"
    title = f"{symbol} | {phase}"

    own_path = path is None
    if own_path:
        fd, path = tempfile.mkstemp(prefix=f"simulazionario-trend-{symbol}-", suffix=".png")
        os.close(fd)

    fig = plt.figure(figsize=(13.2, 8.0), dpi=180, facecolor="white")
    ax = fig.add_axes([.075, .285, .87, .455], facecolor="white")
    volume_ax = fig.add_axes([.075, .135, .87, .105], facecolor="white", sharex=ax)
    for axis in (ax, volume_ax):
        axis.grid(True, color="#dce2e8", linewidth=.65, alpha=.9)
        axis.tick_params(colors="#273444", labelsize=8)
        for spine in axis.spines.values():
            spine.set_color("#aeb8c2")

    xs = np.arange(len(frame), dtype=float)
    stamps = pd.DatetimeIndex(frame.index)
    volume_colors = []
    for x, (_, candle) in zip(xs, frame.iterrows()):
        opening, high, low, close = (float(candle[k]) for k in ("Open", "High", "Low", "Close"))
        color = "#15966b" if close >= opening else "#d94b55"
        volume_colors.append(color)
        ax.vlines(x, low, high, color=color, linewidth=1.1, zorder=2)
        body_height = max(abs(close - opening), max(abs(close) * .00008, 1e-8))
        ax.add_patch(Rectangle(
            (x - .31, min(opening, close)), .62, body_height,
            facecolor=color, edgecolor=color, linewidth=.65, zorder=3,
        ))

    # Like /gap, make the distance zone itself visible, not just its boundary.
    # Shade only the vertical interval between the current price and the trendline.
    if not np.isclose(price, level):
        ax.axhspan(
            min(price, level), max(price, level),
            facecolor=direction_color, edgecolor="none", alpha=.16, zorder=1,
            label=f"AREA DISTANZA {abs(price - level):.3f}",
        )
    ax.axhline(
        level, color=line_color, linewidth=2.0, linestyle="--",
        label=f"TRENDLINE DAILY {level:.3f}", zorder=4,
    )
    ax.scatter(
        [xs[-1]], [price], color=direction_color, edgecolor="white",
        s=58, zorder=6, label=f"PREZZO {price:.3f}",
    )
    volume_ax.bar(xs, frame["Volume"].to_numpy(float), width=.62, color=volume_colors, alpha=.72)
    volume_ax.set_ylabel("VOLUME", color="#273444", fontsize=8)
    ax.set_ylabel("PREZZO", color="#273444", fontsize=9)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=9))
    volume_ax.yaxis.set_major_locator(MaxNLocator(nbins=3))
    tick_idx = np.unique(np.linspace(0, len(frame) - 1, min(8, len(frame)), dtype=int))
    ax.set_xticks(tick_idx)
    ax.set_xlim(-1, len(frame))
    volume_ax.set_xticks(tick_idx)
    stamp_format = "%d/%m" if timeframe == "Daily" else "%d/%m %H:%M"
    volume_ax.set_xticklabels([stamps[i].strftime(stamp_format) for i in tick_idx], fontsize=7)
    plt.setp(ax.get_xticklabels(), visible=False)

    add_project_logo(fig, title)
    add_project_legend(fig, ax, ncol=2, fontsize=6.8)

    distance = item.get("distance")
    distance_text = f"{float(distance):+.2f}%" if distance is not None else "n/d"
    pressure = []
    for key, label in (("c15", "1h"), ("c5", "5m")):
        if item.get(key) is not None:
            pressure.append(f"{label} {float(item[key]):+.2f}%")
    if not pressure:
        for key, label in (("H1", "1h"), ("m5", "5m")):
            if item.get(key) is not None:
                pressure.append(f"{label} {float(item[key]):+.2f}%")
    note = (
        f"{phase}\n"
        f"Prezzo {price:.3f}  |  Trendline {level:.3f}  |  Distanza {distance_text}\n"
        f"Pressione breve: {' · '.join(pressure) if pressure else 'n/d'}\n"
        "Il superamento non equivale a breakout confermato: attendere le conferme indicate nel report."
        if not confirmed else
        f"{phase}\nPrezzo {price:.3f}  |  Trendline {level:.3f}  |  Distanza {distance_text}\n"
        f"Pressione breve: {' · '.join(pressure) if pressure else 'n/d'}"
    )
    fig.text(.075, .075, note, fontsize=8.5, color="#273444", linespacing=1.45,
             bbox={"boxstyle": "round,pad=.5", "fc": "#f5f7f9", "ec": line_color, "alpha": 1})
    source = item.get("daily_source", "Daily") if timeframe == "Daily" else item.get("intraday_sources", {}).get("1h", "1h")
    fig.text(.075, .025, f"{symbol} · {side} · candele {timeframe} ({source}) · ultimo dato {stamps[-1]}",
             fontsize=7.5, color="#526170")

    fig.savefig(path, facecolor="white", dpi=180)
    plt.close(fig)
    return path


def cleanup_chart(path):
    """Remove only temporary charts created by this module."""
    try:
        if path and str(path).startswith(tempfile.gettempdir()):
            os.remove(path)
    except OSError:
        pass
