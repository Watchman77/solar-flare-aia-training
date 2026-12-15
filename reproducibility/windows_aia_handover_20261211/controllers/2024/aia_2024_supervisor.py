"""Run the sealed 2024 continuation once, with block-by-block review."""

import ctypes
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from aia_score_2024_block import block_plan, check_pin, read, require, sha, write


def bytes_used(folder):
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())


def run_bounded(command, out, seconds, output_limit, reserve, prefix="", cumulative=None):
    start = time.monotonic()
    reason = None
    child = None
    with (out / (prefix + "console.txt")).open("x", encoding="utf-8") as log:
        try:
            child = subprocess.Popen(command, cwd=out, stdout=log, stderr=subprocess.STDOUT)
            while child.poll() is None:
                if (out / "STOP").exists():
                    reason = "stop_requested"
                elif time.monotonic() - start >= seconds:
                    reason = "timeout"
                elif bytes_used(out) > output_limit:
                    reason = "output_limit"
                elif shutil.disk_usage(out).free < reserve:
                    reason = "disk_reserve"
                elif cumulative and bytes_used(cumulative[0]) > cumulative[1]:
                    reason = "cumulative_output_limit"
                if reason:
                    break
                time.sleep(0.2)
        except KeyboardInterrupt:
            reason = "interrupted"
        except OSError as error:
            reason = f"launch_or_monitor_error: {error}"
        finally:
            if child is not None and child.poll() is None:
                child.kill()
            code = child.wait() if child else None
    if reason is None and bytes_used(out) > output_limit:
        reason = "output_limit"
    if reason is None and cumulative and bytes_used(cumulative[0]) > cumulative[1]:
        reason = "cumulative_output_limit"
    receipt = {"actual_process_exit": code, "termination": reason, "elapsed_seconds": time.monotonic() - start,
               "limits": {"seconds": seconds, "output_bytes": output_limit, "disk_reserve_bytes": reserve},
               "command": command}
    write(out / (prefix + "actual_exit.json"), receipt)
    return code == 0 and reason is None


def supervise(command, out, seconds, output_limit, reserve, expected, cumulative=None):
    passed = run_bounded(command, out, seconds, output_limit, reserve, cumulative=cumulative)
    if not passed:
        return False
    try:
        completion = read(out / "worker_complete.json")
        partial = out / "cases.partial.jsonl"
        with partial.open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        require([row["id"] for row in rows] == expected and len(expected) == len(set(expected)),
                "Incomplete, duplicate, or out-of-order output")
        require(completion["cases"] == len(expected) and completion["batches"] == (len(expected) + 7) // 8
                and re.fullmatch("[0-9a-f]{64}", completion["model_state_before"])
                and completion["model_state_before"] == completion["model_state_after"],
                "Incomplete worker receipt or modified model state")
    except (OSError, ValueError, KeyError) as error:
        write(out / "output_rejection.json", {"reason": str(error)})
        return False
    write(out / "ready_for_independent_review.json", {"rows": len(rows), "rows_sha256": sha(partial),
                                                     "actual_exit_sha256": sha(out / "actual_exit.json")})
    return True


def verify_volume(dataset, release):
    serial = ctypes.c_ulong()
    filesystem = ctypes.create_unicode_buffer(32)
    label = ctypes.create_unicode_buffer(261)
    flags = ctypes.c_ulong()
    require(ctypes.windll.kernel32.GetVolumeInformationW(
        ctypes.c_wchar_p(dataset.anchor), label, len(label), ctypes.byref(serial), None,
        ctypes.byref(flags), filesystem, len(filesystem)), "Unable to verify Seagate volume identity")
    require(f"{serial.value:08X}" == release["dataset_volume_serial"] and label.value == "AIA_DATA"
            and filesystem.value == "exFAT" and flags.value & 0x80000, "Dataset volume identity or read-only status changed")


def reconcile(bundle, release, output_root, pending):
    prior = {entry["block"]: entry for entry in release["accepted_prior"]}
    ids, evidence = [], []
    for block in pending:
        original = prior.get(block["block"])
        folder = Path(original["scored_path"]) if original else output_root / block["block"]
        review_folder = Path(original["review_path"]) if original else folder
        review_path = review_folder / "independent_review.json"
        exit_path = review_folder / (original["exit_name"] if original else "review_actual_exit.json")
        if original:
            check_pin(review_path, original["review_sha256"])
            check_pin(exit_path, original["review_exit_sha256"])
        review = read(review_path)
        exit_receipt = read(exit_path)
        require(exit_receipt["actual_process_exit"] == 0 and review["block"] == block["block"]
                and review["cases"] == block["n"], f"Unreviewed block: {block['block']}")
        payload = folder / "cases.partial.jsonl"
        check_pin(payload, review["prediction_payload_sha256"])
        if original:
            check_pin(payload, original["predictions_sha256"])
        with payload.open(encoding="utf-8") as stream:
            found = [json.loads(line)["id"] for line in stream]
        require(found == block["ids"], f"Block order changed: {block['block']}")
        ids.extend(found)
        evidence.append({"block": block["block"], "cases": len(found), "path": str(folder),
                         "predictions_sha256": sha(payload),
                         "review_path": str(review_path), "review_sha256": sha(review_path)})
    expected = [case for block in pending for case in block["ids"]]
    require(ids == expected and len(ids) == len(set(ids)) == 11373, "2024 year reconciliation failed")
    write(output_root / "2024_reconciliation.json", {"year": 2024, "cohort": "primary_cycle25",
          "cases": len(ids), "blocks": evidence, "ordered_ids": ids, "duplicates": 0, "omissions": 0,
          "scope": "2024 only. No full-primary performance computed."})


def main(bundle, output_root):
    release = read(bundle / "release.json")
    one_drive = Path(release["onedrive_root"]).resolve()
    dataset = Path(release["dataset_root"]).resolve(strict=True)
    for path in (bundle, output_root, dataset):
        require(not path.is_relative_to(one_drive), f"OneDrive path is ineligible: {path}")
    for name, digest in release["bundle_files"].items():
        check_pin(bundle / name, digest)
    verify_volume(dataset, release)
    block_manifest = dataset / "metadata/pending_blocks.json"
    check_pin(block_manifest, release["block_manifest_sha256"])
    all_blocks = read(block_manifest)
    pending = [row for row in all_blocks if row["stored_year"] == 2024 and row["cohort"] == "primary_cycle25"]
    accepted_ids = []
    offset = len(accepted_ids)
    require(len(all_blocks) == 87 and len(pending) == 23
            and [row["block"] for row in pending[:offset]] == accepted_ids
            and [entry["block"] for entry in release["accepted_prior"]] == accepted_ids
            and sum(row["n"] for row in pending[offset:]) == 11373
            and [row["block"] for row in pending[offset:]] == [entry["block"] for entry in release["blocks"]],
            "2024 continuation scope differs from the sealed release")
    for prior in release["accepted_prior"]:
        check_pin(Path(prior["scored_path"]) / "cases.partial.jsonl", prior["predictions_sha256"])
        review_dir = Path(prior["review_path"])
        check_pin(review_dir / "independent_review.json", prior["review_sha256"])
        check_pin(review_dir / prior["exit_name"], prior["review_exit_sha256"])
        require(read(review_dir / prior["exit_name"])["actual_process_exit"] == 0, "Prior review failed")
    for name, count in (("cuda8", 8), ("cuda66", 66)):
        require(read(bundle / f"{name}_exit.json")["actual_process_exit"] == 0
                and read(bundle / f"{name}_passed.json")["count"] == count
                and read(bundle / f"{name}_passed.json")["model_state_unchanged"], f"{name} not accepted")
    limits = release["limits"]
    reserve = limits["disk_reserve_bytes"]
    require(shutil.disk_usage(output_root).free >= reserve + limits["cumulative_output_bytes"]
            and shutil.disk_usage(dataset).free >= reserve, "Insufficient free space")
    require(not any(output_root.iterdir()), "Continuation output root must be fresh")
    write(output_root / "continuation_provenance.json", {"release_sha256": sha(bundle / "release.json"), **release,
          "dataset_free_bytes": shutil.disk_usage(dataset).free, "output_free_bytes": shutil.disk_usage(output_root).free})
    deadline = time.monotonic() + limits["cumulative_seconds"]
    budget = (output_root, limits["cumulative_output_bytes"])
    for block in pending[offset:]:
        ident = block["block"]
        verify_volume(dataset, release)
        plan = block_plan(bundle, release, ident)
        expected = [case for batch in plan["batches"] for case in batch]
        require(expected == block["ids"], f"Plan differs from original order: {ident}")
        require(deadline - time.monotonic() >= limits["score_seconds_per_block"] + limits["review_seconds_per_block"]
                and bytes_used(output_root) < budget[1], "Cumulative bound reached before next complete block")
        out = output_root / ident
        out.mkdir()
        write(out / "run_provenance.json", {"release_sha256": sha(bundle / "release.json"),
              "plan_sha256": sha(bundle / "plans" / (ident + ".json")), "block": ident})
        command = [sys.executable, "-B", str(bundle / "aia_score_2024_block.py"), str(bundle), str(out), ident]
        if not supervise(command, out, limits["score_seconds_per_block"],
                         limits["output_bytes_per_block"], reserve, expected, budget):
            print(f"Scoring stopped at {ident}. No automatic retry.", flush=True)
            return 1
        require(time.monotonic() < deadline, "Cumulative time reached before independent review")
        review = [sys.executable, "-B", str(bundle / "review_aia_2024_block.py"), str(bundle), str(out), ident]
        if not run_bounded(review, out, min(limits["review_seconds_per_block"], deadline - time.monotonic()),
                           limits["output_bytes_per_block"], reserve, "review_", budget):
            print(f"Independent review stopped at {ident}. No automatic retry.", flush=True)
            return 1
        acceptance = read(out / "independent_review.json")
        require(acceptance["status"] == "accepted_block_only" and acceptance["cases"] == len(expected),
                f"Independent acceptance missing: {ident}")
        print(f"Independently accepted {ident}: {len(expected)} cases", flush=True)
    require(time.monotonic() < deadline and bytes_used(output_root) < budget[1], "Cumulative bound reached")
    reconcile(bundle, release, output_root, pending)
    return 0


if __name__ == "__main__":
    sys.exit(main(*(Path(value).resolve(strict=True) for value in sys.argv[1:])))
