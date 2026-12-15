"""Read-only acceptance checks followed by an exclusive output seal."""
import collections
import sys
from pathlib import Path

from production_controls_v1 import digest, need, read, review_outputs, write


release_path, root = map(Path, sys.argv[1:])
release = read(release_path)
supervisor_path = root.with_suffix(".supervisor_exit.json")
supervisor = read(supervisor_path)
need(supervisor["actual_exit"] == 0 and supervisor["release_sha256"] == digest(release_path), "unsealed run")
targets = read(release["paths"]["register"])["selected"]
counts = {}
flags = []
exits = {}
for phase, expected in (("zero", 7), ("controls", 77)):
    roles = [root / f"{phase}_{role}" for role in ("worker", "reviewer")]
    receipts = [read(role / "complete.json") for role in roles]
    need(read(root / f"{phase}_review.json") == dict(independently_replayed=True, support=7), "review absent")
    review_outputs(*receipts, targets, phase)
    counts[phase] = sum(len(row["conditions"]) for row in receipts[0]["rows"])
    need(counts[phase] == expected, "incorrect map count")
    for index, role in enumerate(roles):
        exit_record = read(role / "actual_exit.json")
        limit = release["phase_seconds"][phase][role.name.removeprefix(phase + "_")]
        need(exit_record["actual_exit"] == 0 and exit_record["seconds"] <= limit, "invalid actual exit")
        exits[role.name] = exit_record
        need(read(role / "gpu_guard_v5.json")["accepted"] is True, "admission missing")
        need(read(role / "effective_backend.json") == release["expected_backend"], "backend mismatch")
        for row in receipts[index]["rows"]:
            for condition in row["conditions"]:
                path = role / condition["file"]
                need(path.resolve().parent == role.resolve() and digest(path) == condition["sha256"], "map hash mismatch")
                if index == 0:
                    for steps, diagnostic in condition["diagnostics"].items():
                        failed = [key for key in ("completeness_pass", "stability_pass") if not diagnostic[key]]
                        if failed:
                            flags.append(dict(phase=phase, case=row["id"], reference=condition["reference"],
                                              reset=condition["reset"], steps=steps, failed=failed,
                                              diagnostic=diagnostic))
files = sorted(path for path in root.rglob("*") if path.is_file())
total = sum(path.stat().st_size for path in files)
need(total <= release["output_limit_bytes"], "output cap exceeded")
summary = collections.Counter((f["phase"], f["steps"], check) for f in flags for check in f["failed"])
seal = dict(release_sha256=digest(release_path), supervisor_exit_sha256=digest(supervisor_path), counts=counts,
            actual_exits=exits, output_bytes=total, flags=flags,
            flag_counts={"/".join(key): n for key, n in sorted(summary.items())},
            manifest={path.relative_to(root).as_posix(): digest(path) for path in files})
write(root.with_suffix(".acceptance_seal.json"), seal)
print({key: seal[key] for key in ("counts", "actual_exits", "output_bytes", "flag_counts")})
