"""Statistics on sealed AIA predictions. This module never loads the model."""

import csv
import gzip
import json
import sys
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np

from reconcile_aia_primary_2021_2025 import archive_rows, read, require, sealed_rows, sha


METRICS = ("roc_auc", "average_precision", "trapezoidal_pr_auc", "ap_lift", "brier", "log_loss",
           "ece_10", "tss", "hss2", "precision", "recall", "specificity", "false_positive_rate",
           "false_alarm_ratio", "f1")
BASELINES = ("temporal_aia_19A4", "sharp_logistic_18C2", "sharp_forest_18C2")
YEARS = (2021, 2022, 2023, 2024, 2025, 2026)


def csv_rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def emit(path, rows):
    if not rows:
        raise ValueError(f"Empty table: {path.name}")
    fields = list(dict.fromkeys(name for row in rows for name in row))
    with path.open("x", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if isinstance(v, (float, np.floating)) and not np.isfinite(v) else v)
                             for k, v in row.items()})


def supplementary(root, seal_path):
    directory = root / "aia_2026_v5_results_20261211"
    seal = read(seal_path)
    require(seal["status"] == "sealed_supplementary_2026_only" and seal["cases"] == 12159
            and seal["blocks"] == 24 and seal["prior_inspection_disclosed"], "Unexpected supplementary scope")
    rec = directory / "2026_reconciliation.json"
    require(sha(rec) == seal["reconciliation_sha256"], "Supplementary reconciliation changed")
    expected = read(rec)
    rows = []
    for block, pin in zip(expected["blocks"], seal["evidence"], strict=True):
        require(block["block"] == pin["block"], "Supplementary block order changed")
        folder = directory / pin["block"]
        names = {"cases.partial.jsonl": "predictions_sha256", "actual_exit.json": "score_actual_exit_sha256",
                 "review_actual_exit.json": "review_actual_exit_sha256",
                 "independent_review.json": "independent_review_sha256"}
        for name, key in names.items():
            require(sha(folder / name) == pin[key], f"Supplementary block artifact changed: {name}")
        require(read(folder / "actual_exit.json")["actual_process_exit"] ==
                read(folder / "review_actual_exit.json")["actual_process_exit"] == 0, "Unaccepted supplementary exit")
        with (folder / "cases.partial.jsonl").open(encoding="utf-8") as stream:
            batch = [json.loads(line) for line in stream]
        require(len(batch) == pin["cases"] and all(r["cohort"] == "supplementary_2026" for r in batch),
                "Supplementary payload scope changed")
        rows.extend(batch)
    require([row["id"] for row in rows] == expected["ordered_ids"], "Supplementary order disagrees with seal")
    return rows


def matched(source, predictions, *, frozen, name):
    by_id = {row.get("id", row.get("target_sample_id")): row for row in predictions}
    require(len(by_id) == len(predictions), f"Duplicate prediction IDs: {name}")
    ids = [r["target_sample_id"] for r in source]
    require(all(ident in by_id for ident in ids), f"Unplanned missing matched support: {name}")
    ordered = [by_id[ident] for ident in ids]
    for index, record in zip(source, ordered, strict=True):
        require(int(index["label_48h_final"]) == int(record["y_true"])
                and index["stored_year"] == str(record["stored_year"])
                and int(index["HARPNUM"]) == int(record["HARPNUM"])
                and index["region_component_id"] == record["region_component_id"],
                f"ID/label/region mismatch: {name}")
        if frozen:
            require(int(record["sharp16_row"]) == int(index["sharp16_row"]), "Frozen SHARP row mismatch")
    probability = np.array([float(row["calibrated_probability"]) for row in ordered])
    raw = np.array([float(row["raw_probability"]) for row in ordered])
    threshold = np.array([float(row["frozen_threshold"]) for row in ordered])
    decision = np.array([int(row.get("frozen_prediction", row.get("prediction"))) for row in ordered])
    require(np.isfinite(probability).all() and np.isfinite(raw).all()
            and np.all((probability >= 0) & (probability <= 1))
            and np.all((raw >= 0) & (raw <= 1)), f"Invalid probability: {name}")
    require(np.unique(threshold).size == 1 and 0 < threshold[0] < 1
            and np.array_equal(probability >= threshold, decision), f"Frozen decision mismatch: {name}")
    return probability, raw, decision, float(threshold[0])


def ratio(top, bottom):
    return top / bottom if bottom else float("nan")


def bins_for(p, n=10):
    return np.minimum((p * n).astype(int), n - 1)


class Statistic:
    """Ranking statistics with exact tie handling and integer resample weights."""

    def __init__(self, labels, probability, decision):
        self.y, self.p, self.dec = labels, probability, decision
        self.bins = bins_for(probability)
        self.err = (probability - labels) ** 2
        clipped = np.clip(probability, np.finfo(float).eps, 1 - np.finfo(float).eps)
        self.loss = -np.where(labels, np.log(clipped), np.log1p(-clipped))
        self.order = np.argsort(-probability, kind="stable")
        sorted_p = probability[self.order]
        self.starts = np.r_[0, np.flatnonzero(sorted_p[1:] != sorted_p[:-1]) + 1]
        self.sorted_y = labels[self.order]

    def reliability(self, weights):
        n = np.bincount(self.bins, weights, minlength=10)
        positives = np.bincount(self.bins, weights * self.y, minlength=10)
        summed = np.bincount(self.bins, weights * self.p, minlength=10)
        return n, positives, summed

    def get(self, weights):
        n = float(weights.sum())
        tp, fp, fn, tn = np.bincount(2 * (1 - self.dec) + (1 - self.y), weights, minlength=4)
        positive, negative = tp + fn, tn + fp
        tpr, fpr = ratio(tp, positive), ratio(fp, negative)
        ap = auc = pr_area = float("nan")
        if positive and negative:
            w = weights[self.order]
            p_g = np.add.reduceat(w * self.sorted_y, self.starts)
            n_g = np.add.reduceat(w * (1 - self.sorted_y), self.starts)
            keep = p_g + n_g > 0
            p_g, n_g = p_g[keep], n_g[keep]
            cum_p, cum_n = np.cumsum(p_g), np.cumsum(n_g)
            precision = cum_p / (cum_p + cum_n)
            recall = cum_p / positive
            ap = np.sum(precision * p_g) / positive
            auc = np.sum(n_g * (cum_p - 0.5 * p_g)) / (positive * negative)
            pr_area = np.trapezoid(np.r_[1, precision], np.r_[0, recall]) if hasattr(np, "trapezoid") else np.trapz(
                np.r_[1, precision], np.r_[0, recall])
        _, bin_y, bin_p = self.reliability(weights)
        return dict(n=int(n), positives=int(positive), prevalence=ratio(positive, n),
                    tn=int(tn), fp=int(fp), fn=int(fn), tp=int(tp), roc_auc=auc,
                    average_precision=ap, trapezoidal_pr_auc=pr_area, ap_lift=ratio(ap, positive / n),
                    brier=np.sum(weights * self.err) / n, log_loss=np.sum(weights * self.loss) / n,
                    ece_10=np.abs(bin_y - bin_p).sum() / n,
                    tss=tpr - fpr, hss2=ratio(2 * (tp * tn - fp * fn),
                                              positive * (fn + tn) + (tp + fp) * negative),
                    precision=ratio(tp, tp + fp), recall=tpr, specificity=ratio(tn, negative),
                    false_positive_rate=fpr, false_alarm_ratio=ratio(fp, tp + fp),
                    f1=ratio(2 * tp, 2 * tp + fp + fn))


def interval(values, guard, repetitions):
    values = np.asarray(values)
    valid = values[np.isfinite(values)]
    first = values[:repetitions // 2]
    first = first[np.isfinite(first)]
    accepted = guard and len(valid) >= 0.9 * repetitions
    current = np.quantile(valid, [0.025, 0.975]) if accepted else (None, None)
    initial = np.quantile(first, [0.025, 0.975]) if accepted and len(first) >= 0.45 * repetitions else (None, None)
    return {"attempted": repetitions, "valid": len(valid), "undefined": repetitions - len(valid),
            "ci_low": current[0], "ci_high": current[1],
            "first_half_low": initial[0], "first_half_high": initial[1],
            "interval_status": "estimated" if accepted else "withheld_low_group_support_or_valid_draws"}


def group_codes(index, method):
    if method == "region_component":
        names = [row["region_component_id"] for row in index]
        require(all(names), "Missing region component")
        strata = None
    else:
        times = [datetime.fromisoformat(row["issue_utc"]) for row in index]
        names = [value.strftime("%Y-%m") for value in times]
        strata = True
    unique, codes = np.unique(names, return_inverse=True)
    if strata:
        years = np.array([month[:4] for month in unique])
        partitions = [np.flatnonzero(years == year) for year in np.unique(years)]
    else:
        partitions = [np.arange(len(unique))]
    return unique, codes, partitions


def bootstrap(label, index, models, raw_cal, method, config):
    primary = models["fusion"]
    groups, codes, partitions = group_codes(index, method)
    y = primary.y
    positives, negatives = len(set(codes[y == 1])), len(set(codes[y == 0]))
    support = min(positives, negatives) >= config["minimum_class_groups"]
    repeats = config["replicates"]
    rng = np.random.default_rng(config["seed"])
    metric_draws = {key: {metric: [] for metric in METRICS} for key in models}
    deltas = {key: {metric: [] for metric in METRICS} for key in models if key != "fusion"}
    reliability = {kind: [[] for _ in range(10)] for kind in raw_cal} if method == "region_component" else {}
    for _ in range(repeats):
        w = np.zeros(len(groups))
        for p in partitions:
            draw = rng.integers(0, len(p), size=len(p))
            w[p] = np.bincount(draw, minlength=len(p))
        weights = w[codes]
        stats = {key: model.get(weights) for key, model in models.items()}
        for key, summary in stats.items():
            for metric in METRICS:
                metric_draws[key][metric].append(summary[metric])
                if key in deltas:
                    deltas[key][metric].append(stats["fusion"][metric] - summary[metric])
        for kind, bins in reliability.items():
            n, events, _ = raw_cal[kind].reliability(weights)
            for i, values in enumerate(bins):
                values.append(ratio(events[i], n[i]))
    output = []
    identity = {"scope": label, "method": method, "resampling_groups": len(groups),
                "positive_groups": positives, "negative_groups": negatives, "seed": config["seed"]}
    for key, draws in metric_draws.items():
        if key == "fusion":
            for metric, values in draws.items():
                output.append(identity | {"comparison": "fusion", "metric": metric}
                              | interval(values, support, repeats))
    for key, draws in deltas.items():
        for metric, values in draws.items():
            output.append(identity | {"comparison": f"fusion_minus_{key}", "metric": metric}
                          | interval(values, support, repeats))
    reliability_rows = []
    for kind, bins in reliability.items():
        model = raw_cal[kind]
        for i, draws in enumerate(bins):
            inside = model.bins == i
            p = len(set(codes[inside & (y == 1)]))
            n = len(set(codes[inside & (y == 0)]))
            reliability_rows.append({"scope": label, "probability": kind, "bin": i,
                                     "positive_regions": p, "negative_regions": n}
                                    | interval(draws, min(p, n) >= config["minimum_class_groups"], repeats))
    return output, reliability_rows


def calibration_points(model, scope, kind):
    rows = []
    for scheme in ("10_equal_width", "20_equal_width", "10_equal_frequency_tie_preserving"):
        if scheme.endswith("equal_width"):
            edges = np.linspace(0, 1, int(scheme.split("_")[0]) + 1)
        else:
            edges = np.unique(np.r_[0., np.quantile(model.p, np.arange(1, 10) / 10), 1.])
        bins = np.searchsorted(edges[1:-1], model.p, side="right")
        for i, (lo, hi) in enumerate(zip(edges[:-1], edges[1:], strict=True)):
            use = bins == i
            n = int(use.sum())
            positive = int(model.y[use].sum())
            rows.append(dict(scope=scope, probability=kind, scheme=scheme, bin=i, lower=lo, upper=hi,
                             cases=n, positives=positive, mean_probability=float(model.p[use].mean()) if n else None,
                             observed_frequency=positive / n if n else None))
    return rows


def main(plan_path, out):
    plan = read(plan_path)
    for path, expected in plan["input_sha256"].items():
        require(sha(Path(path)) == expected, f"Pinned input changed: {Path(path).name}")
    config = plan["analysis"]
    root = Path(plan["run_root"])
    primary = csv_rows(Path(plan["primary_index"]))
    supplement = csv_rows(Path(plan["supplementary_index"]))
    require(len(primary) == 45403 and len(supplement) == 12159, "Frozen cohort support changed")
    with zipfile.ZipFile(plan["historical_zip"]) as archive:
        cases = {year: (archive_rows(archive, year)[0] if year in (2021, 2025) else sealed_rows(root, year)[0])
                 for year in range(2021, 2026)}
    cases[2026] = supplementary(root, Path(plan["supplementary_seal"]))
    raw_primary = [record for year in range(2021, 2026) for record in cases[year]]
    rows_by_scope = {"primary_2021_2025": primary, "supplementary_2026": supplement}
    predictions = {"primary_2021_2025": raw_primary, "supplementary_2026": cases[2026]}
    baseline_predictions = {key: csv_rows(Path(plan["baselines"][key])) for key in BASELINES}
    points, annual, coverage, bins, uncertainty, bands, comparisons, ece = [], [], [], [], [], [], [], []
    for scope, index in rows_by_scope.items():
        p, raw, decision, threshold = matched(index, predictions[scope], frozen=True, name=scope)
        require(threshold == plan["frozen_threshold"], "Frozen threshold pin disagrees")
        labels = np.array([int(row["label_48h_final"]) for row in index])
        require(np.all(np.isin(labels, (0, 1))), "Invalid event labels")
        model = Statistic(labels, p, decision)
        raw_cal = {"raw": Statistic(labels, raw, decision), "calibrated": model}
        weights = np.ones(len(index))
        primary_point = model.get(weights)
        for key, stats in raw_cal.items():
            summary = stats.get(weights)
            if key == "raw":
                summary = {k: summary[k] for k in ("n", "positives", "prevalence", "roc_auc",
                           "average_precision", "trapezoidal_pr_auc", "ap_lift", "brier", "log_loss", "ece_10")}
            points.append({"scope": scope, "model": "fusion", "probability": key,
                           "frozen_threshold": threshold if key == "calibrated" else None} | summary)
            rows = calibration_points(stats, scope, key)
            bins.extend(rows)
            for scheme in sorted({row["scheme"] for row in rows}):
                used = [row for row in rows if row["scheme"] == scheme and row["cases"]]
                ece.append(dict(scope=scope, probability=key, scheme=scheme, nonempty_bins=len(used),
                                ece=sum(row["cases"] * abs(row["mean_probability"] - row["observed_frequency"])
                                        for row in used) / len(index)))
        years = np.array([int(r["stored_year"]) for r in index])
        for year in np.unique(years):
            mask = years == year
            sub = Statistic(labels[mask], p[mask], decision[mask]).get(np.ones(mask.sum()))
            raw_year = Statistic(labels[mask], raw[mask], decision[mask]).get(np.ones(mask.sum()))
            annual.append(dict(scope=scope, year=int(year), frozen_threshold=threshold,
                               raw_brier=raw_year["brier"], raw_log_loss=raw_year["log_loss"],
                               raw_ece_10=raw_year["ece_10"], **sub))
            year_rows = [row for row in index if row["stored_year"] == str(year)]
            has_boundary_field = all("label_boundary_review_required" in row for row in year_rows)
            coverage.append(dict(scope=scope, year=int(year), reference="frozen_cohort",
                cohort_cases=len(year_rows), predictions=len(year_rows), matched_cases=len(year_rows),
                region_components=len({row["region_component_id"] for row in year_rows}),
                positive_region_components=len({row["region_component_id"] for row in year_rows
                                                if row["label_48h_final"] == "1"}),
                missing_predictions=0, missing_region=sum(not row["region_component_id"] for row in year_rows),
                missing_issue_utc=sum(not row["issue_utc"] for row in year_rows),
                missing_required_uri_slots=sum(not row[f"history_uri_tminus{h}"]
                                               for row in year_rows for h in (288, 192, 96)),
                label_boundary_field_available=has_boundary_field,
                label_boundary_review_flags=sum(row["label_boundary_review_required"].lower() in ("1", "true")
                                                for row in year_rows) if has_boundary_field else None))
        models = {"fusion": model}
        if scope == "primary_2021_2025":
            for key, records in baseline_predictions.items():
                bp, _, bd, bt = matched(index, records, frozen=False, name=key)
                baseline = Statistic(labels, bp, bd)
                models[key] = baseline
                baseline_point = baseline.get(weights)
                points.append(dict(scope=scope, model=key, probability="calibrated", frozen_threshold=bt)
                              | baseline_point)
                for metric in METRICS:
                    comparisons.append(dict(scope=scope, baseline=key, matched_cases=len(index), metric=metric,
                                            fusion=primary_point[metric], baseline_value=baseline_point[metric],
                                            fusion_minus_baseline=primary_point[metric] - baseline_point[metric]))
                for y in [*YEARS[:-1], None]:
                    fusion_n = len(index) if y is None else int((years == y).sum())
                    base_n = len(records) if y is None else sum(int(r["stored_year"]) == y for r in records)
                    coverage.append(dict(scope=scope, year=y or "all", reference=key,
                        cohort_cases=fusion_n, baseline_cases=base_n, matched_cases=fusion_n,
                        fusion_only=0, baseline_only=base_n-fusion_n, matched_fraction_of_baseline=fusion_n/base_n))
        for method in ("region_component", "calendar_month_within_year"):
            u, r = bootstrap(scope, index, models, raw_cal, method, config)
            uncertainty.extend(u)
            bands.extend(r)
            print(f"{scope} {method}: {config['replicates']} fixed draws complete", flush=True)
    for name, rows in [("point_metrics", points), ("annual_descriptive", annual), ("coverage_missingness", coverage),
                       ("reliability_bins", bins), ("uncertainty", uncertainty), ("reliability_intervals", bands),
                       ("matched_differences", comparisons), ("ece_sensitivity", ece)]:
        emit(out / (name + ".csv"), rows)


if __name__ == "__main__":
    main(*(Path(arg) for arg in sys.argv[1:]))
