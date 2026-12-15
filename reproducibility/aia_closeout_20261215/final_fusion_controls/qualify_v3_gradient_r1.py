"""Bounded endpoint and gradient qualification. Requires a reviewed release pin."""
import argparse
import ctypes
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def need(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes())


def write(path, value):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    item = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(item)
    return item


def stop_check(root):
    need(not (root / "STOP").exists(), "STOP requested")


def load_release(path, pin):
    need(digest(path) == pin, "release digest mismatch")
    release = read(path)
    for name, expected in release["pins"].items():
        need(digest(name) == expected, f"changed input: {name}")
    need(Path(sys.executable).resolve() == Path(release["python"]).resolve(), "wrong Python")
    return release


def gradient_metrics(diagonal, summed, largest_cross):
    import torch

    need(bool(torch.isfinite(diagonal).all() and torch.isfinite(summed).all()), "nonfinite diagonal")
    error = (diagonal - summed).abs()
    need(bool((error <= 1e-7 + 1e-5 * diagonal.abs()).all()), "scalar/summed mismatch")
    need(0 <= largest_cross <= 1e-8, "cross-slot gradient mismatch")
    return {"max_scalar_summed_error": float(error.max()), "max_cross_slot": largest_cross}


def mode_snapshot(model):
    return tuple((m.training, "forward" in vars(m), vars(m).get("forward")) for m in model.modules())


def review_grus(model):
    import torch

    grus = {name: item for name, item in model.named_modules() if isinstance(item, torch.nn.GRU)}
    need(set(grus) == {"aia.gru", "sharp.gru"}, "unexpected GRU inventory")
    need(all(type(g) is torch.nn.GRU and g.num_layers == 1 and g.dropout == 0 and
             not g.bidirectional and g.batch_first and not g.training for g in grus.values()),
         "GRU wrapper prerequisites")
    need(all(not m.training for m in model.modules()), "non-eval module")
    need(all(not p.requires_grad for p in model.parameters()), "unfrozen parameter")


def derivatives(model, inputs, zeros, slot, alpha, check_stop, wrapper):
    import torch

    path = []
    for source, zero in zip(inputs, zeros, strict=True):
        value = source.clone()
        value[slot] = zero + alpha * (source[slot] - zero)
        path.append(value.requires_grad_(True))
    before = mode_snapshot(model)
    with torch.no_grad():
        ordinary = model(*path)
    try:
        with wrapper(model) as count:
            need(count == 2, "unexpected GRU wrapper count")
            logits = model(*path)
    finally:
        need(mode_snapshot(model) == before, "wrapper failed to restore module modes or forward bindings")
    slots = path[0].shape[0]
    need(logits.shape == (slots,) and bool(torch.isfinite(logits).all()), "invalid gradient endpoints")
    need(bool(torch.isfinite(ordinary).all() and torch.isclose(logits, ordinary, rtol=1e-5, atol=1e-5).all()),
         "wrapped and ordinary path logits differ")
    summed = torch.autograd.grad(logits.sum(), path, retain_graph=True)
    diagonal = torch.autograd.grad(logits[slot], path, retain_graph=slots > 1)
    peaks = [0.0, 0.0]
    others = [i for i in range(slots) if i != slot]
    for branch, grad in enumerate(diagonal):
        need(bool(torch.isfinite(grad).all()), "nonfinite outgoing derivative")
        if others:
            peaks[branch] = float(grad[others].abs().max())
    for ordinal, other in enumerate(others):
        check_stop()
        incoming = torch.autograd.grad(logits[other], path, retain_graph=ordinal + 1 < len(others))
        for branch, grad in enumerate(incoming):
            need(bool(torch.isfinite(grad[slot]).all()), "nonfinite incoming derivative")
            peaks[branch] = max(peaks[branch], float(grad[slot].abs().max()))
    result = {name: gradient_metrics(d[slot], s[slot], peak)
              for name, d, s, peak in zip(("aia", "sharp"), diagonal, summed, peaks, strict=True)}
    return result, float((logits.detach() - ordinary).abs().max()), float(logits[slot].detach())


def child(release, root, out, phase, role):
    import numpy as np
    import torch
    from scipy.special import expit
    from qualification_checks import check_endpoint

    paths = {name: Path(value) for name, value in release["paths"].items()}
    targets = read(paths["register"])["selected"]
    norm = read(paths["norm"])
    kernel = module("v3_frozen_kernel", paths["kernel"])
    guard = module("v3_guard", paths["guard"])
    runner = module("v3_accepted_runner", paths["runner"])
    wrapper = module("v3_reviewed_gru_wrapper", paths["wrapper"]).backward_gru_backend
    library = ctypes.CDLL(str(paths["dll"]))
    native = library.candidate_asinh
    pointer = ctypes.POINTER(ctypes.c_float)
    native.argtypes = (pointer, pointer, ctypes.c_uint64)
    native.restype = ctypes.c_int
    torch.set_num_threads(2)
    torch.set_float32_matmul_precision("highest")
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.allow_tf32 = True
    torch.backends.cuda.matmul.allow_tf32 = False
    need(torch.__version__ == release["torch"] and np.__version__ == release["numpy"], "runtime version")

    def tensor_sha(value):
        value = np.ascontiguousarray(value)
        return hashlib.sha256(str(value.dtype).encode() + str(value.shape).encode() + value.tobytes()).hexdigest()

    def image(name):
        path = paths["diagnostic"] / name
        data = path.read_bytes()
        need(hashlib.sha256(data).hexdigest() == release["pins"][str(path)], "image bytes changed")
        with np.load(io.BytesIO(data), allow_pickle=False) as archive:
            need("channels" in archive.files or "wavelengths" in archive.files, "missing channels")
            if "channels" in archive.files:
                need(archive["channels"].tolist() == kernel.EXPECTED_CHANNELS, "channel order")
            if "wavelengths" in archive.files:
                need(archive["wavelengths"].tolist() == [94, 131, 171, 193, 211, 335], "wavelength order")
            value = archive["x"].astype(np.float32, copy=False)
        need(value.shape == (512, 512, 6) and np.isfinite(value).all(), "invalid image")
        scale, mean, std = [np.asarray(norm["aia"]["channel_" + key], np.float32)
                            for key in ("scale", "mean", "std")]
        scaled = np.ascontiguousarray(value / scale)
        transformed = np.empty_like(scaled)
        need(native(scaled.ctypes.data_as(pointer), transformed.ctypes.data_as(pointer), scaled.size) == 0,
             "candidate CPU guard")
        normalized = torch.from_numpy((transformed - mean) / std).permute(2, 0, 1).contiguous()
        return torch.nn.functional.interpolate(normalized[None], (256, 256), mode="bilinear",
                                               align_corners=False)[0]

    configs = {key: read(paths[key]) for key in ("cases8", "cases66")}
    raw = {key: np.load(paths["raw" + key[5:]], allow_pickle=False) for key in configs}
    refs = {paths[key].name: key for key in configs}
    zeros = [torch.from_numpy(np.load(paths[key], allow_pickle=False)) for key in ("aia_zero", "sharp_zero")]
    model = kernel.TemporalAIASHARPFusion()
    model.load_state_dict(torch.load(paths["checkpoint"], map_location="cpu", weights_only=True), strict=True)
    model.eval().requires_grad_(False)
    review_grus(model)
    modes = mode_snapshot(model)

    def state():
        return {key: tensor_sha(value.detach().cpu().numpy()) for key, value in model.state_dict().items()}

    initial = state()
    stop_check(root)
    guard.inspect(runner.smi, out, write)
    need(torch.version.cuda.startswith("13.0") and torch.cuda.is_available(), "CUDA unavailable")
    torch.cuda.set_device(0)
    need(torch.backends.cudnn.version() == release["cudnn"], "cuDNN runtime version")
    model.cuda()
    zeros = [value.cuda() for value in zeros]
    accepted = {row["id"]: row for row in read(paths["accepted_endpoints"])["rows"]}
    need(state() == read(paths["accepted_endpoints"])["model_state"], "accepted endpoint state changed")
    need(phase == "gradient", "recovery permits gradients only")
    result = []
    for target in targets:
        stop_check(root)
        key = refs[target["source"]]
        config = configs[key]
        lo, hi = target["batch"]["start"], target["batch"]["stop"]
        cases = config["cases"][lo:hi]
        slot = target["slot_zero_based"]
        need([c["id"] for c in cases] == target["batch_members_in_order"]
             and cases[slot]["id"] == target["id"], "batch or slot mismatch")
        aia, sharp = [], []
        for index, case in enumerate(cases, lo):
            a = torch.stack([image(name) for name in case["images"]])
            s = (raw[key][index].astype(np.float32) - np.array(norm["sharp"]["feature_mean"], np.float32))
            s /= np.array(norm["sharp"]["feature_std"], np.float32)
            expected = case["tensor_reference"]
            need(tensor_sha(a.numpy()) == expected["aia_sha256"] and
                 tensor_sha(s) == expected["sharp_sha256"], "frozen tensor digest mismatch")
            aia.append(a)
            sharp.append(torch.from_numpy(s))
        inputs = torch.stack(aia).cuda(), torch.stack(sharp).cuda()
        row = dict(accepted[target["id"]], path={}, wrapper_logit_max_difference={})
        need(row["slot"] == slot, "accepted selected slot changed")
        for alpha in (0.0, 0.5, 1.0):
            stop_check(root)
            try:
                metrics, difference, logit = derivatives(
                    model, inputs, zeros, slot, alpha, lambda: stop_check(root), wrapper)
            finally:
                need(mode_snapshot(model) == modes and state() == initial, "model state or modes changed")
            row["path"][str(alpha)] = metrics
            row["wrapper_logit_max_difference"][str(alpha)] = difference
            if alpha == 1:
                probability = float(expit(config["coefficient"] * logit + config["intercept"]))
                check_endpoint(logit, probability, int(probability >= config["threshold"]), target["reference"])
        row["wrapper_restoration_verified"] = True
        need(state() == initial, "model state changed")
        write(out / f"case_{len(result):02}.json", row)
        result.append(row)
    write(out / "complete.json", {"phase": phase, "role": role, "rows": result, "model_state": initial})


def review_outputs(worker, reviewer, targets, phase):
    expected = [case["id"] for case in targets]
    need(len(expected) == 7 and len(set(expected)) == 7, "invalid target set")
    for record, role in ((worker, "worker"), (reviewer, "reviewer")):
        need(record["phase"] == phase and record["role"] == role, "phase or role mismatch")
        need([row["id"] for row in record["rows"]] == expected, "incomplete or reordered output")
        if phase == "gradient":
            for row in record["rows"]:
                need(row["wrapper_restoration_verified"] is True and
                     set(row["path"]) == {"0.0", "0.5", "1.0"} and
                     all(set(branches) == {"aia", "sharp"} for branches in row["path"].values()),
                     "incomplete gradient output")
    need(worker["model_state"] == reviewer["model_state"], "review model state mismatch")
    need(all((a["slot"], a["decision"]) == (b["slot"], b["decision"])
             for a, b in zip(worker["rows"], reviewer["rows"], strict=True)), "review slot or decision mismatch")


def supervise(args, release):
    root = args.output.resolve()
    need(root.parent == Path(release["output_parent"]).resolve(), "output outside approved local directory")
    root.mkdir()
    need(shutil.disk_usage(root).free >= release["minimum_free_bytes"], "initial disk reserve")
    began = time.monotonic()
    targets = read(release["paths"]["register"])["selected"]
    for phase, limits in release["phase_seconds"].items():
        outputs = {}
        for role in ("worker", "reviewer"):
            limit = limits[role]
            stop_check(root)
            out = root / f"{phase}_{role}"
            out.mkdir()
            start = time.monotonic()
            reason = "child_exit"
            with (out / "console.txt").open("x") as log:
                proc = subprocess.Popen([sys.executable, "-B", __file__, str(args.release), args.pin, str(root),
                                         "--child", phase, role], stdout=log, stderr=subprocess.STDOUT)
                try:
                    while proc.poll() is None:
                        if ((root / "STOP").exists() or time.monotonic() - start >= limit
                                or time.monotonic() - began >= release["cumulative_seconds"]
                                or sum(x.stat().st_size for x in root.rglob("*") if x.is_file()) >
                                release["output_limit_bytes"]
                                or shutil.disk_usage(root).free < release["remaining_free_bytes"]):
                            reason = "supervisor_stop_or_limit"
                            proc.kill()
                            break
                        time.sleep(0.2)
                finally:
                    if proc.poll() is None:
                        reason = "supervisor_interrupted"
                        proc.kill()
                    exit_code = proc.wait()
                    write(out / "actual_exit.json", {"actual_exit": exit_code, "reason": reason,
                                                     "seconds": time.monotonic() - start})
            need(exit_code == 0 and reason == "child_exit", f"{phase} {role} failed")
            need(time.monotonic() - start <= limit and time.monotonic() - began <= release["cumulative_seconds"],
                 "wall limit exceeded")
            need(sum(x.stat().st_size for x in root.rglob("*") if x.is_file()) <= release["output_limit_bytes"],
                 "output limit exceeded")
            need(shutil.disk_usage(root).free >= release["remaining_free_bytes"], "remaining disk reserve")
            outputs[role] = read(out / "complete.json")
        review_outputs(outputs["worker"], outputs["reviewer"], targets, phase)
        write(root / f"{phase}_review.json", {"independently_replayed": True, "support": len(targets)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("release", type=Path)
    parser.add_argument("pin")
    parser.add_argument("output", type=Path)
    parser.add_argument("--child", nargs=2)
    args = parser.parse_args()
    release = load_release(args.release, args.pin)
    if args.child:
        phase, role = args.child
        child(release, args.output, args.output / f"{phase}_{role}", phase, role)
    else:
        supervise(args, release)
