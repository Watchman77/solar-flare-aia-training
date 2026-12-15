# Evaluation and handover protocols

## Frozen preprocessing and CUDA validation

Verify the original SVML source, licence, 1,344-byte constant-table pin and frozen diagnostic manifest. Use a separate Windows x64 build and preserve the original numerical instructions and constants. The Windows bridge checks CPU and OS support, uses the finite float32 input domain and preserves the Windows ABI. Keep the frozen model, normalisation, calibrator and threshold byte-identical.

Use the fixed eight-case preprocessing-only canary and require every AIA and SHARP digest to match. For CUDA integration, preserve the first eight as one original batch and the remaining 66 as their 11 original groups. Require exact tensor hashes before scoring, `rtol=1e-5` and `atol=1e-5` on logits and probabilities, exact decisions and unchanged model state. Preserve failed attempts and actual process exits. The original Linux dispatch path remains unknown.

## Shared Windows GPU admission

V5 preserves reviewed process identities, protected DWM corroboration, three valid samples from the required CUDA and compute counters, and at least 8 GiB of free GPU memory. Missing or inconsistent process or engine telemetry, active competing compute and an unstable process list stop admission. Record total GPU utilization as context. The guard runs afresh before each scoring worker. V4 stays in the archive with its prior resource rejection evidence.

## Finite primary releases

Use the verified read-only Seagate dataset, with code, runtime and output storage outside OneDrive. Derive explicit scope, block boundaries, case order and original batch grouping from the frozen manifest and index. Pin all sources, runtime binaries, object bindings and the checkpoint. Verify historical MD5 and school SHA-256 on the exact image buffer read by the decoder. Preserve URI and generation separately from local paths.

Run only one admitted block at a time. Preserve frozen FP32/TF32 settings, exact batch shape and final-batch size, case labels, model state, calibration and decisions. Save per-case tensor hashes, scoring output and provenance. Keep the 1,800-second worker limit, 120-second independent-review limit, 200 MiB per-block output limit and 20 GiB disk reserve under the release's cumulative limits. A STOP marker, resource failure, input mismatch, state change, execution failure or review failure stops the release. Keep partial evidence and actual exits. The next block requires independent acceptance of the preceding one.

## Ordered primary reconciliation

Reconcile the accepted 2021 and 2025 archived CSVs and accepted Windows 2022–2024 records against the frozen primary index by case ID, year, label and SHARP row. Verify archived artifact hashes and available actual-exit receipts, and retain the unresolved historical parent launcher and OS-exit gaps. Check within-year order, then produce the digest of the union in original full-index order. Keep this as a support and lineage check. Performance metrics and supplementary 2026 require separate scoped work.
