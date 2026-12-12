# 19C4 explanation closeout | 12 December 2026

**125/132 model–target pairs completed and independently reviewed. Seven remain blocked.** All 66 fixed targets appear in the figure index. Primary coverage is 32 AIA-only and 39 original AIA+15-feature SHARP fusion pairs. Supplementary 2026 coverage is 27 pairs per model. The blocked AIA-only ordinals are 4, 11, 12, 13, 16, 20 and 22. They require original historical object identity for nine companion images. Missing panels are visibly labelled. The original selection used outcomes and prediction variability that had already been inspected. These selected cases are descriptive and do not estimate population-level attribution behaviour.

Production used the frozen raw-logit target, zero normalized baseline, original ordered companion batches and joint paths for fusion, and the original 64/256 trapezoidal integration. Qualification covered four original batches and five path points; the 240 worker and reviewer derivative records matched. This is bounded numerical evidence under the measured workstation runtime. The historical effective CUDA/backend flags remain unknown. Qualification does not establish equivalence at every path point, historical companion identities, or physical feature importance.

All 125 selected maps matched in independent production replay. Sixteen slices passed fresh GPU admission and exited 0. Completeness uses 0.01 + 0.05 × absolute logit change, and 64-to-256 stability uses relative L1 <= 0.10. Exactly one pair was flagged. No target or limit changed.

| Flagged original fusion case | Completeness error | Frozen limit | Verdict |
| --- | ---: | ---: | --- |
| 20251107_1500_HARP13999_NOAA14272, 64 steps | 0.731506 | 0.409872 | Fail |
| Same case, 256 steps | 0.007671 | 0.409872 | Pass |

Its 64-to-256 relative L1 was 0.093522, within the 0.10 stability limit. Stability and completeness are distinct checks. In this case the same large positive SHARP cell, SAVNCPP at −96 minutes, is visible at both grids (+2.579 at 64 steps and +2.392 at 256). MEANJZH at −192 minutes remains negative (−1.122 and −0.999). Those are signed contributions to this model’s raw logit along the specified reference path. The visual similarity of the two heatmaps does not erase the 64-step completeness failure. The 256-step result is a higher-resolution numerical reference under the frozen protocol.

Each target figure uses one zero-centred symmetric colour scale for its AIA panels across both models and grids, with no clipping. SHARP uses its own symmetric scale, shared across the two grids. Magnitudes should only be compared within the declared scale. AIA channels appear in the frozen 94, 131, 171, 193, 211, 335 Å order and rows show −288, −192 and −96 minutes. Panels are on the model pixel grid, with no solar-image overlays or physical coordinate claims. The 15 SHARP features are numbered and keyed in their original order. Comparison across grids uses identical labels and scale, with the frozen decisions, calibrated probabilities and completeness/stability outcomes shown.

The completed baseline/reset controls constrain interpretation. Material baseline sensitivity and residual SHARP pattern similarity after full reset limit claims of feature faithfulness. The plates do not identify causal drivers or establish physical feature importance. No model or cohort metrics were recomputed.
