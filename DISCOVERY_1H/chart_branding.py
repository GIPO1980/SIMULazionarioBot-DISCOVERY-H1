"""Shared SIMULazionario chart branding and compact top-right legends."""
from __future__ import annotations

from pathlib import Path


def add_project_logo(
    fig,
    label: str | None = None,
    *,
    # Fixed logo viewport: no aspect-driven axes shrink or automatic fitting.
    # Side columns each gain 5 percentage points from the central header.
    label_x: float = 0.46,
    label_y: float = 0.875,
    logo_box=(0.0, 0.0, 0.39, 0.0),
):
    """Place the complete official logo flush-left in the upper header band.

    The logo uses a fixed 39%-wide viewport at x=0. Its height is derived
    only from the SVG's native aspect ratio; the axes never shrink to fit an
    aspect constraint. It stays vertically centered unless a top safety margin
    requires a downward shift. The central header starts at x=0.46; the legend starts at x=0.585.
    """
    import cairosvg
    from io import BytesIO
    from PIL import Image

    logo_path = Path(__file__).resolve().parent / "assets" / "SIMULazionario_logo.svg"
    if not logo_path.is_file():
        raise FileNotFoundError(f"Logo ufficiale mancante: {logo_path}")
    png = cairosvg.svg2png(url=str(logo_path), output_width=900)
    logo = Image.open(BytesIO(png)).convert("RGBA")
    x, _, width, _ = logo_box
    height = width * fig.get_figwidth() / ((logo.width / logo.height) * fig.get_figheight())
    # Center the fixed-size logo on the header; for wide canvases move it down
    # only as much as needed to preserve a small top margin. Never scale to fit.
    y = min(label_y - height / 2, 0.995 - height)
    logo_ax = fig.add_axes([x, y, width, height], facecolor="white")
    # Map the complete SVG viewBox into the fixed axes rectangle. Using 'auto'
    # here prevents Matplotlib from shrinking the active axes to satisfy equal
    # data aspect; native proportions are already encoded in width/height.
    logo_ax.imshow(logo, aspect="auto", interpolation="lanczos", extent=(0, 1, 1, 0))
    logo_ax.set_xlim(0, 1)
    logo_ax.set_ylim(1, 0)
    logo_ax.set_axis_off()
    if label:
        from textwrap import fill
        wrapped = fill(str(label), width=24, break_long_words=False, break_on_hyphens=True)
        fig.text(
            label_x, label_y, wrapped, ha="left", va="center",
            fontsize=8.2, fontweight="bold", color="#263746", linespacing=1.05,
        )
    return logo_ax


def add_project_legend(fig, axes, *, ncol: int = 3, fontsize: float = 6.5):
    """Move plotted-series legends into one compact top-right header counterpart.

    Existing axes legends are removed so the same information is not repeated
    inside the data area. Duplicate labels are shown only once.
    """
    if not isinstance(axes, (tuple, list)):
        axes = [axes]
    handles, labels = [], []
    seen = set()
    for ax in axes:
        for handle, label in zip(*ax.get_legend_handles_labels()):
            if not label or label.startswith("_") or label in seen:
                continue
            seen.add(label)
            handles.append(handle)
            labels.append(label)
        legend = ax.get_legend()
        if legend is not None:
            legend.remove()
    if not handles:
        return None
    return fig.legend(
        handles, labels,
        loc="center",
        bbox_to_anchor=(0.585, 0.79, 0.40, 0.17),
        mode="expand",
        ncol=max(1, min(int(ncol), len(handles))),
        fontsize=fontsize,
        frameon=False,
        handlelength=1.35,
        handletextpad=0.35,
        columnspacing=0.75,
        labelspacing=0.28,
        borderaxespad=0,
    )
