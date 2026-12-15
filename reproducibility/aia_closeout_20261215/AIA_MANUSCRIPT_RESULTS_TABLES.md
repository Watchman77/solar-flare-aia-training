# Manuscript tables for frozen SHARP16+AIA results

Draft tables transcribed from the accepted cohort-analysis seal. Primary and supplementary results have separate rows and no pooled estimate. Earlier test-period and 2026 inspection is disclosed.

## Table 1. Discrimination, probability quality and frozen operating point

| Cohort | Cases | M/X events | ROC AUC [95% CI] | Average precision [95% CI] | Brier | Log loss | TSS [95% CI] | HSS2 |
| --- | ---: | ---: | --- | --- | ---: | ---: | --- | ---: |
| Primary 2021–2025 | 45,403 | 2,151 | 0.8260 [0.7920, 0.8596] | 0.1883 [0.1319, 0.2650] | 0.0416 | 0.1682 | 0.4669 [0.3822, 0.5457] | 0.1482 |
| Supplementary 2026 | 12,159 | 803 | 0.6942 [0.5628, 0.8079] | 0.3086 [0.0947, 0.5090] | 0.0577 | 0.3331 | 0.2597 [0.0632, 0.4336] | 0.1662 |

| Cohort | TN | FP | FN | TP | Precision | Recall | F1 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary 2021–2025 | 32,883 | 10,369 | 631 | 1,520 | 0.1278 | 0.7066 | 0.2165 |
| Supplementary 2026 | 9,893 | 1,463 | 491 | 312 | 0.1758 | 0.3885 | 0.2420 |

Point estimates use saved calibrated event probabilities and the frozen threshold of 0.0320807627055138. Intervals are percentile 95% region-component bootstrap intervals conditional on the fitted pipeline. Primary support includes 985 components, 89 with events. Supplementary support includes 128, 22 with events. Supplementary calendar intervals were withheld under the prespecified class-group rule.

## Table 2. Paired primary benchmark comparisons

| Frozen comparator | Comparator ROC AUC | Comparator AP | Comparator Brier | Comparator TSS | Fusion − baseline AP [95% CI] | Fusion − baseline Brier [95% CI] |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Temporal AIA 19A4 | 0.6538 | 0.0867 | 0.0455 | 0.1998 | +0.1017 [0.0377, 0.1769] | -0.0039 [-0.0069, -0.0014] |
| SHARP logistic 18C2 | 0.8729 | 0.2845 | 0.0451 | 0.6051 | -0.0962 [-0.1881, -0.0161] | -0.0035 [-0.0095, 0.0025] |
| SHARP forest 18C2 | 0.8742 | 0.2169 | 0.0407 | 0.5053 | -0.0286 [-0.0598, 0.0055] | +0.0009 [-0.0003, 0.0022] |

All rows use the same 45,403 primary cases, with identical region draws per pair and each model’s own frozen threshold. Native baseline support exceeds matched support by 3,926 cases for temporal AIA and 30 for each SHARP baseline. Lower Brier is better. Supplementary comparator support is unavailable.

## Table 3. Descriptive annual summaries

| Scope | Year | Cases | M/X events | ROC AUC | AP | Brier | Log loss | TSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary | 2021 | 4,575 | 124 | 0.8470 | 0.1452 | 0.0244 | 0.1099 | 0.4941 |
| Primary | 2022 | 9,009 | 113 | 0.7704 | 0.0436 | 0.0144 | 0.0731 | 0.3249 |
| Primary | 2023 | 11,188 | 246 | 0.7265 | 0.0728 | 0.0251 | 0.1221 | 0.2940 |
| Primary | 2024 | 11,373 | 1,159 | 0.8644 | 0.4715 | 0.0795 | 0.2858 | 0.5344 |
| Primary | 2025 | 9,258 | 509 | 0.8094 | 0.1531 | 0.0500 | 0.2011 | 0.4257 |
| Supplementary | 2026 | 12,159 | 803 | 0.6942 | 0.3086 | 0.0577 | 0.3331 | 0.2597 |

The annual summaries describe the realised cohorts at the same frozen operating point. Prevalence and region mix vary by year. Report the separate reliability and support figures alongside these tables.

Source: [accepted cohort analysis](AIA_COMPLETE_COHORT_RESULTS.md). Table values are rounded for presentation.

## Separate SHARP16 archive-only architecture comparison

The accepted GRU and Transformer comparison uses the same archived SHARP16 cases and frozen catalogue labels. Primary AP was 0.2916 for GRU and 0.2857 for Transformer. Supplementary AP was 0.3360 and 0.3916. The paired AP and TSS region intervals included zero in both cohorts. Primary Transformer decisions reduced false alarms by 893 and increased misses by 29. Supplementary Transformer decisions increased false alarms by 63 and reduced misses by 26. Supplementary log loss favored the Transformer in region resampling, with calendar intervals withheld. Include the sealed comparison tables and figures as a separate results subsection. The SHARP16 design is single-seed and unequal-capacity, with definitive tracking and unverified upstream/follow-up support. It does not settle the incremental AIA or GOES modality question.

## Final SHARP16+AIA fusion explanation controls

We evaluated reference choice and parameter resets on seven fixed, previously inspected cases from four region components (two true positives, two false positives, two true negatives and one false negative). Components recur across cases. Each 256-step signed cosine compares one branch of a perturbed attribution map with the same branch of the intact zero-reference attribution for the same case. The mean and median reference tensors were derived solely from the permitted Cycle24 training membership under the sealed reference recipe. The three reset stages used the three frozen seeds, retaining the zero reference. Signed cosine describes map alignment and does not measure attribution magnitude or forecasting performance.

| Condition | Comparisons per branch | AIA signed cosine, median [range] | SHARP signed cosine, median [range] |
| --- | ---: | ---: | ---: |
| Mean reference | 7 | 0.754 [0.151, 0.963] | 0.688 [−0.454, 0.710] |
| Median reference | 7 | 0.654 [0.236, 0.939] | 0.688 [−0.453, 0.750] |
| Head reset | 21 | −0.200 [−0.850, 0.837] | 0.047 [−0.877, 0.823] |
| Head + temporal reset | 21 | 0.011 [−0.905, 0.926] | 0.207 [−0.648, 0.893] |
| Full-model reset | 21 | 0.002 [−0.006, 0.017] | 0.350 [−0.667, 0.723] |

Changing the reference produced case-specific alignment changes. AIA signed cosine remained positive for the mean and median reference in these cases, while both SHARP reference conditions included negative values. Head and head-plus-temporal resets produced both positive and negative alignment in both branches. After full-model resets, AIA alignment was consistently near zero and SHARP alignment remained variable. These are descriptive model-behaviour checks on this case set. The repeated cases, components and reset seeds do not supply independent observations, population inference, or causal or physical evidence.

The worker and independent reviewer matched exactly on all 84 target-condition maps at 64 and 256 steps. The frozen completeness and stability checks passed throughout this final-fusion set. Earlier failed admission and replay attempts remain recorded. The original-model explanation study is a separate result with 125/132 completed pairs, seven blocked, and one retained 64-step completeness failure whose 256-step map passed.

[Reference-sensitivity figure](final_fusion_controls/figures/reference_sensitivity.png) and [parameter-reset figure](final_fusion_controls/figures/reset_sensitivity.png). The [plotting source](final_fusion_controls/figures/plot_accepted_controls_v2.py) reproduces both from the anonymized plotting table.
