# AIA completion ledger

11 December 2026. Status applies to the stated scope. Transfer, diagnostic prediction compatibility and scientific acceptance are separate gates.

| Work | Status | Evidence and next gate |
| --- | --- | --- |
| Seagate transfer | accepted complete | Handover final, exit and safe-eject receipts record 50,096 files and exit 0. Preserve the Seagate backup. |
| School AIA file verification | accepted complete | OneDrive Desktop working copy passed all 50,096 exact paths, sizes and SHA-256 digests, covering 275,282,510,740 bytes. Exit 0. See verification summary and per-file results. |
| Frozen SHARP16 refit and calibration | accepted complete | Handover records nine epochs and 44,995 Cycle 24 fit cases, with accepted fit/calibration archives. The frozen model hash was confirmed on the school copy. Preserve calibration and threshold. |
| School CUDA prediction comparison | accepted complete | Diagnostic scope only. School review records 74/74 logits and probabilities within frozen tolerances, exact decisions, and 74/74 SHARP digests. AIA input digest matches were 0/74. Reuse the receipt. |
| Local preprocessing readiness and provenance | accepted complete | The 19-entry diagnostic manifest passed. NumPy 2.2.6 reports float32 AVX512_SKX dispatch. Installed x64 LLVM tools report Clang and LLD 13.0.1. |
| Exact AIA preprocessing eight-case canary | accepted complete | All eight original AIA and SHARP tensor digests matched the isolated Windows candidate. Exit 0. The original Linux dispatch remains unknown. See run record. |
| Remaining 66 exact-input validation | accepted complete | All AIA and SHARP digests matched the original references using the pinned candidate. See the [combined review](receipts/cuda_74_compact.json). |
| Complete 74-case preprocessing/runtime gate | accepted complete | Both candidate workers passed the reviewed WDDM v4 guard and exited 0. All 74 exact inputs and original prediction checks passed across 12 original batches. See the [combined review](receipts/cuda_74_compact.json). |
| Primary 2021/2025 evaluation | accepted complete | Handover records 13,833 accepted cases. Reuse those results. |
| Historical evaluation source recovery | accepted complete | The ZIP passed all 105 checks and binds both historical runners, reviewers, input contract and 87 pending blocks. Standalone parent launcher and explicit historical OS process exits remain unlocated. |
| First Windows scoring-controller release and block | accepted complete | Controller and independent reviewer both exited 0 for the 512 cases in `2022_00000_00512`. See controller acceptance. |
| Second 2022 block review-only recovery | accepted complete | Scored payload accepted independently without rerunning inference. Both original failure evidence and corrected review exit are preserved. See the 2022 continuation. |
| Third 2022 block | accepted complete | `2022_01024_01536` passed scoring and independent review for all 512 cases. |
| Primary 2022 evaluation | accepted complete | The closeout seal binds all 9,009 cases and 18 accepted blocks, with original order and zero duplicates or omissions. See the [2023 release and 2022 seal record](receipts/primary_2023_completion_seal.json). |
| Primary 2023 evaluation | accepted complete | 11,188 cases in all 22 original blocks. Each scoring and independent review process exited 0. The year was sealed after ordered index reconciliation with zero duplicates or omissions. See [2023 closeout](receipts/primary_2023_completion_seal.json). |
| Primary 2024 evaluation | accepted complete | All 11,373 cases across 23 original blocks passed scoring and independent review, with actual exits of 0. The year-only seal records original order, zero duplicates and zero omissions. See [2024 closeout](receipts/primary_2024_completion_seal.json). |
| Primary 2021–2025 case reconciliation | accepted complete | All 45,403 accepted cases matched frozen index IDs, within-year order, labels and SHARP rows. Zero duplicates or omissions. The [read-only reconciliation receipt](receipts/primary_2021_2025_reconciliation.json) records the frozen-order digest and original prediction artifact hashes. No rescoring or performance metrics. |
| Supplementary 2026 evaluation | blocked | 12,159 cases. Run after the primary backfill and preprocessing acceptance. Keep later-year inspection and supplementary reporting explicit. |
| 66 explanation targets | blocked | Handover records a prepared target set under protocol 19C4. Bind the protocol and target artifacts and finish the preprocessing gate before numerical work. |
| Inventory school handover and AIA manifest for prior results | accepted complete | All 11 handover inventory hashes match. The verified manifest does not identify dedicated 19C4, uncertainty, robustness, controls, GOES or prediction receipts by filename. |
| Uncertainty, robustness and matched controls | blocked | Need the existing accepted output inventory and method receipts before enumerating scientific gaps. Their absence from the school manifest by filename does not establish that they were never produced. |
| GOES originals | accepted complete | Handover records 6,591 originals and 31,269,165,081 bytes collected and numerically reviewed. School location is unconfirmed. Reuse existing originals. |
| GOES availability and temporal support | blocked | Requires the study interpretation choice between retrospective archived data and verified historical delivery. Processing support for parameter-fit epochs, centered median, interpolation and later-dependent flags remains unresolved. |
| GOES-only, SHARP+GOES, three-input fusion | blocked | Requires the preceding availability and temporal-support decisions and pinned matched-support controls. Preserve Cycle 24 fit, selection, preprocessing and calibration roles. |
| Bounded Transformer comparison | proposed | Specify the justified comparator and matched support after GOES gates, before any fit or later-year evaluation. |

## Numerical run record

Before starting a new numerical task, record its input, code and applicable model hashes, exact case support, runtime and output limits, acceptance criteria and output location. Record the actual exit code and elapsed time in the run directory, including failures. Preserve output and failure records before considering a revised task. An unmet gate blocks downstream runs.
