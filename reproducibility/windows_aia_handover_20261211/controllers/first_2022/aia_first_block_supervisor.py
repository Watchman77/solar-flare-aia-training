"""Bound the first-block worker and retain partial results on any failure."""

import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from aia_score_first_block import check_pin, read, require, sha, write


def supervise(command, out, seconds, output_limit, reserve, expected):
    start = time.monotonic()
    reason = None
    child = None
    with (out / "console.txt").open("x", encoding="utf-8") as log:
        try:
            child = subprocess.Popen(command, cwd=out, stdout=log, stderr=subprocess.STDOUT)
            while child.poll() is None:
                if (out / "STOP").exists():
                    reason = "stop_requested"
                elif time.monotonic() - start >= seconds:
                    reason = "timeout"
                elif sum(p.stat().st_size for p in out.iterdir() if p.is_file()) > output_limit:
                    reason = "output_limit"
                elif shutil.disk_usage(out).free < reserve:
                    reason = "disk_reserve"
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
    if reason is None and sum(p.stat().st_size for p in out.iterdir() if p.is_file()) > output_limit:
        reason = "output_limit"
    receipt = {"actual_process_exit": code, "termination": reason, "elapsed_seconds": time.monotonic() - start,
               "limits": {"seconds": seconds, "output_bytes": output_limit, "disk_reserve_bytes": reserve},
               "command": command}
    write(out / "actual_exit.json", receipt)
    if code != 0 or reason:
        return False
    try:
        completion = read(out / "worker_complete.json")
        partial = out / "cases.partial.jsonl"
        with partial.open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        require([row["id"] for row in rows] == expected and len(expected) == len(set(expected)),
                "Incomplete, duplicate, or out-of-order output")
        require(completion["cases"] == len(expected) and completion["batches"] * 8 == len(expected)
                and re.fullmatch("[0-9a-f]{64}", completion["model_state_before"])
                and completion["model_state_before"] == completion["model_state_after"],
                "Incomplete worker receipt or modified model state")
    except (OSError, ValueError, KeyError) as error:
        write(out / "output_rejection.json", {"reason": str(error)})
        return False
    write(out / "ready_for_independent_review.json", {"rows": len(rows), "rows_sha256": sha(partial),
                                                     "actual_exit_sha256": sha(out / "actual_exit.json")})
    return True


def main(bundle, output_root):
    release = read(bundle / "release.json")
    one_drive = Path(release["onedrive_root"]).resolve()
    dataset = Path(release["dataset_root"]).resolve(strict=True)
    for path in (bundle, output_root, dataset):
        require(not path.is_relative_to(one_drive), f"OneDrive path is ineligible: {path}")
    for name, digest in release["bundle_files"].items():
        check_pin(bundle / name, digest)
    plan = read(bundle / "run_plan.json")
    require(plan["block"] == release["block"] == "2022_00000_00512", "Unexpected block scope")
    expected = [case for batch in plan["batches"] for case in batch]
    require(len(expected) == 512 and len(plan["batches"]) == 64, "Wrong block shape")
    for name, count in (("cuda8", 8), ("cuda66", 66)):
        require(read(bundle / f"{name}_exit.json")["actual_process_exit"] == 0
                and read(bundle / f"{name}_passed.json")["count"] == count
                and read(bundle / f"{name}_passed.json")["model_state_unchanged"], f"{name} not accepted")
    reserve = plan["disk_reserve_bytes"]
    require(shutil.disk_usage(output_root).free >= reserve + plan["proposed_output_limit_bytes"]
            and shutil.disk_usage(dataset).free >= reserve, "Insufficient free space")
    out = output_root / plan["block"]
    out.mkdir()
    write(out / "run_provenance.json", {"release_sha256": sha(bundle / "release.json"), **release,
                                       "dataset_free_bytes": shutil.disk_usage(dataset).free,
                                       "output_free_bytes": shutil.disk_usage(output_root).free})
    command = [sys.executable, "-B", str(bundle / "aia_score_first_block.py"), str(bundle), str(out)]
    passed = supervise(command, out, plan["proposed_runtime_limit_seconds"],
                       plan["proposed_output_limit_bytes"], reserve, expected)
    print(f"{'Ready for independent review' if passed else 'Run stopped or rejected'}: {out}", flush=True)
    return not passed


if __name__ == "__main__":
    sys.exit(main(*(Path(value).resolve(strict=True) for value in sys.argv[1:])))
