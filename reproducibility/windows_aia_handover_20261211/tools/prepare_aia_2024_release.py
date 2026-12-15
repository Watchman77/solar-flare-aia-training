"""Prepare a 2024-only release from exact accepted sources and frozen manifests."""

import csv
import difflib
import gzip
import hashlib
import json
import shutil
import sys
import zipfile
from pathlib import Path

from aia_2022_supervisor import verify_volume
from aia_score_2022_block import check_pin, read, require, sha, write


PARENT_SHA = "9c2c3efcea90b50a71acc5f607729d7ae6c6fb75d917bbac97ea14e17f38ae96"
BLOCKS_SHA = "b5ff462cdf9c2ec802489f0ad72472a38a916f436e3e948dbebd19d93dc3e4e1"
TRANSFER_SHA = "84a18c03587210214f9c76a1df198218654d3d2d3447a2496128b3a044e7e1f3"
PROPOSED_LIMITS = {"score_seconds_per_block": 1800, "review_seconds_per_block": 120,
                   "cumulative_seconds": 44280, "output_bytes_per_block": 200 * 1024**2,
                   "cumulative_output_bytes": 4616 * 1024**2, "disk_reserve_bytes": 20 * 1024**3}


def verified_2023_closeout(base):
    result = base / "aia_2023_v5_results_20261211"
    seal_path = result / "2023_completion_seal.json"
    check_pin(seal_path, "f5f718767ee7f064661380068e31a47a558366ce1f1efafe75635b7679cb4510")
    seal = read(seal_path)
    require(seal["status"] == "sealed_primary_2023_only" and seal["cases"] == 11188
            and seal["blocks"] == 22 and seal["ordered_index_match"]
            and seal["duplicates"] == seal["omissions"] == 0, "2023 is not accepted complete")
    timestamped_exit = base / "aia_2023_v5_continuation_actual_exit.json"
    check_pin(timestamped_exit, seal["actual_continuation_exit_sha256"])
    require(read(timestamped_exit)["actual_process_exit"] == 0, "2023 continuation failed")
    check_pin(result / "2023_reconciliation.json", seal["reconciliation_sha256"])
    return seal_path


def scoped_sources(parent, bundle):
    substitutions = {
        "aia_score_2023_block.py": ("aia_score_2024_block.py", [
            ("Score one released 2023 block", "Score one released 2024 block"),
            ('plan["year"] == 2023', 'plan["year"] == 2024'),
            ('block["stored_year"] == 2023', 'block["stored_year"] == 2024'),
            ('row["stored_year"] == "2023"', 'row["stored_year"] == "2024"'),
            ("stored_year=2023", "stored_year=2024"),
        ]),
        "review_aia_2023_block.py": ("review_aia_2024_block.py", [
            ("released 2023 block", "released 2024 block"),
            ("aia_score_2023_block", "aia_score_2024_block"),
            ('block["stored_year"] == 2023', 'block["stored_year"] == 2024'),
            ('row["stored_year"] == "2023"', 'row["stored_year"] == "2024"'),
            ('row["stored_year"] == 2023', 'row["stored_year"] == 2024'),
        ]),
        "aia_2023_supervisor.py": ("aia_2024_supervisor.py", [
            ("sealed 2023 continuation", "sealed 2024 continuation"),
            ("from aia_score_2023_block import", "from aia_score_2024_block import"),
            ('"aia_score_2023_block.py"', '"aia_score_2024_block.py"'),
            ('== 11188, "2023 year reconciliation', '== 11373, "2024 year reconciliation'),
            ('"2023_reconciliation.json", {"year": 2023', '"2024_reconciliation.json", {"year": 2024'),
            ("2023 only. No full-primary", "2024 only. No full-primary"),
            ('row["stored_year"] == 2023', 'row["stored_year"] == 2024'),
            ("len(pending) == 22", "len(pending) == 23"),
            ("== 11188", "== 11373"),
            ("2023 continuation scope differs", "2024 continuation scope differs"),
            ("review_aia_2023_block", "review_aia_2024_block"),
        ]),
    }
    differences = []
    for parent_name, (new_name, changes) in substitutions.items():
        original = (parent / parent_name).read_text(encoding="utf-8")
        revised = original
        for old, new in changes:
            require(revised.count(old) == 1, f"Unexpected controller source: {parent_name}: {old}")
            revised = revised.replace(old, new)
        compile(revised, new_name, "exec")
        (bundle / new_name).write_text(revised, encoding="utf-8")
        differences.extend(difflib.unified_diff(original.splitlines(True), revised.splitlines(True),
                                                fromfile=parent_name, tofile=new_name))
    (bundle / "2024_scope_changes.diff").write_text("".join(differences), encoding="utf-8")
    return set(substitutions)


def main(base, onedrive):
    parent = base / "aia_2023_v5_controller_20261211"
    check_pin(parent / "release.json", PARENT_SHA)
    release = read(parent / "release.json")
    for name, expected in release["bundle_files"].items():
        check_pin(parent / name, expected)
    for name, expected in release["runtime_files"].items():
        check_pin(Path(name), expected)
    require(Path(sys.executable).resolve() == Path(release["python"]).resolve(), "Wrong Python runtime")
    root = Path(release["dataset_root"]).resolve(strict=True)
    verify_volume(root, release)
    require(not any(path.is_relative_to(onedrive) for path in (root, base)), "OneDrive storage is ineligible")
    old_plan_info = release["blocks"][0]
    old_plan = parent / "plans" / (old_plan_info["block"] + ".json")
    check_pin(old_plan, old_plan_info["plan_sha256"])
    scientific = read(old_plan)
    for name, expected in scientific["frozen_artifacts"].items():
        check_pin(root / name, expected)
    check_pin(root / "metadata/pending_blocks.json", scientific["block_manifest_sha256"])
    check_pin(parent / "mapping.csv", scientific["mapping_sha256"])
    check_pin(parent / "candidate.dll", scientific["candidate_sha256"])
    frozen = {Path(n).name: n for n in scientific["frozen_artifacts"]}
    seal_path = verified_2023_closeout(base)

    archive = onedrive / "AIA_Accepted_Evaluation_Sources_20261211.zip"
    check_pin(archive, "a15bcc31758434389f60623c55f6c78925a2af84733b2be147121067870f5a2e")
    with zipfile.ZipFile(archive) as recovered:
        full = [recovered.read(n) for n in recovered.namelist() if n.endswith("/preparation/blocks.json")]
    require(len(full) == 2 and full[0] == full[1] and hashlib.sha256(full[0]).hexdigest() == BLOCKS_SHA,
            "Historical block archive changed")
    historical = [b for b in json.loads(full[0]) if b["stored_year"] == 2024 and b["cohort"] == "primary_cycle25"]
    blocks = [b for b in read(root / "metadata/pending_blocks.json")
              if b["stored_year"] == 2024 and b["cohort"] == "primary_cycle25"]
    require(blocks == historical and len(blocks) == 23 and sum(b["n"] for b in blocks) == 11373,
            "2024 differs from the historical block records")
    with gzip.open(root / frozen["index.csv.gz"], "rt", newline="") as stream:
        index = [r for r in csv.DictReader(stream) if r["stored_year"] == "2024"]
    ids = [case for b in blocks for case in b["ids"]]
    require(len(ids) == len(set(ids)) == 11373 and ids == [r["target_sample_id"] for r in index],
            "2024 case support differs from the frozen index")
    contract = read(parent / "historical_2021_contract.json")
    batch_size = contract["runtime"]["batch"]
    require(batch_size == read(parent / "historical_2025_contract.json")["runtime"]["batch"] == 8,
            "Historical batch size changed")
    wanted = {uri for block in blocks for uri in block["image_uris"]}
    transfer = onedrive / "AIA_SCHOOL_HANDOVER_20261211/EXPECTED_AIA_FILES.csv"
    check_pin(transfer, TRANSFER_SHA)
    with transfer.open(encoding="utf-8-sig", newline="") as stream:
        file_pins = {r["RelativePath"]: r for r in csv.DictReader(stream)}
    with (parent / "mapping.csv").open(encoding="utf-8", newline="") as stream:
        mapped = {r["uri"]: r for r in csv.DictReader(stream) if r["uri"] in wanted}
    require(mapped.keys() == wanted, "Incomplete accepted URI mapping")
    for uri, record in mapped.items():
        name = record["school_relative_path"]
        require(file_pins[name]["SHA256"] == record["school_manifest_sha256"]
                and (root / name).stat().st_size == int(record["historical_bytes"])
                == int(file_pins[name]["Bytes"]), f"School binding changed: {uri}")
    require(shutil.disk_usage(base).free >= PROPOSED_LIMITS["disk_reserve_bytes"]
            + PROPOSED_LIMITS["cumulative_output_bytes"], "Insufficient output free space")
    require(shutil.disk_usage(root).free >= PROPOSED_LIMITS["disk_reserve_bytes"], "Insufficient dataset free space")

    bundle = base / "aia_2024_v5_controller_20261211"
    out = base / "aia_2024_v5_results_20261211"
    probe = base / "aia_2024_v5_resource_precheck"
    probe_exit = read(probe / "actual_exit.json")
    require(probe_exit["actual_process_exit"] == 0 and read(probe / "gpu_guard_v5.json")["accepted"]
            and probe_exit["guard_sha256"].lower() == release["bundle_files"]["windows_gpu_guard_v5.py"],
            "Fresh pinned V5 precheck failed")
    bundle.mkdir()
    (bundle / "plans").mkdir()
    out.mkdir()
    scoped_parent_names = scoped_sources(parent, bundle)
    for name in release["bundle_files"]:
        if name not in scoped_parent_names:
            shutil.copyfile(parent / name, bundle / name)
    shutil.copyfile(seal_path, bundle / "2023_completion_seal.json")
    for name in ("gpu_guard_v5.json", "actual_exit.json"):
        shutil.copyfile(probe / name, bundle / ("resource_precheck_" + name))
    endpoints = [case["id"] for case in read(bundle / "cases_remaining66.json")["cases"]
                 if case["group"][:2] == ["primary_cycle25", 2024]]
    prepared = []
    for block in blocks:
        block_ids = block["ids"]
        rows = index[block["start"]:block["stop"]]
        require([r["target_sample_id"] for r in rows] == block_ids and
                [int(r["sharp16_row"]) for r in rows] == block["sharp16_rows"]
                and sum(int(r["label_48h_final"]) for r in rows) == block["positives"],
                "2024 block input binding changed")
        groups = [block_ids[start:start + batch_size] for start in range(0, len(block_ids), batch_size)]
        require(len(groups[-1]) == block["original_last_batch_size"], "Historical tail batch differs")
        scope = set(block_ids)
        plan = {k: scientific[k] for k in ("block_manifest_sha256", "transfer_manifest_sha256",
                "mapping_sha256", "frozen_artifacts", "candidate_sha256")}
        plan.update(block=block["block"], cohort=block["cohort"], year=2024, start=block["start"],
                    stop=block["stop"], image_count=len(set(block["image_uris"])), batches=groups,
                    original_endpoint_ids=[case for case in endpoints if case in scope])
        plan_path = bundle / "plans" / (block["block"] + ".json")
        write(plan_path, plan)
        prepared.append({"block": block["block"], "cases": len(block_ids), "batches": len(groups),
                         "original_tail": len(groups[-1]), "plan_sha256": sha(plan_path)})
    release.update(blocks=prepared, accepted_prior=[], limits=PROPOSED_LIMITS,
                   scope="2024 primary only: 11373 cases, 23 frozen blocks",
                   parent_continuation_sha256=PARENT_SHA, historical_block_manifest_sha256=BLOCKS_SHA,
                   adopted_runtime_files_unchanged=True,
                   resources_at_preparation={"dataset_free_bytes": shutil.disk_usage(root).free,
                       "output_volume_free_bytes": shutil.disk_usage(base).free,
                       "gpu_snapshot_exit": read(probe / "actual_exit.json")["actual_process_exit"],
                       "unique_mapped_images": len(wanted)},
                   bundle_files={p.name: sha(p) for p in bundle.iterdir() if p.is_file()})
    write(bundle / "release.json", release)
    print(f"2023 closeout seal: {sha(seal_path)}")
    print(f"2024 release: {sha(bundle / 'release.json')}")
    print(f"Mapped {len(wanted)} images, {len(prepared)} blocks, {len(ids)} cases, {len(endpoints)} original endpoints")
    print(json.dumps(release["resources_at_preparation"], indent=2))
    for item in prepared:
        print(item["block"], item["cases"], item["batches"], item["original_tail"])


if __name__ == "__main__":
    main(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
