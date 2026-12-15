# Final SHARP16+AIA fusion controls v3

**Status: sealed for review of the case selection and protocol amendment. No execution release.**

The selection pool remains the same 74 previously inspected final-fusion diagnostic cases. Walk the saved first-eight then remaining-66 reference order and take the first two TP, two FP, two TN and sole FN according to frozen labels and decisions. Repeated components are permitted. Preserve batch boundaries, companion order and zero-based selected slots. The target register records each full batch and reference and tensor bindings. The selection uses outcomes and defines case-level numerical and model-behaviour diagnostics only. It supports no population-level estimates or region-independent claims.

| Target in reference order | Stratum | Connected region component | Batch slot |
| --- | --- | --- | ---: |
| `20210114_0224_HARP7532_NOAA12796` | TN | `ARCOMP_af40d31f60b62ca2` | 0 |
| `20210114_0400_HARP7532_NOAA12796` | TN | `ARCOMP_af40d31f60b62ca2` | 1 |
| `20220101_0148_HARP7896_NOAA12919` | FP | `ARCOMP_d6871d3d6fe789c5` | 2 |
| `20221231_2324_HARP8918_NOAA13176` | FP | `ARCOMP_6b7325087c545942` | 0 |
| `20241229_2148_HARP12492_NOAA13939` | TP | `ARCOMP_d3f61796347afdc6` | 1 |
| `20250101_0548_HARP12492_NOAA13939` | TP | `ARCOMP_d3f61796347afdc6` | 0 |
| `20250101_1036_HARP12492_NOAA13939` | FN | `ARCOMP_d3f61796347afdc6` | 4 |

**Seven cases span four components.** Both TNs share `ARCOMP_af40d31f60b62ca2`. Both TPs and the FN share `ARCOMP_d3f61796347afdc6`. Each FP is in a separate component. No additional test cases were considered.

Only case selection changes from v2. The 84-map ceiling, 64/256-step grids, endpoint tolerances and exact decisions, scalar/summed and cross-slot derivative criteria, completeness and stability formulas, reset scopes and seeds, reference construction and independent review requirements carry forward from v1 and v2. The Cycle24 internal-training-only reference gate retains its own distinct-component and exclusion requirements. The final model worker/reviewer implementation, production reference tensors, and binding and resource checks remain prerequisites to execution. No model forwards, attribution or fitting ran. The original 125/132 closeout and both earlier support failures remain preserved.
