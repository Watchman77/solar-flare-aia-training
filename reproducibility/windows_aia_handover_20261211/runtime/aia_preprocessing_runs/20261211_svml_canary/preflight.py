import hashlib
import json
import re
import struct
import sys
from pathlib import Path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


source, diagnostic, out = map(Path, sys.argv[1:])
bundle = json.loads((source / "HASHES.json").read_text())
assert len(bundle) == 24
for name, pin in bundle.items():
    path = source / name
    assert (path.stat().st_size, sha(path)) == (pin["bytes"], pin["sha256"]), name

original = source / "original_svml"
for name, pin in json.loads((original / "source_pins.json").read_text()).items():
    assert (original / name).stat().st_size == pin["bytes"] and sha(original / name) == pin["sha256"]
table = (original / "asinh_avx512_constant_table.bin").read_bytes()
assert len(table) == 1344
assert hashlib.sha256(table).hexdigest() == "a66bcb24ac978a39a0647f3f8ff67fd58b65c04491ebc7920e905533984d1526"
assert struct.unpack_from("<16I", table, 512) == (0x7f7fffff,) * 16

coff = source / "windows_candidate_and_static_evidence/svml_coff_metadata_only.s"
pinned_text = (original / "svml_z0_asinh_s_la.s").read_text()
coff_text = coff.read_text()


def instructions(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return [line.strip() for line in text.splitlines()
            if re.match(r"^\s*[a-z][a-z0-9]*\s", line)]


assert instructions(pinned_text) == instructions(coff_text)
for assembly in (pinned_text, coff_text):
    constants = assembly.split("__svml_sasinh_data_internal_avx512:\n", 1)[1]
    values = re.findall(r"^\s*\.long\s+(\d+)\s*$", constants, flags=re.M)
    assert struct.pack("<336I", *map(int, values)) == table

# Use a fixed aligned frame and valid Windows unwind metadata. The saved
# routine's scratch vector accesses are unaligned. The finite-input guard
# excludes the private rare handler, whose scratch still gets a valid frame.
def replace_once(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)


adapted = replace_once(coff_text, "__svml_asinhf16:\n",
                       ".seh_proc __svml_asinhf16\n__svml_asinhf16:\n")
adapted = replace_once(
    adapted,
    "        pushq     %rbp\n        movq      %rsp, %rbp\n"
    "        andq      $-64, %rsp\n        subq      $192, %rsp\n",
    "        subq      $200, %rsp\n        .seh_stackalloc 200\n        .seh_endprologue\n",
)
adapted = replace_once(adapted, "        movq      %rbp, %rsp\n        popq      %rbp\n",
                       "        addq      $200, %rsp\n")
adapted = replace_once(adapted, "..LN__svml_asinhf16.0:\n", ".seh_endproc\n..LN__svml_asinhf16.0:\n")
rare_label = "__svml_sasinh_cout_rare_internal"
head, rare = adapted.split(f"{rare_label}:\n", 1)
rare, tail = rare.split("..LN__svml_sasinh_cout_rare_internal.1:", 1)
assert rare.count("-8(%rsp)") == 5 and rare.count("        ret\n") == 2
rare = replace_once(rare, "..L53:\n",
                    "..L53:\n        subq $8, %rsp\n        .seh_stackalloc 8\n        .seh_endprologue\n")
rare = rare.replace("-8(%rsp)", "(%rsp)").replace("        ret\n", "        addq $8, %rsp\n        ret\n")
adapted = (head + f".seh_proc {rare_label}\n{rare_label}:\n" + rare
           + ".seh_endproc\n..LN__svml_sasinh_cout_rare_internal.1:" + tail)

manifest = diagnostic / "manifest.json"
assert sha(manifest) == sha(source / "frozen_diagnostic/original_manifest.json")
inputs = json.loads(manifest.read_text())["files"]
for name, pin in inputs.items():
    path = diagnostic / name
    assert (path.stat().st_size, sha(path)) == (pin["bytes"], pin["sha256"]), name
cases = json.loads((diagnostic / "cases.json").read_text())
assert len(cases["cases"]) == 8 and (cases["rtol"], cases["atol"]) == (1e-5, 1e-5)

(out / "svml_windows.s").write_text(adapted, encoding="utf-8")
(out / "SVML_LICENSE.txt").write_bytes((original / "SVML_LICENSE.txt").read_bytes())
record = {
    "source_manifest_sha256": sha(source / "HASHES.json"),
    "source_entries": bundle,
    "frozen_diagnostic_manifest_sha256": sha(manifest),
    "frozen_diagnostic_entries": inputs,
    "candidate_sources": {name: sha(out / name) for name in
                          ("preflight.py", "svml_windows.s", "bridge.s", "guard.c", "canary.py")},
    "cases": [{"id": row["id"], "reference": row["tensor_reference"]} for row in cases["cases"]],
    "runtime_limit_seconds": 600,
    "output_allowance_bytes": 200 * 1024**2,
    "acceptance": "All exact AIA and SHARP tensor digests, fail fast",
    "output_directory": str(out),
}
(out / "preflight.json").write_text(json.dumps(record, indent=2) + "\n")
