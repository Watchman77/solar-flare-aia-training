"""Render separate primary and supplementary reliability figures from saved tables."""

import csv
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


out = Path(sys.argv[1])
with (out / "reliability_bins.csv").open(encoding="utf-8", newline="") as stream:
    bins = list(csv.DictReader(stream))
with (out / "reliability_intervals.csv").open(encoding="utf-8", newline="") as stream:
    intervals = {(row["scope"], row["probability"], int(row["bin"])): row for row in csv.DictReader(stream)}

for scope, title, disclosure in [
    ("primary_2021_2025", "Primary 2021–2025", "45,403 frozen cases • prior test-period inspection disclosed"),
    ("supplementary_2026", "Supplementary 2026", "12,159 frozen cases • prior 2026 inspection disclosed"),
]:
    fig, axes = plt.subplots(2, 2, figsize=(10.4, 7.5), sharex="col", layout="constrained",
                            gridspec_kw={"height_ratios": [3, 1]})
    fig.suptitle(f"{title} reliability and score support\n{disclosure}", fontsize=15)
    for j, (kind, color) in enumerate([("raw", "#63528f"), ("calibrated", "#006d77")]):
        top, bottom = axes[:, j]
        selected = [r for r in bins if r["scope"] == scope and r["probability"] == kind
                    and r["scheme"] == "10_equal_width"]
        top.plot([0, 1], [0, 1], linestyle="--", color="#718096", lw=1, label="Perfect reliability")
        shown = [row for row in selected if int(row["cases"])]
        x = [float(row["mean_probability"]) for row in shown]
        y = [float(row["observed_frequency"]) for row in shown]
        top.plot(x, y, "o", color=color, markersize=5, label="Observed frequency", zorder=3)
        for row in shown:
            band = intervals[(scope, kind, int(row["bin"]))]
            if band["interval_status"] == "estimated":
                px = float(row["mean_probability"])
                lo, hi = float(band["ci_low"]), float(band["ci_high"])
                top.vlines(px, lo, hi, color=color, lw=1.6)
                top.hlines([lo, hi], px - .008, px + .008, color=color, lw=1)
        top.set_title(kind.capitalize() + " probabilities", loc="left", fontweight="bold")
        top.set(xlim=(-.025, 1.025), ylim=(-.025, 1.025), ylabel="Observed event frequency" if j == 0 else None)
        top.set_aspect("equal", adjustable="box")
        top.grid(alpha=.2)
        top.legend(loc="upper left", fontsize=8, frameon=False)
        offset = np.array([float(row["lower"]) for row in selected])
        n = np.array([int(row["cases"]) for row in selected])
        positives = np.array([int(row["positives"]) for row in selected])
        bottom.bar(offset + .05, np.where(n > 0, n, np.nan), width=.083,
                   color=color, alpha=.28, label="All cases")
        bottom.bar(offset + .05, np.where(positives > 0, positives, np.nan), width=.05,
                   color=color, label="Positive cases")
        bottom.set_yscale("log")
        bottom.set(xlabel="Predicted event probability", ylabel="Bin count (log)" if j == 0 else None,
                   ylim=(.8, max(n) * 2.3))
        bottom.grid(axis="y", alpha=.2)
        bottom.legend(loc="upper right", fontsize=8, frameon=False)
    fig.supxlabel("10 equal-width bins. Vertical bars show 95% region-bootstrap intervals where supported.",
                 fontsize=9)
    fig.savefig(out / f"{scope}_reliability.png", dpi=170, facecolor="white")
    fig.savefig(out / f"{scope}_reliability.pdf", facecolor="white")
    plt.close(fig)
