import ctypes
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import torch


diagnostic, out = map(Path, sys.argv[1:])


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def emit(name, value):
    (out / name).write_text(json.dumps(value, indent=2) + "\n")


library = ctypes.CDLL(str(out / "candidate.dll"))
native = library.candidate_asinh
float_pointer = ctypes.POINTER(ctypes.c_float)
native.argtypes = (float_pointer, float_pointer, ctypes.c_uint64)
native.restype = ctypes.c_int


def candidate_asinh(array):
    if array.dtype != np.float32 or not array.flags.c_contiguous:
        raise RuntimeError("The canary requires contiguous float32 inputs")
    result = np.empty_like(array)
    status = native(array.ctypes.data_as(float_pointer),
                    result.ctypes.data_as(float_pointer), array.size)
    if status:
        raise RuntimeError(f"Candidate guard refused execution, status {status}")
    return result


def tensor_digest(array):
    array = np.ascontiguousarray(array)
    content = str(array.dtype).encode() + str(array.shape).encode() + array.tobytes()
    return hashlib.sha256(content).hexdigest()


def record_case(index, record, reference, stages):
    matched = record["aia_matches_frozen"] and record["sharp_matches_frozen"]
    data = {"case_index": index, "observed": record, "original": reference,
            "stage_digests": {name: tensor_digest(array) for name, array in stages.items()},
            "passed": matched}
    emit(f"case_{index + 1:02d}.json", data)
    print(f'{record["id"]}: {"PASS" if matched else "MISMATCH"}', flush=True)
    if not matched:
        np.savez(out / "first_mismatching_case_stages.npz", **stages)
        raise SystemExit(2)


paths = {
    "python": Path(sys.executable),
    "numpy_extension": Path(np._core._multiarray_umath.__file__),
    "torch_extension": Path(torch._C.__file__),
    "torch_cpu": Path(torch.__file__).parent / "lib" / "torch_cpu.dll",
    "candidate": out / "candidate.dll",
}
emit("runtime.json", {
    "python": sys.version,
    "numpy": np.__version__,
    "torch": torch.__version__,
    "numpy_cpu_features": np._core._multiarray_umath.__cpu_features__,
    "runtime_files": {name: {"path": str(path), "sha256": sha(path)}
                      for name, path in paths.items()},
})

# Reuse the pinned source in memory. Keep the operations verbatim other
# than the candidate arcsinh, stage capture, and fail-fast case boundaries.
runner = (diagnostic / "run_diagnostic.py").read_text()
worker = runner.split("def worker(mode,out):", 1)[1].split(" np.savez(out/", 1)[0]
assert worker.count("transformed=np.arcsinh(scaled)") == 1
assert worker.count("  imgs=[]") == 1 and worker.count("   if i==0:") == 1
worker = worker.replace("transformed=np.arcsinh(scaled)", "transformed=candidate_asinh(scaled)")
worker = worker.replace("  imgs=[]", "  imgs=[];stages.clear()").replace("   if i==0:", "   if True:")
worker += "  record_case(i,digests[-1],ref,stages)\n"
base = {"ROOT": diagnostic, "EXPECTED": {"torch": "2.14.0", "numpy": "2.2.6",
        "pandas": "2.3.3", "scikit-learn": "1.7.2", "scipy": "1.15.3"},
        "json": json, "sys": sys, "hashlib": hashlib,
        "candidate_asinh": candidate_asinh, "record_case": record_case}
exec(compile("def worker(mode,out):" + worker, str(diagnostic / "run_diagnostic.py"),
             "exec"), base)
base["worker"]("preprocess", out)
emit("canary_pass.json", {"all_eight_exact": True})
