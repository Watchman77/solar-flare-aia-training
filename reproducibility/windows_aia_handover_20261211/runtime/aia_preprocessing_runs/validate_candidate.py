import ctypes
import hashlib
import importlib.util
import json
import pathlib
import sys
import time

import numpy as np
import torch
from scipy.special import expit


diagnostic, canary, out = map(pathlib.Path, sys.argv[1:4])
count = int(sys.argv[4])
assert count in (8, 66)
guard_version = sys.argv[5] if len(sys.argv) > 5 else "v3"
assert guard_version in ("v3", "v4")
start = time.monotonic()


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def save(name, data):
    (out / name).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def load(name):
    return json.loads(name.read_text())


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


plan = load(canary / "remaining66_preflight.json")
preflight = load(canary / "preflight.json")
previous_runtime = load(canary / "runtime.json")
dll = canary / "candidate.dll"
assert digest(dll).lower() == plan["candidate_dll_sha256"].lower()
for name, sha in preflight["candidate_sources"].items():
    assert digest(canary / name) == sha, name
for name, pin in plan["files"].items():
    path = diagnostic / name
    assert (path.stat().st_size, digest(path)) == (pin["bytes"], pin["sha256"]), name
for name, pin in previous_runtime["runtime_files"].items():
    assert digest(pathlib.Path(pin["path"])) == pin["sha256"], name
assert pathlib.Path(sys.executable) == pathlib.Path(previous_runtime["runtime_files"]["python"]["path"])
assert torch.__version__ == previous_runtime["torch"] and np.__version__ == previous_runtime["numpy"]

suffix = "_remaining66" if count == 66 else ""
cases = load(diagnostic / f"cases{suffix}.json")
assert len(cases["cases"]) == count
assert (cases["rtol"], cases["atol"]) == (1e-5, 1e-5)
groups = plan["groups"] if count == 66 else [{"start": 0, "stop": 8, "key": ["primary_cycle25", 2021, "first"]}]
assert [i for g in groups for i in range(g["start"], g["stop"])] == list(range(count))
if count == 66:
    assert all(cases["cases"][i]["group"] == g["key"] for g in groups for i in range(g["start"], g["stop"]))
    assert plan["groups_match_accepted_receipt"]
else:
    assert cases["original_batch_size"] == 8
kernel = module("frozen_kernel", diagnostic / "frozen_kernel.py")
guard_path = (diagnostic / "windows_gpu_guard_v3.py" if guard_version == "v3"
              else pathlib.Path(__file__).with_name("windows_gpu_guard_v4.py"))
guard = module("runtime_guard", guard_path)
reference = module("original_runner", diagnostic / "run_diagnostic.py")
extra_runtime = {}
for name in ("torch_cuda.dll", "c10_cuda.dll"):
    path = pathlib.Path(torch.__file__).parent / "lib" / name
    extra_runtime[name] = {"path": str(path), "sha256": digest(path)}
save("run_manifest.json", {
    "candidate_sha256": digest(dll), "validation_driver_sha256": digest(pathlib.Path(__file__)),
    "candidate_source_hashes": preflight["candidate_sources"], "source_bundle": preflight["source_manifest_sha256"],
    "runtime": previous_runtime["runtime_files"] | extra_runtime, "torch": torch.__version__,
    "numpy": np.__version__, "diagnostic_inputs": plan["files"], "case_count": count, "groups": groups,
    "rtol": 1e-5, "atol": 1e-5, "runtime_limit_seconds": 600, "output_limit_bytes": 200 * 1024**2,
    "gpu_guard_version": guard_version, "gpu_guard_sha256": digest(guard_path),
    "wddm_evidence_script_sha256": (
        digest(guard_path.with_name("wddm_evidence_v4.ps1")) if guard_version == "v4" else None
    ),
})

native = ctypes.CDLL(str(dll)).candidate_asinh
pointer = ctypes.POINTER(ctypes.c_float)
native.argtypes = (pointer, pointer, ctypes.c_uint64)
native.restype = ctypes.c_int


def candidate_asinh(array):
    assert array.dtype == np.float32 and array.flags.c_contiguous
    result = np.empty_like(array)
    status = native(array.ctypes.data_as(pointer), result.ctypes.data_as(pointer), array.size)
    assert status == 0, ("candidate guard", status)
    return result


def hash_tensor(array):
    array = np.ascontiguousarray(array)
    return hashlib.sha256(str(array.dtype).encode() + str(array.shape).encode() + array.tobytes()).hexdigest()


def record(index, row, expected, stages):
    ok = row["aia_matches_frozen"] and row["sharp_matches_frozen"]
    save(f"input_{index + 1:02}.json", {"observed": row, "expected": expected, "pass": ok,
                                      "elapsed_seconds": time.monotonic() - start})
    if not ok:
        np.savez(out / "first_mismatch_stages.npz", **stages)
        raise SystemExit(2)


# Execute the pinned preprocessing body with just the candidate arithmetic
# inserted, stage capture enabled per case, and a fail-fast digest callback.
runner_path = diagnostic / f"run_diagnostic{suffix}.py"
runner = runner_path.read_text()
worker = runner.split("def worker(mode,out):", 1)[1].split(" np.savez(out/", 1)[0]
assert worker.count("transformed=np.arcsinh(scaled)") == 1
assert worker.count("  imgs=[]") == 1 and worker.count("   if i==0:") == 1
worker = worker.replace("transformed=np.arcsinh(scaled)", "transformed=candidate_asinh(scaled)")
worker = worker.replace("  imgs=[]", "  imgs=[];stages.clear()").replace("   if i==0:", "   if True:")
worker += "  record(i,digests[-1],ref,stages)\n return inputs,magnetic\n"
namespace = vars(reference).copy() | {"candidate_asinh": candidate_asinh, "record": record}
exec(compile("def worker(mode,out):" + worker, str(runner_path), "exec"), namespace)
images, sharp = namespace["worker"]("preprocess", out)
assert len(images) == len(sharp) == count
save("input_gate.json", {"exact_aia": count, "exact_sharp": count, "elapsed_seconds": time.monotonic() - start})
print(f"{count}/{count} exact AIA and SHARP tensors", flush=True)

guard.inspect(reference.smi, out, reference.dump)
assert torch.version.cuda.startswith("13.0") and torch.cuda.is_available()
torch.cuda.set_device(0)
torch.backends.cudnn.benchmark = False
torch.backends.cudnn.allow_tf32 = True
torch.backends.cuda.matmul.allow_tf32 = False
model = kernel.TemporalAIASHARPFusion()
model.load_state_dict(torch.load(diagnostic / "data/model.pt", map_location="cpu", weights_only=True), strict=True)
model.eval().requires_grad_(False)


def state_hashes():
    return {name: hash_tensor(tensor.detach().cpu().numpy()) for name, tensor in model.state_dict().items()}


before = state_hashes()
model.cuda()
with torch.inference_mode():
    for group in groups:
        lo, hi = group["start"], group["stop"]
        tick = time.monotonic()
        logits = model(torch.stack(images[lo:hi]).cuda(), torch.stack(sharp[lo:hi]).cuda()).cpu().numpy().astype(np.float64)
        probabilities = expit(cases["coefficient"] * logits + cases["intercept"])
        for i, (logit, probability) in enumerate(zip(logits, probabilities), lo):
            row = cases["cases"][i]
            expected = row["reference"]
            decision = int(probability >= cases["threshold"])
            checks = {"logit": bool(np.isclose(logit, expected["raw_logit"], rtol=1e-5, atol=1e-5)),
                      "probability": bool(np.isclose(probability, expected["calibrated_probability"], rtol=1e-5, atol=1e-5)),
                      "decision": decision == expected["prediction"]}
            save(f"prediction_{i + 1:02}.json", {"id": row["id"], "expected": expected, "group": group,
                 "logit": float(logit), "probability": float(probability), "decision": decision, "checks": checks})
            if not all(checks.values()):
                raise SystemExit(3)
        save(f"batch_{lo:02}_{hi:02}.json", {"group": group, "elapsed_seconds": time.monotonic() - tick})
assert state_hashes() == before
save("passed.json", {"count": count, "batches": len(groups), "model_state_unchanged": True,
                     "elapsed_seconds": time.monotonic() - start})
