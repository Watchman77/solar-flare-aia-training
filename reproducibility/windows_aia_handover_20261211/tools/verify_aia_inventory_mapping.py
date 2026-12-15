"""Review the pinned historical inventory against the school manifest."""

import argparse
import base64
import csv
import gzip
import hashlib
import json
import re
from pathlib import Path, PurePosixPath


parser = argparse.ArgumentParser(description=__doc__)
for argument in ("inventory", "blocks", "manifest", "output"):
    parser.add_argument(argument, type=Path)
args = parser.parse_args()

pins = {
    "inventory": (2642245, "dec0f2266bbb0e87c6164e29cae8de52d882946ad9fe65ae848c83772a8783b9"),
    "blocks": (8100110, "ffc0ec484f660cc7073ed1ffbdf15e423ce86e081d2e5bba451ad368e4e01023"),
    "manifest": (7435525, "84a18c03587210214f9c76a1df198218654d3d2d3447a2496128b3a044e7e1f3"),
}
for name, expected in pins.items():
    data = getattr(args, name).read_bytes()
    if (len(data), hashlib.sha256(data).hexdigest()) != expected:
        raise ValueError(f"The {name} file does not match the original pin")

blocks = json.loads(args.blocks.read_bytes())
uris = {uri for block in blocks for uri in block["image_uris"]}
if len(blocks) != 87 or len(uris) != 50083:
    raise ValueError("Unexpected missing-year support")

with gzip.open(args.inventory, "rt", encoding="utf-8-sig", newline="") as source:
    inventory = {}
    for row in csv.DictReader(source):
        uri = row["uri"]
        if uri in inventory:
            raise ValueError(f"Ambiguous inventory URI: {uri}")
        inventory[uri] = row
with args.manifest.open(encoding="utf-8-sig", newline="") as source:
    school = {row["RelativePath"]: row for row in csv.DictReader(source)}

prefix = "gs://research-bucket.example.invalid/"
failures = []
matched = 0
args.output.mkdir()
with (args.output / "mapping.csv").open("w", encoding="utf-8", newline="") as stream:
    writer = csv.writer(stream)
    writer.writerow(["uri", "generation", "original_linux_candidate_path",
                     "school_relative_path", "historical_bytes", "historical_md5_base64",
                     "school_manifest_sha256"])
    for uri in sorted(uris):
        try:
            if not uri.startswith(prefix) or "#" in uri or "\\" in uri:
                raise ValueError("Invalid original URI")
            name = uri.removeprefix(prefix)
            path = PurePosixPath(name)
            if path.is_absolute() or ".." in path.parts or path.as_posix() != name or path.suffix != ".npz":
                raise ValueError("Invalid original object path")
            item = inventory[uri]
            size = int(item["size"])
            if not re.fullmatch(r"[0-9]+", item["generation"]) or not 0 < size < 32 * 1024**2:
                raise ValueError("Invalid object generation or size")
            if len(base64.b64decode(item["md5"], validate=True)) != 16:
                raise ValueError("Invalid historical MD5")
            local_name = "data/bucket/" + name
            entry = school[local_name]
            if int(entry["Bytes"]) != size:
                raise ValueError("Historical size differs from the verified school manifest")
        except (KeyError, ValueError) as error:
            failures.append({"uri": uri, "detail": str(error)})
            continue
        writer.writerow([uri, item["generation"], item.get("candidate_path", ""), local_name,
                         size, item["md5"], entry["SHA256"]])
        matched += 1

summary = {
    "input_pins": pins,
    "mapped": matched,
    "expected": len(uris),
    "failures": failures,
    "scope": "Metadata join only. The original MD5 must be checked against opened school image bytes.",
}
(args.output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
print(f"{matched}/{len(uris)} mapped with {len(failures)} failures")
raise SystemExit(bool(failures))
