import warnings
import matplotlib
matplotlib.use("Agg")

from matplotlib import pyplot as plt
from matplotlib.font_manager import FontProperties
from matplotlib.backends.backend_pdf import PdfPages

output = __file__.replace("render_test.py", "TEST_FONT_H1.pdf")

fig, ax = plt.subplots(figsize=(11, 5))
ax.plot([1, 2, 3, 4], [1, 4, 2, 5], linewidth=2)

ax.set_title(
    "DISCOVERY H1 - DejaVu Sans",
    fontproperties=FontProperties(
        family="DejaVu Sans", weight="normal"
    )
)

ax.text(
    0.05, 0.85,
    "medium -> normal",
    transform=ax.transAxes,
    fontproperties=FontProperties(
        family="DejaVu Sans", weight="normal"
    )
)

ax.text(
    0.05, 0.70,
    "semibold -> bold",
    transform=ax.transAxes,
    fontproperties=FontProperties(
        family="DejaVu Sans", weight="bold"
    )
)

ax.set_xlabel("Barre H1")
ax.set_ylabel("Valore")
ax.grid(True)

with PdfPages(output) as pdf:
    pdf.savefig(fig, bbox_inches="tight")

plt.close(fig)

print("PDF_TEST_OK:", output)
