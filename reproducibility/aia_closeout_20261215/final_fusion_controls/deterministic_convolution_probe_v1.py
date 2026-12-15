"""Single-case deterministic convolution diagnostic and gated full-grid replay."""
import inspect
import os
import subprocess
import sys
import time
from pathlib import Path

import replay_probe_v2 as probe
from production_controls_v1 import digest, load_release, mode_snapshot, need, read, stop_check, write


PARENT = "4f76e3f2673100393ad0b9b4c333c02b62e87998267c1bacee8479dded679894"
PROBE = "d419e8df3d5407a48e7359af8546b5d65e00a65d219292aa76a5f506b494f35a"
LIMITS = {"sample": 120, "grid": 240}
CAP = 64 * 1024**2


def capture(out, model, inputs, zeros, wrapper, state, initial, config, target):
    import torch

    need(not torch.backends.cudnn.deterministic, "unexpected baseline deterministic setting")
    torch.backends.cudnn.deterministic = True
    settings = dict(cudnn_deterministic=torch.backends.cudnn.deterministic,
                    cudnn_enabled=torch.backends.cudnn.enabled, benchmark=torch.backends.cudnn.benchmark,
                    cudnn_tf32=torch.backends.cudnn.allow_tf32, matmul_tf32=torch.backends.cuda.matmul.allow_tf32,
                    precision=torch.get_float32_matmul_precision(),
                    deterministic_algorithms=torch.are_deterministic_algorithms_enabled(),
                    deterministic_warn_only=torch.is_deterministic_algorithms_warn_only_enabled(),
                    workspace_config=os.environ.get("CUBLAS_WORKSPACE_CONFIG"),
                    tf32_override=os.environ.get("NVIDIA_TF32_OVERRIDE"), threads=torch.get_num_threads(),
                    cudnn=torch.backends.cudnn.version(), cuda=torch.version.cuda, torch=torch.__version__,
                    device=torch.cuda.get_device_name(0))
    need(settings == BASELINE | {"cudnn_deterministic": True}, "effective backend settings changed")
    write(out / "backend.json", settings)
    if out.parent.name == "sample":
        sample_capture(out, model, inputs, zeros, wrapper, state, initial, config, target)
    else:
        grid(out, model, inputs, zeros, wrapper, state, initial, config, target)


sample_capture = probe.capture


def grid(out, model, inputs, zeros, wrapper, state, initial, config, target):
    import numpy as np
    import torch
    from scipy.special import expit
    from production_map_core import integrate
    from qualification_checks import check_endpoint

    need(len(inputs[0]) == 1 and target["slot_zero_based"] == 0, "singleton support changed")
    before = mode_snapshot(model)
    points = []

    def observe(k, path, logit, gradients):
        need(k == len(points) and len(gradients) == 2, "grid point or derivative support")
        need(all(g is not None and bool(torch.isfinite(g).all()) for g in gradients), "invalid gradient")
        points.append(dict(step=k, path=[probe.digest(x) for x in path], logit=probe.digest(logit),
                           gradients=[probe.digest(g) for g in gradients]))

    source = inspect.getsource(integrate)
    anchor = "        values = torch.autograd.grad(logit, path)\n"
    need(source.count(anchor) == 1, "production integration observation anchor changed")
    namespace = dict(np=np, torch=torch, observe=observe)
    exec(compile(source.replace(anchor, anchor + "        observe(k, path, logit, values)\n"),
                 "<pinned-production-integrator-with-digests>", "exec"), namespace)
    try:
        maps, metrics, endpoints = namespace["integrate"](
            model, inputs, zeros, 0, wrapper, lambda: stop_check(out.parent.parent))
    finally:
        need(state() == initial and mode_snapshot(model) == before, "model state or GRU modes changed")
    need(len(points) == 257, "incomplete grid")
    probability = float(expit(config["coefficient"] * endpoints[1] + config["intercept"]))
    check_endpoint(endpoints[1], probability, int(probability >= config["threshold"]), target["reference"])
    arrays = {f"{n}_{branch}": array for n, values in maps.items()
              for branch, array in zip(("aia", "sharp"), values, strict=True)}
    np.savez(out / "maps.npz", **arrays)
    write(out / "grid.json", dict(points=points, endpoints=endpoints, metrics=metrics, state=initial,
                                  arrays={k: dict(shape=v.shape, dtype=str(v.dtype),
                                                  sha256=probe.hashlib.sha256(v.tobytes()).hexdigest())
                                          for k, v in arrays.items()}))
    need(all(row["completeness_pass"] and row["stability_pass"] for row in metrics.values()),
         "completeness or stability criterion failed")


def run_phase(spec, baseline, root, phase):
    phase_dir = root / phase
    phase_dir.mkdir()
    for role in ("process_a", "process_b"):
        stop_check(root)
        out = phase_dir / role
        out.mkdir()
        start = time.monotonic()
        reason = "child_exit"
        with (out / "console.txt").open("x") as log:
            child = subprocess.Popen([sys.executable, "-B", __file__, str(spec), str(baseline), str(out)],
                                     stdout=log, stderr=subprocess.STDOUT)
            try:
                while child.poll() is None:
                    if ((root / "STOP").exists() or time.monotonic() - start >= LIMITS[phase]
                            or size(root) > CAP):
                        reason = "stop_or_limit"
                        child.kill()
                        break
                    time.sleep(0.2)
            finally:
                if child.poll() is None:
                    reason = "interrupted"
                    child.kill()
                code = child.wait()
                elapsed = time.monotonic() - start
                write(out / "actual_exit.json", dict(actual_exit=code, seconds=elapsed, reason=reason))
        need(code == 0 and elapsed <= LIMITS[phase] and reason == "child_exit", f"{phase}/{role} failed")
        need(read(out / "gpu_guard_v5.json")["accepted"] and size(root) <= CAP, "admission or output cap")
    names = (["runtime.json", *(f"point_{i}.json" for i in range(3))]
             if phase == "sample" else ["grid.json"])
    pairs = {name: [digest(phase_dir / role / name) for role in ("process_a", "process_b")] for name in names}
    exact = all(a == b for a, b in pairs.values())
    write(phase_dir / "comparison.json", dict(exact=exact, hashes=pairs))
    need(exact, f"{phase} exact replay failed")


def size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


if __name__ == "__main__":
    spec, baseline, out = map(lambda s: Path(s).resolve(), sys.argv[1:])
    need(digest(probe.__file__) == PROBE, "probe source changed")
    BASELINE = read(baseline)["settings"]
    if out.name in ("process_a", "process_b"):
        probe.capture = capture
        probe.child(read(spec), out)
    else:
        load_release(spec, PARENT)
        out.mkdir()
        write(out / "binding.json", dict(source=digest(__file__), probe=PROBE, parent=PARENT,
                                         baseline=digest(baseline), limits=LIMITS, total_seconds=720,
                                         cap=CAP, settings=BASELINE | {"cudnn_deterministic": True}))
        for phase in ("sample", "grid"):
            run_phase(spec, baseline, out, phase)
        need(size(out) <= CAP, "final output cap")
