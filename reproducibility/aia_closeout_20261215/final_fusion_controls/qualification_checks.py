"""Final-fusion qualification primitives. No model loader or executable launcher."""
import math


def check_endpoint(logit, probability, decision, reference):
    for actual, name in ((logit, "raw_logit"), (probability, "calibrated_probability")):
        expected = reference[name]
        if not math.isfinite(actual) or not math.isfinite(expected):
            raise ValueError(f"nonfinite endpoint: {name}")
        if abs(actual - expected) > 1e-5 + 1e-5 * abs(expected):
            raise ValueError(f"endpoint mismatch: {name}")
    if decision != reference["prediction"]:
        raise ValueError("decision mismatch")


def check_gradient_rows(diagonal, summed, off_slots):
    """Check one branch with all incoming and outgoing off-slot derivatives."""
    if not diagonal or len(diagonal) != len(summed):
        raise ValueError("missing or incompatible diagonal gradients")
    if not all(math.isfinite(x) for x in (*diagonal, *summed)):
        raise ValueError("nonfinite diagonal gradients")
    for x, y in zip(diagonal, summed):
        if abs(x - y) > 1e-7 + 1e-5 * abs(x):
            raise ValueError("scalar/summed mismatch")
    for x in off_slots:
        if not math.isfinite(x) or abs(x) > 1e-8:
            raise ValueError("cross-slot gradient mismatch")


def check_branch_jacobian(rows, summed, slot):
    """Validate all outgoing/incoming off-slot blocks for one input branch."""
    slots = len(rows)
    if not 0 <= slot < slots or len(summed) != slots or any(len(row) != slots for row in rows):
        raise ValueError("missing Jacobian blocks")
    width = len(rows[slot][slot])
    if not width or any(len(block) != width for row in rows for block in row):
        raise ValueError("incompatible Jacobian block width")
    cross = (value for other in range(slots) if other != slot
             for block in (rows[slot][other], rows[other][slot]) for value in block)
    check_gradient_rows(rows[slot][slot], summed[slot], cross)
