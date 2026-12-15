"""Score one released 2024 block using pinned read-only inputs."""

import csv
import ctypes
import gzip
import hashlib
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

from aia_windows_controller_inputs import verified_image


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def check_pin(path, digest):
    require(sha(path).lower() == digest.lower(), f"Changed input: {path}")


def block_plan(bundle, release, block_id):
    entry = next((entry for entry in release["blocks"] if entry["block"] == block_id), None)
    require(entry is not None, "Block is outside the continuation release")
    path = bundle / "plans" / (block_id + ".json")
    check_pin(path, entry["plan_sha256"])
    plan = read(path)
    require(plan["block"] == block_id and plan["cohort"] == "primary_cycle25" and plan["year"] == 2024,
            "Unexpected block plan")
    return plan


def main(bundle, out, block_id):
    import numpy as np
    import torch
    from scipy.special import expit

    release = read(bundle / "release.json")
    root = Path(release["dataset_root"]).resolve(strict=True)
    for name, pin in release["bundle_files"].items():
        check_pin(bundle / name, pin)
    for path, pin in release["runtime_files"].items():
        check_pin(Path(path), pin)
    require(Path(sys.executable).resolve() == Path(release["python"]).resolve(), "Wrong Python runtime")
    require(np.__version__ == "2.2.6" and torch.__version__ == "2.14.0+cu130", "Wrong numerical runtime")
    plan = block_plan(bundle, release, block_id)
    for name, pin in plan["frozen_artifacts"].items():
        check_pin(root / name, pin)
    check_pin(root / "metadata/pending_blocks.json", plan["block_manifest_sha256"])
    check_pin(bundle / "mapping.csv", plan["mapping_sha256"])
    check_pin(bundle / "candidate.dll", plan["candidate_sha256"])
    pending = read(root / "metadata/pending_blocks.json")
    require(len(pending) == 87 and all(b["stored_year"] in (2022, 2023, 2024, 2026) for b in pending),
            "Pending support changed")
    block = next(block for block in pending if block["block"] == plan["block"])
    require(block["stored_year"] == 2024 and block["start"] == plan["start"]
            and block["stop"] == plan["stop"], "Block boundaries changed")
    ids = [case for batch in plan["batches"] for case in batch]
    require(ids == block["ids"] and len(ids) == len(set(ids)) == block["n"]
            and plan["batches"] == [ids[i:i + 8] for i in range(0, len(ids), 8)]
            and len(plan["batches"][-1]) == block["original_last_batch_size"],
            "Case order or batch grouping changed")

    files = {Path(name).name: root / name for name in plan["frozen_artifacts"]}
    with gzip.open(files["index.csv.gz"], "rt", newline="") as source:
        rows = [row for row in csv.DictReader(source) if row["stored_year"] == "2024"][block["start"]:block["stop"]]
    require([row["target_sample_id"] for row in rows] == ids, "Frozen index order changed")
    require([int(row["sharp16_row"]) for row in rows] == block["sharp16_rows"], "SHARP index changed")
    require(sum(int(row["label_48h_final"]) for row in rows) == block["positives"], "Labels changed")
    slots = ["history_uri_tminus288", "history_uri_tminus192", "history_uri_tminus96"]
    uris = {row[slot] for row in rows for slot in slots}
    require(uris == set(block["image_uris"]), "Object support changed")
    with (bundle / "mapping.csv").open(encoding="utf-8", newline="") as stream:
        images = {record["uri"]: record for record in csv.DictReader(stream) if record["uri"] in uris}
    require(images.keys() == uris, "Missing object mapping")
    scope = set(ids)
    canaries = {row["id"]: row for row in read(bundle / "cases_remaining66.json")["cases"] if row["id"] in scope}
    require(list(canaries) == plan["original_endpoint_ids"], "Original endpoint support changed")

    frozen = read(files["frozen_pipeline.json"])
    for key, name in [("model", "fusion_sharp16_cycle24_final_refit.pt"), ("normalisation", "normalisation.json"),
                      ("calibrator", "platt_calibrator.json"), ("threshold", "operating_threshold.json")]:
        check_pin(files[name], frozen[f"{key}_sha256"])
    require(frozen["comparison"] == ">=" and frozen["runtime"]["batch_size"] == 8, "Frozen runtime contract mismatch")
    norm = read(files["normalisation.json"])
    kernel = load("frozen_kernel", files["sharp16_fusion_kernel_20261001.py"])
    adapter = load("frozen_adapter", files["sharp16_evaluation_inputs_20261002.py"])
    library = ctypes.CDLL(str(bundle / "candidate.dll"))
    native = library.candidate_asinh
    float_pointer = ctypes.POINTER(ctypes.c_float)
    native.argtypes = (float_pointer, float_pointer, ctypes.c_uint64)
    native.restype = ctypes.c_int
    sharp = np.load(files["sharp16_raw_three_slot.npy"], mmap_mode="r", allow_pickle=False)
    adapter.configure(kernel, norm, sharp)

    timings = {"verified_hdd_read_and_hash_seconds": 0.0, "decode_and_preprocessing_seconds": 0.0,
               "cuda_forward_seconds": 0.0, "image_opens": 0}

    def image(record):
        start = time.perf_counter()
        with verified_image(root, record) as verified:
            opened = time.perf_counter()
            timings["verified_hdd_read_and_hash_seconds"] += opened - start
            timings["image_opens"] += 1
            with np.load(verified, allow_pickle=False) as data:
                adapter.channels(data, kernel.EXPECTED_CHANNELS)
                raw = data["x"]
                require(raw.shape == (512, 512, 6) and np.isfinite(raw).all(), "Invalid frozen AIA input")
                raw = raw.astype(np.float32, copy=False)
        scaled = np.ascontiguousarray(raw / kernel.aia_scale.reshape(1, 1, 6))
        transformed = np.empty_like(scaled)
        require(native(scaled.ctypes.data_as(float_pointer), transformed.ctypes.data_as(float_pointer),
                       scaled.size) == 0, "Verified SVML candidate refused input")
        normalized = (transformed - kernel.aia_mean.reshape(1, 1, 6)) / kernel.aia_std.reshape(1, 1, 6)
        tensor = torch.from_numpy(normalized).permute(2, 0, 1).contiguous()
        result = torch.nn.functional.interpolate(tensor[None], size=(256, 256), mode="bilinear",
                                                 align_corners=False)[0]
        timings["decode_and_preprocessing_seconds"] += time.perf_counter() - opened
        return result

    reference = load("diagnostic_reference", bundle / "run_diagnostic.py")
    torch.set_num_threads(2)
    torch.set_float32_matmul_precision("highest")
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.allow_tf32 = True
    torch.backends.cuda.matmul.allow_tf32 = False
    model = kernel.TemporalAIASHARPFusion()
    model.load_state_dict(torch.load(files["fusion_sharp16_cycle24_final_refit.pt"], map_location="cpu",
                                     weights_only=True), strict=True)
    model.eval().requires_grad_(False)
    initial = adapter.state_digest(model)
    guard_name = release["gpu_guard_source"]
    require(guard_name == "windows_gpu_guard_v5.py" and guard_name in release["bundle_files"],
            "Unexpected GPU guard source")
    guard = load("sealed_gpu_guard", bundle / guard_name)
    guard.inspect(reference.smi, out, write)
    require(torch.version.cuda.startswith("13.0") and torch.cuda.is_available(), "Accepted CUDA runtime unavailable")
    torch.cuda.set_device(0)
    model.cuda()
    with (out / "cases.partial.jsonl").open("x", encoding="utf-8") as output:
        for start in range(0, len(rows), 8):
            require(not (out / "STOP").exists(), "Stop requested")
            group = rows[start:start + 8]
            inputs, magnetic, tensors = [], [], []
            for row in group:
                aia = torch.stack([image(images[row[slot]]) for slot in slots])
                index = int(row["sharp16_row"])
                mag = (np.asarray(sharp[index], dtype=np.float32).copy() - kernel.sharp_mean.reshape(1, 16)) / kernel.sharp_std.reshape(1, 16)
                inputs.append(aia)
                magnetic.append(torch.from_numpy(mag))
                hashes = {"aia_sha256": adapter.tensor_digest(aia.numpy()), "sharp_sha256": adapter.tensor_digest(mag)}
                if row["target_sample_id"] in canaries:
                    expected = canaries[row["target_sample_id"]]["tensor_reference"]
                    require(all(hashes[k] == expected[k] for k in hashes), "Original endpoint tensor mismatch")
                tensors.append(hashes)
            scoring_started = time.perf_counter()
            with torch.inference_mode():
                scores = model(torch.stack(inputs).cuda(), torch.stack(magnetic).cuda()).cpu().numpy().astype(np.float64)
            timings["cuda_forward_seconds"] += time.perf_counter() - scoring_started
            calibrated = expit(frozen["coefficient"] * scores + frozen["intercept"])
            require(np.isfinite(scores).all() and np.isfinite(calibrated).all(), "Nonfinite model output")
            for row, logit, probability, hashes in zip(group, scores, calibrated, tensors, strict=True):
                ident = row["target_sample_id"]
                decision = int(probability >= frozen["threshold"])
                if ident in canaries:
                    expected = canaries[ident]["reference"]
                    require(np.isclose(logit, expected["raw_logit"], rtol=1e-5, atol=1e-5)
                            and np.isclose(probability, expected["calibrated_probability"], rtol=1e-5, atol=1e-5)
                            and decision == expected["prediction"], "Original endpoint prediction mismatch")
                record = dict(id=ident, stored_year=2024, HARPNUM=int(row["HARPNUM"]),
                              NOAA_AR_clean=int(row["NOAA_AR_clean"]), region_component_id=row["region_component_id"],
                              sharp16_row=int(row["sharp16_row"]), y_true=int(row["label_48h_final"]),
                              raw_logit=float(logit), raw_probability=float(expit(logit)),
                              calibrated_probability=float(probability), frozen_threshold=frozen["threshold"],
                              frozen_prediction=decision, batch=start // 8, **hashes)
                record["images"] = [images[row[slot]] for slot in slots]
                output.write(json.dumps(record, allow_nan=False) + "\n")
            require(adapter.state_digest(model) == initial, "Model parameters or buffers changed")
            output.flush()
            os.fsync(output.fileno())
    write(out / "worker_complete.json", {"cases": len(rows), "batches": len(plan["batches"]),
                                         "model_state_before": initial, "model_state_after": adapter.state_digest(model),
                                         "input_timings": timings})


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), sys.argv[3])
