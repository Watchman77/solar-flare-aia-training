"""Independent sklearn check against the pinned saved probabilities and decisions."""

import csv
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
from sklearn.metrics import (average_precision_score, brier_score_loss, cohen_kappa_score,
                             confusion_matrix, log_loss, roc_auc_score)

from aia_cohort_statistics import BASELINES, csv_rows, supplementary
from reconcile_aia_primary_2021_2025 import archive_rows, read, require, sealed_rows, sha


def table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def equal(actual, expected, name):
    require(np.isclose(float(actual), expected, rtol=1e-11, atol=1e-13), f"Independent metric mismatch: {name}")


def check(y, p, decision, row):
    tn, fp, fn, tp = confusion_matrix(y, decision, labels=[0, 1]).ravel()
    expected = dict(roc_auc=roc_auc_score(y, p), average_precision=average_precision_score(y, p),
                    brier=brier_score_loss(y, p), log_loss=log_loss(y, p, labels=[0, 1]),
                    tn=tn, fp=fp, fn=fn, tp=tp, n=len(y), positives=int(y.sum()),
                    tss=tp/(tp + fn) - fp/(fp + tn), hss2=cohen_kappa_score(y, decision))
    for name, value in expected.items():
        equal(row[name], value, name)


def main(plan_path, out):
    plan = read(plan_path)
    for path, expected in plan["input_sha256"].items():
        require(sha(Path(path)) == expected, f"Changed input during independent review: {Path(path).name}")
    require(read(out / "analysis_actual_exit.json")["actual_process_exit"] == 0, "Analysis exit did not pass")
    root = Path(plan["run_root"])
    frozen = {label: csv_rows(Path(plan[key])) for label, key in
              [("primary_2021_2025", "primary_index"), ("supplementary_2026", "supplementary_index")]}
    with zipfile.ZipFile(plan["historical_zip"]) as archive:
        p = [row for year in range(2021, 2026) for row in
             (archive_rows(archive, year)[0] if year in (2021, 2025) else sealed_rows(root, year)[0])]
    populations = {"primary_2021_2025": p, "supplementary_2026": supplementary(root, Path(plan["supplementary_seal"]))}
    points = {(r["scope"], r["model"], r["probability"]): r for r in table(out / "point_metrics.csv")}
    annual = {int(r["year"]): r for r in table(out / "annual_descriptive.csv")}
    reliability = table(out / "reliability_bins.csv")
    matched_rows = table(out / "matched_differences.csv")
    checks = []
    for scope, index in frozen.items():
        ids = [row["target_sample_id"] for row in index]
        y = np.asarray([int(row["label_48h_final"]) for row in index])
        years = np.asarray([int(row["stored_year"]) for row in index])
        predictions = {"fusion": populations[scope]}
        if scope == "primary_2021_2025":
            predictions.update({key: csv_rows(Path(plan["baselines"][key])) for key in BASELINES})
        for model, data in predictions.items():
            by_id = {r.get("id", r.get("target_sample_id")): r for r in data}
            require(len(by_id) == len(data) and set(ids) <= by_id.keys(), "Duplicate or missing review support")
            ordered = [by_id[ident] for ident in ids]
            require(np.array_equal(y, [int(r["y_true"]) for r in ordered]), "Independent label mismatch")
            values = np.asarray([float(r["calibrated_probability"]) for r in ordered])
            flags = np.asarray([int(r.get("frozen_prediction", r.get("prediction"))) for r in ordered])
            check(y, values, flags, points[scope, model, "calibrated"])
            if model == "fusion":
                raw = np.asarray([float(r["raw_probability"]) for r in ordered])
                for col, v in [("raw", raw), ("calibrated", values)]:
                    rows = [r for r in reliability if r["scope"] == scope and r["probability"] == col
                            and r["scheme"] == "10_equal_width"]
                    independent_counts = np.histogram(v, bins=np.linspace(0., 1., 11))[0]
                    independent_events = np.histogram(v[y == 1], bins=np.linspace(0., 1., 11))[0]
                    # Decimal boundary representations can differ by one ULP.
                    if not np.array_equal(independent_counts, [int(r["cases"]) for r in rows]):
                        per_bin = [np.minimum(np.floor(v * 10), 9) == i for i in range(10)]
                        independent_counts = [int(mask.sum()) for mask in per_bin]
                        independent_events = [int(y[mask].sum()) for mask in per_bin]
                    require(np.array_equal(independent_counts, [int(r["cases"]) for r in rows])
                            and np.array_equal(independent_events, [int(r["positives"]) for r in rows]),
                            "Independent reliability totals differ")
                    equal(points[scope, "fusion", col]["brier"], brier_score_loss(y, v), "probability Brier")
                    equal(points[scope, "fusion", col]["log_loss"], log_loss(y, v, labels=[0, 1]), "probability log loss")
                for year in set(years):
                    use = years == year
                    check(y[use], values[use], flags[use], annual[year])
            checks.append({"scope": scope, "model": model, "cases": len(y), "passed": True})
    for row in matched_rows:
        equal(row["fusion_minus_baseline"], float(row["fusion"]) - float(row["baseline_value"]),
              "paired point difference")
        require(int(row["matched_cases"]) == 45403, "Matched support count differs")
    write = {"status": "independent_numerical_review_passed", "scopes": checks,
             "plan_sha256": sha(plan_path), "reviewer_sha256": sha(Path(__file__)),
             "checks": ["ROC AUC, average precision, Brier, log loss and operating counts using sklearn",
                        "TSS and Cohen kappa independently checked against HSS2",
                        "six annual summaries and raw/calibrated reliability counts",
                        "three paired point-difference tables and their common support"],
             "separate_visual_inspection_required": True}
    with (out / "independent_numerical_review.json").open("x", encoding="utf-8") as stream:
        json.dump(write, stream, indent=2)
        stream.write("\n")
    print("Independent headline and coverage checks passed")


if __name__ == "__main__":
    main(*(Path(arg) for arg in sys.argv[1:]))
