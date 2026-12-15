"""Compare saved diagnostic digests without loading the model."""
import hashlib
import json
import sys
from pathlib import Path


def compare(left, right, key, differences):
    if isinstance(left, dict) and isinstance(right, dict):
        for name in sorted(left.keys() | right.keys()):
            compare(left.get(name), right.get(name), f"{key}.{name}", differences)
    elif isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        for index, (a, b) in enumerate(zip(left, right)):
            compare(a, b, f"{key}[{index}]", differences)
    elif left != right:
        differences.append(dict(field=key, process_a=left, process_b=right))


root = Path(sys.argv[1])
roles = [root / role for role in ("process_a", "process_b")]
receipts = [json.loads((role / "actual_exit.json").read_bytes()) for role in roles]
if any(row["actual_exit"] != 0 or row["seconds"] > 120 for row in receipts):
    raise ValueError("incomplete bounded diagnostic")
results = {}
for name in ("runtime", "point_0", "point_1", "point_2"):
    sources = [(role / f"{name}.json").read_bytes() for role in roles]
    left, right = map(json.loads, sources)
    differences = []
    for field in left:
        if field != "backward":
            compare(left[field], right[field], field, differences)
    if name.startswith("point"):
        for kind in ("scalar", "summed"):
            a, b = [row["backward"][kind] for row in (left, right)]
            compare([event["key"] for event in a], [event["key"] for event in b],
                    f"backward.{kind}.order", differences)
            a, b = [{str(event["key"]): event["digest"] for event in events} for events in (a, b)]
            compare(a, b, f"backward.{kind}.digest", differences)
    results[name] = dict(hashes=[hashlib.sha256(raw).hexdigest() for raw in sources],
                         differences=differences)
with root.with_suffix(".comparison.json").open("x", encoding="utf-8") as stream:
    json.dump(dict(receipts=receipts, comparison=results), stream, indent=2)
for name, result in results.items():
    print(name, len(result["differences"]), result["differences"][:3])
