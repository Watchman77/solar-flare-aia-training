# Frozen AIA cohort results

The primary evaluation covers 45,403 cases across 2021–2025. The supplementary evaluation covers 12,159 cases in 2026. Prior test-period and 2026 inspection is disclosed. The analysis used only the sealed predictions and the original frozen decisions.

| Scope | Cases | Positives | ROC AUC | Average precision | Calibrated Brier | Calibrated log loss | TSS | HSS2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary 2021–2025 | 45,403 | 2,151 | 0.8260 | 0.1883 | 0.04160 | 0.16824 | 0.4669 | 0.1482 |
| Supplementary 2026 | 12,159 | 803 | 0.6942 | 0.3086 | 0.05767 | 0.33309 | 0.2597 | 0.1662 |

The primary threshold counts were **32,883 TN, 10,369 FP, 631 FN and 1,520 TP**. Precision was 0.1278 and recall was 0.7066. Supplementary counts were **9,893 TN, 1,463 FP, 491 FN and 312 TP**. Precision was 0.1758 and recall was 0.3885. Raw Brier was 0.10948 for primary and 0.07755 for supplementary. Ten-bin calibrated event ECE was 0.01292 and 0.04907, respectively.

Primary average precision had a 95% region interval of **0.132–0.265** and TSS had **0.382–0.546**. Supplementary intervals were **0.095–0.509** and **0.063–0.434**, respectively. Primary month-block AP sensitivity was **0.140–0.251**. Supplementary month-block intervals were withheld under the predeclared class-group rule with only eight observed months and seven containing positives. Region and calendar intervals assess separate dependence assumptions. They are conditional on the fitted pipeline and do not capture training variability or establish individual forecast coverage.

## Frozen matched primary benchmarks

All comparisons use the same 45,403 eligible fusion cases and identical paired group draws. The AIA reference had 3,926 additional native cases and the two SHARP references each had 30. These counts reflect different historical support definitions.

| Comparator | Fusion minus baseline AP | Paired 95% region interval | Fusion minus baseline Brier | Fusion minus baseline TSS | Paired 95% region interval |
| --- | ---: | --- | ---: | ---: | --- |
| 19A4 temporal AIA | +0.1017 | +0.0377 to +0.1769 | −0.00386 | +0.2671 | +0.1360 to +0.4021 |
| 18C2 SHARP logistic | −0.0962 | −0.1881 to −0.0161 | −0.00353 | −0.1382 | −0.2227 to −0.0492 |
| 18C2 SHARP forest | −0.0286 | −0.0598 to +0.0055 | +0.00092 | −0.0384 | −0.1015 to +0.0280 |

These are retrospective comparisons of frozen systems. They do not isolate the effect of AIA or feature count. There was no sealed supplementary comparator or verified constant training-prevalence reference in the reviewed evidence. All 57,562 predictions were present within their separate sealed supports. The 2026 index does not expose the label-boundary-review field, and a wider 2026 eligibility denominator was unavailable.

## Acceptance and artifacts

The accepted analysis plan SHA-256 is `165906e77adf199695d332729edf2c041925b7f920c0147b15b384c9a171fb1d`. The original attempt stopped on an absent optional 2026 metadata field. The revised, separately pinned release reports that field as unavailable. It retains the metric and resampling rules. Analysis, rendering and the independent sklearn headline review all exited 0.

Both PNG figures were visually inspected. The two figures preserve separate cohorts and disclosure lines, show raw and calibrated event frequency against the diagonal, and show total and positive bin support below. Interval bars appear only where the prespecified grouping requirement passes. The vector PDFs were generated from the same plotting code.

Results and actual exits are in `aia_cohort_analysis_20261211_r2/results` under the school local run root. Source and frozen plan are in its sibling `release` directory. Point metrics, annual descriptive rows, coverage and missingness, reliability bins and intervals, ECE sensitivity, and matched differences are saved as separate tables with the provenance seal.

This analysis completes the requested frozen SHARP16+AIA statistical report on available support. GOES experiments, explanations, the remaining controls and manuscript completion retain separate ledger entries.
