"""Selected-slot joint integrated gradients for the v3 control protocol."""
import numpy as np
import torch


def map_conditions(phase):
    if phase == "zero":
        return [("zero", None, None)]
    if phase != "controls":
        raise ValueError("unknown phase")
    return [("mean", None, None), ("median", None, None)] + [
        ("zero", stage, seed)
        for stage in ("head", "head_temporal", "all")
        for seed in (2026100101, 2026100102, 2026100103)
    ]


def integrate(model, batch, baseline, slot, wrapper, stop, steps=(64, 256)):
    fine = max(steps)
    delta = tuple(x[slot] - b for x, b in zip(batch, baseline, strict=True))
    accum = {n: [torch.zeros_like(d, dtype=torch.float64) for d in delta] for n in steps}
    endpoints = []
    for k in range(fine + 1):
        stop()
        path = []
        for x, b, d in zip(batch, baseline, delta, strict=True):
            value = x.clone()
            value[slot] = x[slot] if k == fine else b + (k / fine) * d
            path.append(value.requires_grad_(True))
        with wrapper(model) as count:
            if count != 2:
                raise ValueError("unexpected GRU wrapper count")
            logit = model(*path)[slot]
        values = torch.autograd.grad(logit, path)
        if k in (0, fine):
            with torch.no_grad():
                ordinary = model(*path)[slot]
            if not torch.isclose(logit, ordinary, rtol=1e-5, atol=1e-5):
                raise ValueError("wrapped and ordinary path endpoints differ")
            endpoints.append(float(logit.detach()))
        for n in steps:
            if k % (fine // n) == 0:
                for a, g in zip(accum[n], values, strict=True):
                    a.add_(g[slot], alpha=0.5 if k in (0, fine) else 1.0)
    maps = {n: [(a * d / n).cpu().numpy() for a, d in zip(accum[n], delta, strict=True)] for n in steps}
    if not np.isfinite(endpoints).all() or any(not np.isfinite(a).all() for parts in maps.values() for a in parts):
        raise ValueError("nonfinite attribution")
    change = endpoints[-1] - endpoints[0]
    reference = maps[fine]
    mass = sum(np.abs(a).sum() for a in reference)
    diagnostics = {}
    for n, parts in maps.items():
        error = abs(sum(float(a.sum()) for a in parts) - change)
        stability = sum(np.abs(a - b).sum() for a, b in zip(parts, reference, strict=True)) / max(mass, 1e-8)
        diagnostics[str(n)] = {
            "completeness_error": error, "completeness_pass": bool(error <= 0.01 + 0.05 * abs(change)),
            "relative_l1": float(stability), "stability_pass": bool(stability <= 0.10),
        }
    return maps, diagnostics, endpoints
