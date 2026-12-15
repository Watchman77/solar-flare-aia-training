"""Read-only v3 metadata selection using the v2 input and receipt checks."""
import hashlib
import json
import sys
from pathlib import Path

v2 = Path(__file__).resolve().parents[1] / "fusion_controls_review_v2" / "select_targets.py"
source = v2.read_bytes()
if hashlib.sha256(source).hexdigest() != sys.argv[5]:
    raise ValueError("v2 selection source changed")
# Reuse the unchanged verified input-loading portion of v2.
marker = b"    eligible_counts = Counter"
prefix, sep, _ = source.partition(marker)
if not sep:
    raise ValueError("v2 input-loading boundary missing")
namespace = {"__name__": "v2_metadata_only"}
exec(compile(prefix + b"    return candidates, pins\n", str(v2), "exec"), namespace)
candidates, pins = namespace["derive"](*(Path(arg) for arg in sys.argv[1:4]))
quotas = namespace["QUOTAS"]
counts = {name: 0 for name in quotas}
selected = []
for case in candidates:
    stratum = case["stratum"]
    if counts[stratum] < quotas[stratum]:
        selected.append(case)
        counts[stratum] += 1
if counts != quotas or len(selected) != 7:
    raise ValueError("v3 case support failed")
components = {}
for case in selected:
    components.setdefault(case["component"], []).append(case["id"])
result = {"status": "case-level metadata selection only", "pool": 74, "quotas": quotas,
          "reference_source_sha256": {name: pin for name, pin, _ in namespace["INPUTS"]},
          "index_sha256": namespace["INDEXES"], "prediction_receipt_sha256": pins,
          "components": components, "selected": selected}
with Path(sys.argv[4]).open("x", encoding="utf-8", newline="\n") as handle:
    json.dump(result, handle, indent=2)
    handle.write("\n")
