import csv
import hashlib
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path, PurePosixPath


root, manifest, output = map(Path, sys.argv[1:])
manifest_hash = hashlib.sha256(manifest.read_bytes()).hexdigest()
if manifest_hash != "84a18c03587210214f9c76a1df198218654d3d2d3447a2496128b3a044e7e1f3":
    raise ValueError("Manifest hash differs from the handover")
with manifest.open(encoding="utf-8-sig", newline="") as source:
    expected = {}
    for row in csv.DictReader(source):
        name = row["RelativePath"]
        path = PurePosixPath(name)
        digest = row["SHA256"].lower()
        if (path.is_absolute() or ".." in path.parts or path.as_posix() != name
                or name in expected or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError(f"Invalid or duplicate manifest path: {name}")
        expected[name] = int(row["Bytes"]), digest
if (len(expected), sum(size for size, _ in expected.values())) != (50096, 275282510740):
    raise ValueError("Unexpected manifest totals")


def raise_walk_error(error):
    raise error


actual = {}
for directory, dirs, files in os.walk(root, onerror=raise_walk_error):
    for basename in files:
        path = Path(directory, basename)
        actual[path.relative_to(root).as_posix()] = path

output.mkdir()
counts = Counter()
passed_bytes = 0
with (output / "extras.csv").open("w", encoding="utf-8", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(["relative_path", "bytes", "category"])
    for name in sorted(actual.keys() - expected.keys()):
        category = "macos_sidecar" if actual[name].name.startswith("._") else "other"
        writer.writerow([name, actual[name].stat().st_size, category])
        counts[f"extra_{category}"] += 1

with (output / "per_file.csv").open("w", encoding="utf-8", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(["relative_path", "status", "expected_bytes", "actual_bytes",
                     "expected_sha256", "actual_sha256", "detail"])
    for index, (name, (size, digest)) in enumerate(expected.items(), 1):
        path = actual.get(name)
        observed_size, observed_hash, detail = "", "", ""
        status = "missing"
        if path is not None:
            try:
                before = path.stat()
                observed_size = before.st_size
                if before.st_size != size:
                    status = "size_mismatch"
                elif before.st_file_attributes & (0x1000 | 0x40000 | 0x400000):
                    status = "cloud_recall_required"
                else:
                    checksum = hashlib.sha256()
                    with path.open("rb") as source:
                        for chunk in iter(lambda: source.read(2**20), b""):
                            checksum.update(chunk)
                    observed_hash = checksum.hexdigest()
                    after = path.stat()
                    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                        status = "changed_during_read"
                    else:
                        status = "pass" if observed_hash == digest else "checksum_mismatch"
            except OSError as error:
                status, detail = "read_error", str(error)
        counts[status] += 1
        if status == "pass":
            passed_bytes += size
        writer.writerow([name, status, size, observed_size, digest, observed_hash, detail])
        stream.flush()
        if index % 1000 == 0:
            print(f"{index}/{len(expected)} checked, {passed_bytes:,} bytes passed, {dict(counts)}",
                  flush=True)

status_names = ["pass", "missing", "size_mismatch", "checksum_mismatch", "read_error",
                "cloud_recall_required", "changed_during_read", "extra_macos_sidecar", "extra_other"]
summary = {
    "root": str(root),
    "manifest_sha256": manifest_hash,
    "expected_count": len(expected),
    "passed_bytes": passed_bytes,
    "counts": {status: counts[status] for status in status_names},
    "passed": counts["pass"] == len(expected),
}
with (output / "summary.json").open("w", encoding="utf-8") as stream:
    json.dump(summary, stream, indent=2)
print(json.dumps(summary), flush=True)
sys.exit(0 if summary["passed"] else 1)
