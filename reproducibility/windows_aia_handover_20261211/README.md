# AIA Windows evaluation handover

This directory versions the Windows reproducibility sources and compact acceptance evidence for the frozen SHARP16 + AIA evaluation. It covers the candidate-specific CUDA gate and the accepted primary Cycle 25 case support for 2021–2025.

- [Protocols](PROTOCOLS.md) records the preprocessing, GPU, scoring, review and reconciliation rules.
- [Completion ledger](COMPLETION_LEDGER.md) records the current scope of scientific and operational acceptance.
- [Primary reconciliation](receipts/primary_2021_2025_reconciliation.json) binds archived prediction hashes and actual-exit hashes where available, with the digest of the original 45,403-case order.
- [Local artifact hashes and locations](receipts/local_artifact_hashes.json) identify the private storage locations by role and relative package name.
- [Exact source provenance](receipts/exact_source_provenance.json) binds source copies to the accepted workstation bundles. `SHA256SUMS` covers the review tree.

The dataset, per-case predictions and tensor receipts, case manifests, model checkpoint, large archives, native binary and Python environment remain on the school workstation, Seagate or Mac. The locations in the provenance manifest use package-relative names so that each workstation can keep its own storage paths. The linked native candidate is identified by SHA-256, and the Intel assembly source and BSD-3-Clause licence are included for review.

The versions under `controllers/` are exact source copies from the accepted sealed bundles. To operate a local release, retain its original folder layout, release manifest, per-block plans and workload guard. The source mirrors here are useful for diff and hash review. Restore the referenced local artifacts and verify their hashes before any execution.

The historical Linux evaluation archives remain evidence for accepted 2021 and 2025 predictions. Supplementary 2026 is pending and stays separate from the primary reconciliation.
