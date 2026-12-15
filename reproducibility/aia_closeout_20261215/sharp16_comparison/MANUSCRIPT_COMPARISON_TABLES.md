# Frozen SHARP16 encoder comparison

| Cohort | Model | AP | ROC AUC | TSS | Brier | Log loss | 10-bin ECE | TN | FP | FN | TP |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary 2021–2025 | GRU | 0.2916 | 0.8954 | 0.6444 | 0.0394 | 0.1387 | 0.0173 | 30,323 | 12,929 | 122 | 2,029 |
| Primary 2021–2025 | Transformer | 0.2857 | 0.8929 | 0.6515 | 0.0380 | 0.1361 | 0.0074 | 31,216 | 12,036 | 151 | 2,000 |
| Supplementary 2026 | GRU | 0.3360 | 0.8158 | 0.4042 | 0.0548 | 0.2475 | 0.0417 | 9,031 | 2,325 | 314 | 489 |
| Supplementary 2026 | Transformer | 0.3916 | 0.8300 | 0.4311 | 0.0536 | 0.2267 | 0.0401 | 8,968 | 2,388 | 288 | 515 |

Primary support is 45,403 cases including 2,151 positives. Supplementary support is 12,159 cases including 803 positives. Confusion counts use separate frozen Cycle 24 thresholds. AP is average precision. ECE uses ten equal-width bins.

| Cohort | Metric | Transformer minus GRU | Region 95% interval | UTC-month 95% interval |
| --- | --- | ---: | --- | --- |
| Primary | AP | −0.0059 | [−0.0382, 0.0307] | [−0.0284, 0.0224] |
| Primary | TSS | 0.0072 | [−0.0080, 0.0190] | [−0.0072, 0.0195] |
| Primary | 10-bin ECE | −0.0099 | [−0.0139, −0.0005] | [−0.0134, −0.0020] |
| Supplementary | AP | 0.0556 | [−0.0122, 0.1027] | Withheld |
| Supplementary | TSS | 0.0268 | [−0.0113, 0.0758] | Withheld |
| Supplementary | Log loss | −0.0208 | [−0.0331, −0.0099] | Withheld |

Paired intervals used 2,000 shared draws. Region components and UTC calendar months are separate dependence analyses. Supplementary month intervals were withheld under the prespecified minimum class-bearing group rule (seven positive months among eight). The complete unrounded tables include all planned metrics, both resampling methods and the support and undefined counts.

Paired evidence did not establish a Transformer advantage in AP or TSS. Primary Transformer AP was lower at the point estimate. At the frozen operating point the Transformer produced 893 fewer primary false alarms and 29 more misses. In 2026 it produced 63 more false alarms and 26 fewer misses. Both models had lower TSS and higher Brier and log loss in 2026. Primary ECE and supplementary log loss favor the Transformer under the supported intervals. Primary Brier favors it under calendar resampling but the region interval includes zero. These metric-specific results do not establish overall superiority.

This single-seed comparison used 51,201 GRU and 68,225 Transformer trainable parameters. The Transformer has 33.25% more parameters. Both arms used identical archived SHARP16 inputs and frozen catalogue labels. Prior later-year inspection, definitive tracking dependencies, unverified upstream contributing-time bounds and incomplete label/follow-up assurance limit the interpretation. The benchmark concerns the selected retrospective support. It supplies no operational or equal-capacity architecture claim.

Figure review: checked both cohort and dependence labels, Transformer-minus-GRU direction, zero lines, and the absence of whiskers when the prespecified support rule withheld intervals. Reliability panels use the same probability and observed-rate axes. Probability-bin support is shown below each cohort, with common nonnegative count scales. Tail bins are sparse and are descriptive. Observed event fractions are based on the frozen catalogue labels.
