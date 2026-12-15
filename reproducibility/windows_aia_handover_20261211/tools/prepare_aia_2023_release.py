"""Prepare a 2023-only release from exact accepted sources and frozen manifests."""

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


PARENT_SHA = "a9dd356490961c37364620ea13be7f4b6c32f1811eba88104c9ef01ce7155992"
BLOCKS_SHA = "b5ff462cdf9c2ec802489f0ad72472a38a916f436e3e948dbebd19d93dc3e4e1"
TRANSFER_SHA = "84a18c03587210214f9c76a1df198218654d3d2d3447a2496128b3a044e7e1f3"
PROPOSED_LIMITS = {"score_seconds_per_block": 1800, "review_seconds_per_block": 120,
                   "cumulative_seconds": 42360, "output_bytes_per_block": 200 * 1024**2,
                   "cumulative_output_bytes": 4416 * 1024**2, "disk_reserve_bytes": 20 * 1024**3}


def verified_2022_closeout(base, root, index_sha):
    result = base / "aia_2022_v5_continuation_results_20261211"
    verification = result / "2022_completion_verification.json"
    reconciliation = result / "2022_reconciliation.json"
    final_exit = base / "aia_2022_v5_continuation_actual_exit.json"
    v = read(verification)
    check_pin(reconciliation, v["reconciliation_sha256"])
    check_pin(final_exit, v["continuation_exit_sha256"])
    require(v["status"] == "accepted_2022_only" and v["accepted_blocks"] == 18 and v["total_cases"] == 9009
            and v["order_matches_frozen_index"] and v["duplicates"] == v["omissions"] == 0
            and read(final_exit)["actual_process_exit"] == 0, "2022 final receipts are inconsistent")
    report = read(reconciliation)
    rows_seen = []
    for index, (block, audit) in enumerate(zip(report["blocks"], v["blocks"], strict=True)):
        require(block["block"] == audit["block"], "2022 block evidence order changed")
        folder = Path(block["path"])
        reviewer = Path(block["review_path"])
        check_pin(reviewer, block["review_sha256"])
        process = folder / "actual_exit.json"
        review_exit = reviewer.parent / ("independent_review_actual_exit.json" if index == 0 else "review_actual_exit.json")
        check_pin(process, audit["scoring_exit_sha256"])
        check_pin(review_exit, audit["review_exit_sha256"])
        require(read(process)["actual_process_exit"] == read(review_exit)["actual_process_exit"] == 0,
                "2022 acceptance includes a failed exit")
        payload = folder / "cases.partial.jsonl"
        check_pin(payload, audit["predictions_sha256"])
        require(block["predictions_sha256"] == audit["predictions_sha256"], "2022 predictions disagree")
        with payload.open(encoding="utf-8") as stream:
            rows_seen.extend(json.loads(line)["id"] for line in stream)
    require(rows_seen == report["ordered_ids"] and len(rows_seen) == len(set(rows_seen)) == 9009,
            "2022 ordered support changed")
    require(index_sha == v["original_2022_index_sha256"], "2022 index pin changed")
    return {"status": "sealed_2022_only", "dataset_root": str(root), "cases": 9009, "blocks": 18,
            "duplicates": 0, "omissions": 0, "source_release_sha256": PARENT_SHA,
            "independent_verification_sha256": sha(verification), "reconciliation_sha256": sha(reconciliation),
            "actual_continuation_exit_sha256": sha(final_exit), "blocks_evidence": v["blocks"]}


def scoped_sources(parent, bundle):
    substitutions = {
        "aia_score_2022_block.py": ("aia_score_2023_block.py", [
            ("remaining 2022 block", "2023 block"),
            (' and block_id != "2022_00000_00512"', ""),
            ('plan["year"] == 2022', 'plan["year"] == 2023'),
            ('block["stored_year"] == 2022', 'block["stored_year"] == 2023'),
            ('row["stored_year"] == "2022"', 'row["stored_year"] == "2023"'),
            ("stored_year=2022", "stored_year=2023"),
        ]),
        "review_aia_2022_block.py": ("review_aia_2023_block.py", [
            ("released 2022 block", "released 2023 block"),
            ("aia_score_2022_block", "aia_score_2023_block"),
            ('block["stored_year"] == 2022', 'block["stored_year"] == 2023'),
            ('row["stored_year"] == "2022"', 'row["stored_year"] == "2023"'),
            ('row["stored_year"] == 2022', 'row["stored_year"] == 2023'),
        ]),
        "aia_2022_supervisor.py": ("aia_2023_supervisor.py", [
            ("sealed 2022 continuation", "sealed 2023 continuation"),
            ("from aia_score_2022_block import", "from aia_score_2023_block import"),
            ('"aia_score_2022_block.py"', '"aia_score_2023_block.py"'),
            ('== 9009, "2022 year reconciliation', '== 11188, "2023 year reconciliation'),
            ('"2022_reconciliation.json", {"year": 2022', '"2023_reconciliation.json", {"year": 2023'),
            ("2022 only. No full-primary", "2023 only. No full-primary"),
            ('row["stored_year"] == 2022', 'row["stored_year"] == 2023'),
            ('accepted_ids = ["2022_00000_00512", "2022_00512_01024", "2022_01024_01536"]',
             "accepted_ids = []"),
            ("len(pending) == 18", "len(pending) == 22"),
            ("== 7473", "== 11188"),
            ("2022 continuation scope differs", "2023 continuation scope differs"),
            ("review_aia_2022_block", "review_aia_2023_block"),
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
    (bundle / "2023_scope_changes.diff").write_text("".join(differences), encoding="utf-8")
    return set(substitutions)


def main(base, onedrive):
    parent = base / "aia_2022_v5_continuation_controller_20261211"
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
    index_sha = scientific["frozen_artifacts"][frozen["index.csv.gz"]]
    seal = verified_2022_closeout(base, root, index_sha)
    write(base / "aia_2022_completion_seal.json", seal)

    archive = onedrive / "AIA_Accepted_Evaluation_Sources_20261211.zip"
    check_pin(archive, "a15bcc31758434389f60623c55f6c78925a2af84733b2be147121067870f5a2e")
    with zipfile.ZipFile(archive) as recovered:
        full = [recovered.read(n) for n in recovered.namelist() if n.endswith("/preparation/blocks.json")]
    require(len(full) == 2 and full[0] == full[1] and hashlib.sha256(full[0]).hexdigest() == BLOCKS_SHA,
            "Historical block archive changed")
    historical = [b for b in json.loads(full[0]) if b["stored_year"] == 2023 and b["cohort"] == "primary_cycle25"]
    blocks = [b for b in read(root / "metadata/pending_blocks.json")
              if b["stored_year"] == 2023 and b["cohort"] == "primary_cycle25"]
    require(blocks == historical and len(blocks) == 22 and sum(b["n"] for b in blocks) == 11188,
            "2023 differs from the historical block records")
    with gzip.open(root / frozen["index.csv.gz"], "rt", newline="") as stream:
        index = [r for r in csv.DictReader(stream) if r["stored_year"] == "2023"]
    ids = [case for b in blocks for case in b["ids"]]
    require(len(ids) == len(set(ids)) == 11188 and ids == [r["target_sample_id"] for r in index],
            "2023 case support differs from the frozen index")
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

    bundle = base / "aia_2023_v5_controller_20261211"
    out = base / "aia_2023_v5_results_20261211"
    bundle.mkdir()
    (bundle / "plans").mkdir()
    out.mkdir()
    scoped_parent_names = scoped_sources(parent, bundle)
    for name in release["bundle_files"]:
        if name not in scoped_parent_names:
            shutil.copyfile(parent / name, bundle / name)
    shutil.copyfile(base / "aia_2022_completion_seal.json", bundle / "2022_completion_seal.json")
    probe = base / "aia_2023_v5_resource_precheck"
    for name in ("gpu_guard_v5.json", "actual_exit.json"):
        shutil.copyfile(probe / name, bundle / ("resource_precheck_" + name))
    endpoints = [case["id"] for case in read(bundle / "cases_remaining66.json")["cases"]
                 if case["group"][:2] == ["primary_cycle25", 2023]]
    prepared = []
    for block in blocks:
        block_ids = block["ids"]
        rows = index[block["start"]:block["stop"]]
        require([r["target_sample_id"] for r in rows] == block_ids and
                [int(r["sharp16_row"]) for r in rows] == block["sharp16_rows"]
                and sum(int(r["label_48h_final"]) for r in rows) == block["positives"],
                "2023 block input binding changed")
        groups = [block_ids[start:start + batch_size] for start in range(0, len(block_ids), batch_size)]
        require(len(groups[-1]) == block["original_last_batch_size"], "Historical tail batch differs")
        scope = set(block_ids)
        plan = {k: scientific[k] for k in ("block_manifest_sha256", "transfer_manifest_sha256",
                "mapping_sha256", "frozen_artifacts", "candidate_sha256")}
        plan.update(block=block["block"], cohort=block["cohort"], year=2023, start=block["start"],
                    stop=block["stop"], image_count=len(set(block["image_uris"])), batches=groups,
                    original_endpoint_ids=[case for case in endpoints if case in scope])
        plan_path = bundle / "plans" / (block["block"] + ".json")
        write(plan_path, plan)
        prepared.append({"block": block["block"], "cases": len(block_ids), "batches": len(groups),
                         "original_tail": len(groups[-1]), "plan_sha256": sha(plan_path)})
    release.update(blocks=prepared, accepted_prior=[], limits=PROPOSED_LIMITS,
                   scope="2023 primary only: 11188 cases, 22 frozen blocks",
                   parent_continuation_sha256=PARENT_SHA, historical_block_manifest_sha256=BLOCKS_SHA,
                   adopted_runtime_files_unchanged=True,
                   resources_at_preparation={"dataset_free_bytes": shutil.disk_usage(root).free,
                       "output_volume_free_bytes": shutil.disk_usage(base).free,
                       "gpu_snapshot_exit": read(probe / "actual_exit.json")["actual_process_exit"],
                       "unique_mapped_images": len(wanted)},
                   bundle_files={p.name: sha(p) for p in bundle.iterdir() if p.is_file()})
    write(bundle / "release.json", release)
    print(f"2022 closeout seal: {sha(base / 'aia_2022_completion_seal.json')}")
    print(f"2023 release: {sha(bundle / 'release.json')}")
    print(f"Mapped {len(wanted)} images, {len(prepared)} blocks, {len(ids)} cases, {len(endpoints)} original endpoints")
    print(json.dumps(release["resources_at_preparation"], indent=2))
    for item in prepared:
        print(item["block"], item["cases"], item["batches"], item["original_tail"])


if __name__ == "__main__":
    main(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
