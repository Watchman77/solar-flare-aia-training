"""Prepare reference identities from pinned Cycle24 metadata without loading a model."""
import csv
import gzip
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path


PINS = {
    "development_split_membership.csv.gz": "97d9332ba1320a9d3202353bbd09132de37e695d5df28020acc299c585416f7a",
    "holdout_membership.csv.gz": "ca7ead7ddccd69a2271438e007408b8e97b48c25e2b2aa007491067dc80391ec",
    "index.csv.gz": "3037e96158bae46528f2ebd508b4e49a15a814d31b33c13cef726dbb84eb055e",
    "cycle24_temporal_targets_local_paths.csv.gz": "8089534872ea158357d552bf58fa1742b37d16122e7d775ae088b04b28affbd2",
}
LAGS = ("tminus288", "tminus192", "tminus96")


def indexed(rows):
    result = {}
    for row in rows:
        key = row["target_sample_id"]
        if not key or key in result:
            raise ValueError("empty or duplicate identity")
        result[key] = row
    return result


def select(development, holdout, index, paths, excluded_components):
    indexed(development)
    holdout_index = indexed(holdout)
    index = indexed(index)
    paths = indexed(paths)
    excluded = excluded_components | {r["region_component_id"] for r in holdout}
    excluded |= {r["region_component_id"] for r in development if r["split"] != "internal_train"}
    used = set(excluded)
    result = []
    for ordinal, row in enumerate(development):
        identity, component = row["target_sample_id"], row["region_component_id"]
        if row["split"] != "internal_train" or component in used or identity in holdout_index:
            continue
        joined, path = index[identity], paths[identity]
        if not component or component != joined["region_component_id"] or component != path["region_component_id"]:
            raise ValueError("component binding mismatch")
        if joined["sharp16_row"] != row["sharp16_row"] or joined["source_index_row"] != row["source_index_row"]:
            raise ValueError("SHARP row mismatch")
        if joined["role"] != "cycle24_final_refit_pool" or path["role"] != joined["role"]:
            raise ValueError(f"archived role mismatch: {joined['role']}")
        images = []
        for lag in LAGS:
            uri = joined[f"history_uri_{lag}"]
            if not uri or uri != path[f"history_uri_{lag}"] or not path[f"local_{lag}"]:
                raise ValueError("image path binding mismatch")
            images.append({"lag": lag, "uri": uri, "historical_local_path": path[f"local_{lag}"]})
        result.append({"id": identity, "component": component, "development_ordinal": ordinal,
                       "sharp16_row": int(row["sharp16_row"]), "images": images})
        used.add(component)
        if len(result) == 7:
            return result
    raise ValueError("fewer than seven eligible training reference rows")


def load(archive, name):
    suffix = "/recovered/sharp16/contract_inputs/" + name
    matches = [member for member in archive.namelist() if member.endswith(suffix)]
    if len(matches) != 1:
        raise ValueError(f"missing or duplicate member: {name}")
    data = archive.read(matches[0])
    if hashlib.sha256(data).hexdigest() != PINS[name]:
        raise ValueError(f"member digest mismatch: {name}")
    with io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(data)), encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


if __name__ == "__main__":
    targets = json.loads(Path(sys.argv[2]).read_bytes())
    with zipfile.ZipFile(sys.argv[1]) as archive:
        selected = select(*(load(archive, name) for name in PINS), set(targets["components"]))
    with Path(sys.argv[3]).open("x", encoding="utf-8") as output:
        json.dump({"status": "metadata only; image bytes must be bound", "pins": PINS, "selected": selected},
                  output, indent=2)
