"""Render case-level diagnostics from sealed receipts or the public plotting table."""
import argparse
import csv
import hashlib
import json
import math
import statistics
from pathlib import Path


CONDITIONS = {
    "reference_sensitivity": ("mean", "median"),
    "reset_sensitivity": ("head", "head_temporal", "all"),
}
LABELS = dict(mean="Mean reference", median="Median reference", head="Head",
              head_temporal="Head + temporal", all="Full model")
BRANCHES = ("AIA", "SHARP")
COLORS = ("#31658c", "#be6549", "#3c806c", "#85548a")


def checked_rows(run, register, pin):
    path = run.with_suffix(".acceptance_seal.json")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError("Untrusted acceptance seal")
    seal = json.loads(raw)
    for relative in ("controls_worker/complete.json", "controls_reviewer/complete.json", "controls_review.json"):
        data = (run / relative).read_bytes()
        if hashlib.sha256(data).hexdigest() != seal["manifest"][relative]:
            raise ValueError(f"Changed receipt: {relative}")
    worker, reviewer = [json.loads((run / f"controls_{role}/complete.json").read_bytes())
                        for role in ("worker", "reviewer")]
    if worker["rows"] != reviewer["rows"] or seal["counts"] != {"zero": 7, "controls": 77}:
        raise ValueError("Accepted support or exact replay changed")
    targets = json.loads(register.read_bytes())["selected"]
    if [item["id"] for item in targets] != [item["id"] for item in worker["rows"]]:
        raise ValueError("Unexpected case order")
    components = {v: i for i, v in enumerate(dict.fromkeys(x["component"] for x in targets), 1)}
    if len(components) != 4:
        raise ValueError("Unexpected component support")
    rows = []
    for slot, (target, record) in enumerate(zip(targets, worker["rows"]), 1):
        for condition in record["conditions"]:
            reset = condition["reset"]
            for comparison in condition["comparison"]:
                value = comparison["signed_cosine"]
                if comparison["zero_norm"] or not math.isfinite(value) or abs(value) > 1.0000001:
                    raise ValueError("Undefined or invalid signed cosine")
                rows.append(dict(case=slot, component=components[target["component"]], stratum=target["stratum"],
                                 condition=reset["stage"] if reset else condition["reference"],
                                 seed=reset["seed"] if reset else "", branch=BRANCHES[comparison["branch"]],
                                 signed_cosine=value))
    if len(rows) != 154:
        raise ValueError("Incomplete reference or reset comparisons")
    return rows


def render(rows, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    for name, conditions in CONDITIONS.items():
        fig, axes = plt.subplots(1, 2, figsize=(8.5, 3.8), sharex=True, sharey=True)
        fig.subplots_adjust(left=.20, right=.97, top=.77, bottom=.25, wspace=.10)
        fig.suptitle("Reference sensitivity" if name.startswith("reference") else "Parameter-reset sensitivity",
                     x=.5, y=.97, fontsize=15, fontweight="bold")
        fig.text(.5, .87, "Signed cosine against each case’s intact zero-reference map · 256 steps",
                 ha="center", fontsize=9)
        for ax, branch in zip(axes, BRANCHES):
            ax.set_title(branch, loc="left", fontweight="bold")
            ax.set_xlim(-1.04, 1.04)
            ax.set_ylim(len(conditions) - .45, -.45)
            ax.set_xticks([-1, -.5, 0, .5, 1])
            ax.set_yticks(range(len(conditions)), labels=[LABELS[x] for x in conditions])
            ax.grid(axis="x", color="#d8dce1", linewidth=.6)
            ax.axvline(0, color="#606a76", linewidth=.9)
            ax.spines[["top", "right", "left"]].set_visible(False)
            ax.tick_params(axis="y", length=0)
            for position, condition in enumerate(conditions):
                points = [r for r in rows if r["branch"] == branch and r["condition"] == condition]
                if len(points) != (7 if name.startswith("reference") else 21):
                    raise ValueError("Unexpected plot support")
                for row in points:
                    jitter = (int(row["case"]) - 4) * .075
                    if row["seed"]:
                        jitter += (int(row["seed"]) % 10 - 2) * .021
                    ax.scatter(float(row["signed_cosine"]), position + jitter, s=19,
                               color=COLORS[int(row["component"]) - 1], alpha=.86, linewidths=0)
        fig.legend([Line2D([], [], marker="o", linestyle="none", color=c, markersize=5) for c in COLORS],
                   [f"Component {i}" for i in range(1, 5)], loc="lower center", ncol=4,
                   bbox_to_anchor=(.5, .085), frameon=False, fontsize=8)
        fig.text(.5, .045, "Seven previously inspected cases · repeated components · descriptive diagnostics",
                 ha="center", fontsize=8)
        fig.savefig(out / f"{name}.png", dpi=130, metadata={"Software": "Matplotlib"})
        plt.close(fig)


def summarize(rows, out):
    with (out / "control_ranges.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("condition", "branch", "comparisons", "min", "median", "max"))
        for condition in sum(CONDITIONS.values(), ()):
            for branch in BRANCHES:
                values = [float(r["signed_cosine"]) for r in rows
                          if r["condition"] == condition and r["branch"] == branch]
                writer.writerow((condition, branch, len(values), min(values), statistics.median(values), max(values)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--run", type=Path)
    parser.add_argument("--targets", type=Path)
    parser.add_argument("--seal-sha256")
    parser.add_argument("--plot-table", type=Path)
    args = parser.parse_args()
    args.out.mkdir()
    if args.plot_table:
        with args.plot_table.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
    else:
        rows = checked_rows(args.run, args.targets, args.seal_sha256)
        with (args.out / "control_figure_points.csv").open("x", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, rows[0])
            writer.writeheader()
            writer.writerows(rows)
    summarize(rows, args.out)
    render(rows, args.out)


if __name__ == "__main__":
    main()
