"""Prepare and verify the first pending block without preprocessing or inference."""

import csv
import gzip
import hashlib
import json
import sys
import time
from pathlib import Path

from aia_windows_controller_inputs import verified_image


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


start = time.monotonic()
root, mapping, manifest, out = (Path(arg).resolve() for arg in sys.argv[1:])
require(sha(manifest) == "84a18c03587210214f9c76a1df198218654d3d2d3447a2496128b3a044e7e1f3",
        "School transfer manifest changed")
with manifest.open(encoding="utf-8-sig", newline="") as stream:
    school = {row["RelativePath"]: row for row in csv.DictReader(stream)}
blocks_path = "metadata/pending_blocks.json"
require(sha(root / blocks_path) == school[blocks_path]["SHA256"], "Pending blocks changed")
blocks = json.loads((root / blocks_path).read_bytes())
require(len(blocks) == 87 and not any(b["stored_year"] in (2021, 2025) for b in blocks),
        "Unexpected evaluation scope")
block = blocks[0]
require((block["block"], block["cohort"], block["stored_year"], block["n"]) ==
        ("2022_00000_00512", "primary_cycle25", 2022, 512), "Unexpected first block")
prepared = "frozen/aia_sharp16_refit9_evaluation_preparation_20261002/inputs/sharp16_matched_v1_20261001/primary_cycle25"
index = f"{prepared}/index.csv.gz"
require(sha(root / index) == school[index]["SHA256"], "Primary index changed")
with gzip.open(root / index, "rt", newline="") as stream:
    rows = [row for row in csv.DictReader(stream) if row["stored_year"] == "2022"]
rows = rows[block["start"]:block["stop"]]
require([row["target_sample_id"] for row in rows] == block["ids"], "Case order mismatch")
require([int(row["sharp16_row"]) for row in rows] == block["sharp16_rows"], "SHARP row mismatch")
require(sum(int(row["label_48h_final"]) for row in rows) == block["positives"], "Label count mismatch")
slots = [f"history_uri_tminus{lag}" for lag in (288, 192, 96)]
uris = {row[slot] for row in rows for slot in slots}
require(uris == set(block["image_uris"]), "Image support mismatch")
with mapping.open(encoding="utf-8", newline="") as stream:
    entries = {row["uri"]: row for row in csv.DictReader(stream) if row["uri"] in uris}
require(entries.keys() == uris, "Missing first-block mapped object")
require(all(entries[uri]["school_manifest_sha256"] == school[entries[uri]["school_relative_path"]]["SHA256"]
            for uri in uris), "Mapped school SHA-256 mismatch")

require(len(rows) % 8 == 0 and block["original_last_batch_size"] == 8, "Batch boundary mismatch")
files = [
    index,
    f"{prepared}/sharp16_raw_three_slot.npy",
    "frozen/aia_sharp16_refit9_20261002/official/fusion_sharp16_cycle24_final_refit.pt",
    "frozen/aia_sharp16_training_20261001/sharp16_fusion_kernel_20261001.py",
    "frozen/aia_sharp16_training_20261001/input/normalisation.json",
    "frozen/aia_sharp16_refit9_evaluation_canary_20261002/sharp16_evaluation_inputs_20261002.py",
    "frozen/aia_sharp16_refit9_calibration_20261002/frozen_pipeline.json",
    "frozen/aia_sharp16_refit9_calibration_20261002/platt_calibrator.json",
    "frozen/aia_sharp16_refit9_calibration_20261002/operating_threshold.json",
]
for name in files:
    require(sha(root / name) == school[name]["SHA256"], f"Frozen artifact changed: {name}")
out.mkdir()
(out / "run_plan.json").write_text(json.dumps({
    "block": block["block"], "cohort": block["cohort"], "cases": len(rows), "image_count": len(uris),
    "positives": block["positives"], "batches": [block["ids"][i:i + 8] for i in range(0, len(rows), 8)],
    "ordered_case_inputs": [{key: row[key] for key in ["target_sample_id", "sharp16_row", "label_48h_final", *slots]}
                            for row in rows],
    "block_manifest_sha256": school[blocks_path]["SHA256"], "transfer_manifest_sha256": sha(manifest),
    "mapping_sha256": sha(mapping), "frozen_artifacts": {name: school[name]["SHA256"] for name in files},
    "candidate_sha256": "94a382d10794a3e86a53300a0b20d50b133194f3386771b646d536940102a730",
    "preflight_code_sha256": sha(Path(__file__)),
    "verified_opener_sha256": sha(Path(__file__).with_name("aia_windows_controller_inputs.py")),
    "proposed_runtime_limit_seconds": 1800, "proposed_output_limit_bytes": 200 * 1024**2,
    "disk_reserve_bytes": 20 * 1024**3, "prediction_execution_authorized": False,
}, indent=2) + "\n", encoding="utf-8")

with (out / "image_checks.jsonl").open("w", encoding="utf-8") as log:
    for uri in sorted(uris):
        require(time.monotonic() - start < 600, "Read-only preflight reached its 600-second limit")
        record = entries[uri]
        try:
            with verified_image(root, record):
                pass
        except (OSError, ValueError) as error:
            log.write(json.dumps({"uri": uri, "status": "failed", "detail": str(error)}) + "\n")
            raise
        log.write(json.dumps({"uri": uri, "generation": record["generation"],
                              "school_sha256": record["school_manifest_sha256"], "status": "pass"}) + "\n")
        log.flush()
print(f"{len(rows)} cases, {len(rows) // 8} batches, {len(uris)} image objects verified")
