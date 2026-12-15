"""CPU-only construction and separate reconstruction of v3 references."""
import base64
import ctypes
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import torch


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pinned(path, expected):
    data = path.read_bytes()
    need(sha(data) == expected, f"digest mismatch: {path.name}")
    return data


def build(root, desktop, training, canary, out, role):
    torch.set_num_threads(2)
    torch.set_float32_matmul_precision("highest")
    prep = json.loads((root / "QUALIFICATION_PREPARATION_SEAL.json").read_bytes())
    register = json.loads(pinned(root / "reference_register.json", prep["file_sha256"]["reference_register.json"]))
    receipt = json.loads((root / "REFERENCE21_DESKTOP_VERIFICATION.json").read_bytes())
    archive = desktop / receipt["archive"]
    need(file_sha(archive) == receipt["archive_sha256"], "reference archive changed")
    norm = json.loads(pinned(training / "normalisation.json",
                             "e125bd43123e081f822a5ee29f20fa275b0fa0f18382d2b4844854bb62fabdb0"))
    dll = canary / "candidate.dll"
    need(file_sha(dll) == "94a382d10794a3e86a53300a0b20d50b133194f3386771b646d536940102a730",
         "candidate DLL changed")
    runtime = json.loads((canary / "runtime.json").read_bytes())
    need(torch.__version__ == runtime["torch"] and np.__version__ == runtime["numpy"], "version mismatch")
    for r in runtime["runtime_files"].values():
        need(file_sha(Path(r["path"])) == r["sha256"], "runtime bytes changed")
    native = ctypes.CDLL(str(dll)).candidate_asinh
    pointer = ctypes.POINTER(ctypes.c_float)
    native.argtypes = (pointer, pointer, ctypes.c_uint64)
    native.restype = ctypes.c_int
    scale, mean, std = (np.array(norm["aia"][f"channel_{k}"], dtype=np.float32)
                        for k in ("scale", "mean", "std"))
    sm, ss = (np.array(norm["sharp"][f"feature_{k}"], dtype=np.float32) for k in ("mean", "std"))
    bindings = {(r["reference_case"], r["lag"]): r for r in receipt["image_bindings"]}
    raw_zip = desktop / "AIA_SHARP16_Five_Pinned_Inputs_20261212.zip"
    raw_member = raw_zip.stem + "/cycle24/sharp16_raw_three_slot.npy"
    with zipfile.ZipFile(raw_zip) as bundle:
        raw = bundle.read(raw_member)
    need(sha(raw) == "569daffd16b2e033dd91cfd4ae2876ddf0951c57f135164ef063c589abf40d01", "SHARP rows changed")
    raw = np.load(io.BytesIO(raw), allow_pickle=False)
    aia, sharp = [], []
    with zipfile.ZipFile(archive) as bundle:
        for case in register["selected"]:
            images = []
            for image in case["images"]:
                pin = bindings[case["id"], image["lag"]]
                need(pin["uri"] == image["uri"], "image URI changed")
                data = bundle.read(archive.stem + "/" + pin["package_path"])
                md5 = base64.b64encode(hashlib.md5(data).digest()).decode()
                need((len(data), sha(data), md5) == (pin["bytes"], pin["sha256"], pin["md5_base64"]),
                     "image bytes changed")
                with np.load(io.BytesIO(data), allow_pickle=False) as npz:
                    need(npz["channels"].tolist() == norm["aia"]["channel_order"], "channel order")
                    x = npz["x"].astype(np.float32, copy=False)
                need(x.shape == (512, 512, 6) and np.isfinite(x).all(), "invalid image")
                x = np.ascontiguousarray(x / scale)
                transformed = np.empty_like(x)
                need(native(x.ctypes.data_as(pointer), transformed.ctypes.data_as(pointer), x.size) == 0,
                     "candidate CPU guard rejected")
                x = (transformed - mean) / std
                image_chw = torch.from_numpy(x).permute(2, 0, 1).contiguous()
                images.append(torch.nn.functional.interpolate(image_chw[None], (256, 256),
                                                              mode="bilinear", align_corners=False)[0].numpy())
            aia.append(np.stack(images))
            sharp.append((raw[case["sharp16_row"]].astype(np.float32) - sm) / ss)
    outputs = {}
    for name, rows in (("aia", aia), ("sharp", sharp)):
        stack = np.stack(rows)
        need(stack.shape[0] == 7 and np.isfinite(stack).all(), "reference support or finite check")
        outputs[name + "_zero"] = np.zeros_like(stack[0])
        if role == "worker":
            outputs[name + "_mean"] = stack.mean(axis=0, dtype=np.float64).astype(np.float32)
            outputs[name + "_median"] = np.median(stack, axis=0).astype(np.float32)
        else:
            accumulator = np.zeros_like(stack[0], dtype=np.float64)
            for row in stack:
                accumulator += row
            outputs[name + "_mean"] = (accumulator / 7).astype(np.float32)
            outputs[name + "_median"] = np.sort(stack, axis=0)[3]
    records = {}
    for key, value in outputs.items():
        path = out / f"{key}.npy"
        if role == "worker":
            with path.open("xb") as handle:
                np.save(handle, value, allow_pickle=False)
        else:
            original = np.load(path, allow_pickle=False)
            need((original.shape, original.dtype, original.tobytes()) ==
                 (value.shape, value.dtype, value.tobytes()), f"reference replay mismatch: {key}")
        records[key] = {"sha256": file_sha(path), "shape": value.shape, "dtype": str(value.dtype)}
    (out / f"reference_{role}.json").write_text(json.dumps(records, indent=2), encoding="utf-8")


if __name__ == "__main__":
    build(*(Path(arg).resolve() for arg in sys.argv[1:6]), sys.argv[6])
