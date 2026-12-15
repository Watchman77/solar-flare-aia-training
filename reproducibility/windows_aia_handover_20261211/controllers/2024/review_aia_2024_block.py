"""Independently reconcile one released 2024 block without CUDA replay."""

import csv
import gzip
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import torch

from aia_score_2024_block import block_plan, check_pin, load, read, require, sha, write


def worker_exit_is_eligible(receipt, release):
    try:
        actual_bound = receipt["limits"]["seconds"]
        frozen_bound = release["limits"]["score_seconds_per_block"]
        elapsed = receipt["elapsed_seconds"]
        status = receipt["actual_process_exit"]
        termination = receipt["termination"]
    except (KeyError, TypeError):
        return False
    return (type(frozen_bound) is int and frozen_bound > 0
            and type(actual_bound) is int and actual_bound == frozen_bound
            and type(elapsed) in (int, float) and math.isfinite(elapsed) and 0 <= elapsed <= frozen_bound
            and type(status) is int and status == 0 and termination is None)


bundle, out = (Path(value).resolve(strict=True) for value in sys.argv[1:3])
block_id = sys.argv[3]
review_out = Path(sys.argv[4]).resolve(strict=True) if len(sys.argv) == 5 else out
require(not (review_out / "independent_review.json").exists(), "Review output already exists")
release = read(bundle / "release.json")
for name, pin in release["bundle_files"].items():
    check_pin(bundle / name, pin)
for path, pin in release["runtime_files"].items():
    check_pin(Path(path), pin)
root = Path(release["dataset_root"])
plan = block_plan(bundle, release, block_id)
provenance = read(out / "run_provenance.json")
require(provenance["release_sha256"] == sha(bundle / "release.json"), "Release receipt disagrees")
admission = read(out / "ready_for_independent_review.json")
exit_path = out / "actual_exit.json"
check_pin(exit_path, admission["actual_exit_sha256"])
exit_record = read(exit_path)
require(worker_exit_is_eligible(exit_record, release), "Worker exit rejected")
gpu_receipt = read(out / ("gpu_guard_v5.json" if release.get("gpu_guard_source") else "gpu_guard_v4.json"))
require(gpu_receipt["accepted"] and (not release.get("gpu_guard_source") or gpu_receipt["version"] == 5),
        "No successful live GPU guard")
case_file = out / "cases.partial.jsonl"
check_pin(case_file, admission["rows_sha256"])
with case_file.open(encoding="utf-8") as stream:
    results = [json.loads(line) for line in stream]
require(len(results) == plan["stop"] - plan["start"], "Incomplete block predictions")
files = {Path(name).name: root / name for name in plan["frozen_artifacts"]}
for name, digest in plan["frozen_artifacts"].items():
    check_pin(root / name, digest)
check_pin(root / "metadata/pending_blocks.json", plan["block_manifest_sha256"])
block = next(row for row in read(root / "metadata/pending_blocks.json") if row["block"] == block_id)
require(block["stored_year"] == 2024 and block["start"] == plan["start"]
        and block["stop"] == plan["stop"], "Wrong review scope")
with gzip.open(files["index.csv.gz"], "rt", newline="") as stream:
    original = [row for row in csv.DictReader(stream) if row["stored_year"] == "2024"][block["start"]:block["stop"]]
slots = ["history_uri_tminus288", "history_uri_tminus192", "history_uri_tminus96"]
uris = {row[slot] for row in original for slot in slots}
with (bundle / "mapping.csv").open(encoding="utf-8", newline="") as stream:
    mapping = {row["uri"]: row for row in csv.DictReader(stream) if row["uri"] in uris}
scope = set(block["ids"])
canaries = {row["id"]: row for row in read(bundle / "cases_remaining66.json")["cases"] if row["id"] in scope}
require(list(canaries) == plan["original_endpoint_ids"], "Wrong original endpoint coverage")
frozen = read(files["frozen_pipeline.json"])
norm = read(files["normalisation.json"])["sharp"]
sharp = np.load(files["sharp16_raw_three_slot.npy"], mmap_mode="r", allow_pickle=False)
kernel = load("review_kernel", files["sharp16_fusion_kernel_20261001.py"])
adapter = load("review_adapter", files["sharp16_evaluation_inputs_20261002.py"])
model = kernel.TemporalAIASHARPFusion()
model.load_state_dict(torch.load(files["fusion_sharp16_cycle24_final_refit.pt"], map_location="cpu",
                                 weights_only=True), strict=True)
state = adapter.state_digest(model)
worker = read(out / "worker_complete.json")
require(state == worker["model_state_before"] == worker["model_state_after"], "Frozen model state mismatch")


def logistic(value):
    exp_term = math.exp(-abs(value))
    return 1 / (1 + exp_term) if value >= 0 else exp_term / (1 + exp_term)


for i, (row, source) in enumerate(zip(results, original, strict=True)):
    ident = source["target_sample_id"]
    index = int(source["sharp16_row"])
    require(ident == row["id"] == block["ids"][i] and index == row["sharp16_row"] == block["sharp16_rows"][i]
            and row["batch"] == i // 8 and row["stored_year"] == 2024, "Case order or grouping mismatch")
    for name in ("HARPNUM", "NOAA_AR_clean"):
        require(int(source[name]) == row[name], f"Metadata mismatch: {name}")
    require(source["region_component_id"] == row["region_component_id"]
            and int(source["label_48h_final"]) == row["y_true"], "Region or label mismatch")
    require(row["images"] == [mapping[source[slot]] for slot in slots], "Image provenance mismatch")
    tensor = (np.array(sharp[index], dtype=np.float32) - np.array(norm["feature_mean"], dtype=np.float32))
    tensor /= np.array(norm["feature_std"], dtype=np.float32)
    signature = hashlib.sha256(str(tensor.dtype).encode() + str(tensor.shape).encode() + tensor.tobytes()).hexdigest()
    require(signature == row["sharp_sha256"] and re.fullmatch("[0-9a-f]{64}", row["aia_sha256"]), "Tensor digest mismatch")
    raw = row["raw_logit"]
    require(math.isfinite(raw), "Nonfinite logit")
    probability = logistic(frozen["coefficient"] * raw + frozen["intercept"])
    require(math.isclose(logistic(raw), row["raw_probability"], abs_tol=1e-15, rel_tol=0)
            and math.isclose(probability, row["calibrated_probability"], abs_tol=1e-15, rel_tol=0)
            and row["frozen_threshold"] == frozen["threshold"]
            and row["frozen_prediction"] == int(row["calibrated_probability"] >= frozen["threshold"]),
            "Calibration, raw probability or threshold mismatch")
    if ident in canaries:
        expected = canaries[ident]
        require(all(row[k] == expected["tensor_reference"][k] for k in ("aia_sha256", "sharp_sha256")),
                "Original endpoint digest mismatch")
        for key in ("raw_logit", "calibrated_probability"):
            reference = expected["reference"][key]
            require(abs(row[key] - reference) <= 1e-5 + 1e-5 * abs(reference), "Endpoint tolerance mismatch")
        require(row["frozen_prediction"] == expected["reference"]["prediction"], "Endpoint decision mismatch")

require(sum(row["y_true"] for row in results) == block["positives"], "Wrong positive count")
write(review_out / "independent_review.json", {
    "status": "accepted_block_only", "block": block["block"], "cases": len(results), "batches": len(plan["batches"]),
    "unique_image_bindings": len(uris), "positives": block["positives"], "endpoint_references": len(canaries),
    "sharp_tensors_recomputed": len(results), "aia_tensor_digests_against_original_endpoint_references": len(canaries),
    "checkpoint_state_verified": state, "prediction_payload_sha256": sha(case_file),
    "reviewer_sha256": sha(Path(__file__)), "reviewed_worker_exit_sha256": sha(exit_path),
    "full_cohort_metrics": False,
})
print(f"Independent review passed for {block_id}: {len(results)} cases", flush=True)
