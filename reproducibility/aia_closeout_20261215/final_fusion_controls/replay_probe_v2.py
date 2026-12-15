"""Two-process, single-case digest diagnostic without integration."""
import ast
from contextlib import contextmanager
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

from production_controls_v1 import load_release, mode_snapshot, need, read, write
from qualification_checks import check_endpoint


CASE = "20221231_2324_HARP8918_NOAA13176"
LIMIT = 98
CAP = 33_000_000


def digest(value):
    array = value.detach().contiguous().cpu().numpy()
    return dict(dtype=str(array.dtype), shape=list(array.shape),
                sha256=hashlib.sha256(array.tobytes()).hexdigest())


@contextmanager
def intermediate_trace(model, forward, backward, kind):
    import torch

    def leaves(value):
        if isinstance(value, torch.Tensor):
            yield value
        elif isinstance(value, (tuple, list)):
            for item in value:
                yield from leaves(item)

    handles = []

    def trace(name):
        def hook(_module, args, result):
            seq = len(forward)
            forward.append(dict(module=name, inputs=[digest(t) for t in leaves(args)],
                                outputs=[digest(t) for t in leaves(result)]))
            for j, tensor in enumerate(leaves(result)):
                if tensor.requires_grad:
                    def record(grad, key=(seq, j, name)):
                        backward[kind()].append(dict(key=key, digest=None if grad is None else digest(grad)))
                    handles.append(tensor.register_hook(record))
        return hook

    try:
        for name, module in model.named_modules():
            if name:
                handles.append(module.register_forward_hook(trace(name)))
        yield
    finally:
        for handle in reversed(handles):
            handle.remove()


def capture(out, model, inputs, zeros, wrapper, state, initial, config, target):
    import torch
    from scipy.special import expit

    effective = dict(torch=torch.__version__, cuda=torch.version.cuda, cudnn=torch.backends.cudnn.version(),
                     device=torch.cuda.get_device_name(0), threads=torch.get_num_threads(),
                     precision=torch.get_float32_matmul_precision(), benchmark=torch.backends.cudnn.benchmark,
                     cudnn_enabled=torch.backends.cudnn.enabled, cudnn_tf32=torch.backends.cudnn.allow_tf32,
                     matmul_tf32=torch.backends.cuda.matmul.allow_tf32,
                     cudnn_deterministic=torch.backends.cudnn.deterministic,
                     deterministic_algorithms=torch.are_deterministic_algorithms_enabled(),
                     deterministic_warn_only=torch.is_deterministic_algorithms_warn_only_enabled(),
                     workspace_config=os.environ.get("CUBLAS_WORKSPACE_CONFIG"),
                     tf32_override=os.environ.get("NVIDIA_TF32_OVERRIDE"))
    before = mode_snapshot(model)
    need(len(inputs[0]) == 1 and target["slot_zero_based"] == 0, "expected original singleton batch")
    write(out / "runtime.json", dict(settings=effective, state=initial, target=target,
                                     inputs=[digest(x) for x in inputs], zeros=[digest(x) for x in zeros]))
    for k, alpha in enumerate((0.0, 0.5, 1.0)):
        path = []
        for x, z in zip(inputs, zeros, strict=True):
            value = x.clone()
            value[0] = x[0] if alpha == 1 else z + alpha * (x[0] - z)
            path.append(value.requires_grad_(True))
        forward, backward = [], {"scalar": [], "summed": []}
        kind = "scalar"

        try:
            with intermediate_trace(model, forward, backward, lambda: kind):
                with wrapper(model) as count:
                    need(count == 2, "unexpected GRU wrapper coverage")
                    logits = model(*path)
                scalar = torch.autograd.grad(logits[0], path, retain_graph=True)
                kind = "summed"
                summed = torch.autograd.grad(logits.sum(), path)
        finally:
            need(mode_snapshot(model) == before and state() == initial, "state or mode restoration failed")
        with torch.no_grad():
            ordinary = model(*path)
        need(bool(torch.isclose(logits, ordinary, rtol=1e-5, atol=1e-5).all()), "wrapped endpoint mismatch")
        metrics = []
        for left, right in zip(scalar, summed, strict=True):
            need(left is not None and right is not None, "missing model-input derivative")
            need(bool(torch.isfinite(left).all() and torch.isfinite(right).all()), "nonfinite derivative")
            err = (left - right).abs()
            need(bool((err <= 1e-7 + 1e-5 * left.abs()).all()), "scalar/summed criterion")
            metrics.append(float(err.max()))
        value = float(logits[0].detach())
        if alpha == 1:
            probability = float(expit(config["coefficient"] * value + config["intercept"]))
            check_endpoint(value, probability, int(probability >= config["threshold"]), target["reference"])
        write(out / f"point_{k}.json", dict(alpha=alpha, path=[digest(x) for x in path], logit=digest(logits),
              ordinary_logit=digest(ordinary), forward=forward, backward=backward,
              scalar=[digest(x) for x in scalar], summed=[digest(x) for x in summed],
              max_scalar_summed=metrics, cross_slot="singleton, no off-slot derivatives"))


def child(release, out):
    # Reuse the exact pinned production preprocessing and setup, ending before maps.
    source = Path(__file__).with_name("production_controls_v1.py")
    code = source.read_text()
    node = next(n for n in ast.parse(code).body if isinstance(n, ast.FunctionDef) and n.name == "child")
    body = ast.get_source_segment(code, node)
    prefix, marker, _ = body.partition('        row = dict(accepted[target["id"]], conditions=[])')
    need(bool(marker), "production loader source boundary")
    prefix = prefix.replace('    conditions = map_conditions(phase)', '    targets = [t for t in targets if t["id"] == CASE]\n    need(len(targets) == 1, "case support")')
    prefix += "        capture(out, model, inputs, references['zero'], wrapper, state, initial, config, target)\n"
    ns = vars(sys.modules["production_controls_v1"]).copy() | {"CASE": CASE, "capture": capture}
    exec(compile(prefix, str(source) + "<diagnostic-prefix>", "exec"), ns)
    ns["child"](release, out.parent, out, "zero", "diagnostic")


def supervise(spec, release, out):
    out.mkdir()
    for role in ("process_a", "process_b"):
        dest = out / role
        dest.mkdir()
        start = time.monotonic()
        reason = "child_exit"
        with (dest / "console.txt").open("x") as log:
            process = subprocess.Popen([sys.executable, "-B", __file__, str(spec), str(out), role],
                                       stdout=log, stderr=subprocess.STDOUT)
            try:
                while process.poll() is None:
                    if (time.monotonic() - start >= LIMIT or (out / "STOP").exists() or
                        sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) > CAP):
                        reason = "stop_or_limit"
                        process.kill()
                        break
                    time.sleep(0.2)
            finally:
                if process.poll() is None:
                    reason = "interrupted"
                    process.kill()
                code = process.wait()
                write(dest / "actual_exit.json", dict(actual_exit=code, reason=reason, seconds=time.monotonic()-start))
        elapsed = read(dest / "actual_exit.json")["seconds"]
        need(code == 0 and reason == "child_exit" and elapsed <= LIMIT, f"{role} failed or timed out")
        need(read(dest / "gpu_guard_v5.json")["accepted"], f"{role} admission")
        need(len(list(dest.glob("point_*.json"))) == 3, f"{role} incomplete")
        need(sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) <= CAP, "output cap")


if __name__ == "__main__":
    path, out = [Path(p).resolve() for p in sys.argv[1:3]]
    if len(sys.argv) == 4:
        child(read(path), out / sys.argv[3])
    else:
        release = load_release(path, "4f76e3f2673100393ad0b9b4c333c02b62e87998267c1bacee8479dded679894")
        supervise(path, release, out)
