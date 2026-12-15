"""Reconcile accepted primary predictions without running a model."""

import csv
import gzip
import hashlib
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

COUNTS = {2021: 4575, 2022: 9009, 2023: 11188, 2024: 11373, 2025: 9258}
INDEX_SHA = "69aa3296579152cf6abefe5ed8109030665333f205364b5ce370a63c31c93e43"
ZIP_SHA = "a15bcc31758434389f60623c55f6c78925a2af84733b2be147121067870f5a2e"
SEAL_PINS = {
    2022: "7d9727defb6c999b097b1185bfc31bc3af03334ebc7c33fc26801993242402c6",
    2023: "f5f718767ee7f064661380068e31a47a558366ce1f1efafe75635b7679cb4510",
    2024: "f355862408db490d3df241d67607b2000ec985c9cb205d28e1b36c4e68bc7e15",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def archive_rows(archive, year):
    prefix = f"accepted_archive_{year}/"
    acceptance = json.loads(archive.read(prefix + "accepted.json"))
    require(digest(archive.read(prefix + "manifest.json")) == acceptance["manifest_sha256"],
            f"Archived {year} manifest changed")
    container = archive.read(prefix + "evidence.tar.gz")
    require(digest(container) == acceptance["archive_sha256"], f"Archived {year} container changed")
    name = f"execution/predictions_{year}.csv.gz"
    with tarfile.open(fileobj=io.BytesIO(container), mode="r:gz") as tar:
        members = [entry for entry in tar.getmembers() if entry.name == name and entry.isfile()]
        require(len(members) == 1, f"Ambiguous archived prediction member: {year}")
        with tar.extractfile(members[0]) as stream:
            compressed = stream.read()
    require(digest(compressed) == acceptance["prediction_sha256"], f"Archived {year} predictions changed")
    with io.StringIO(gzip.decompress(compressed).decode("utf-8"), newline="") as stream:
        rows = list(csv.DictReader(stream))
    # Historical CSVs label the identity differently from the Windows JSONL.
    for row in rows:
        row["id"] = row["target_sample_id"]
    return rows, {
        "source": f"accepted evaluation archive/{prefix}{name}",
        "predictions_sha256": digest(compressed),
        "manifest_sha256": acceptance["manifest_sha256"],
        "archive_sha256": acceptance["archive_sha256"],
        "historical_actual_exit_gap_preserved": True,
    }


def sealed_rows(run_root, year):
    folder = run_root / (f"aia_{year}_v5_continuation_results_20261211" if year == 2022
                         else f"aia_{year}_v5_results_20261211")
    seal_path = (run_root / "aia_2022_completion_seal.json" if year == 2022
                 else folder / f"{year}_completion_seal.json")
    require(sha(seal_path) == SEAL_PINS[year], f"{year} year seal changed")
    seal = read(seal_path)
    require(seal["cases"] == COUNTS[year] and seal["duplicates"] == seal["omissions"] == 0,
            f"{year} seal is inconsistent")
    reconciliation = folder / f"{year}_reconciliation.json"
    require(sha(reconciliation) == seal["reconciliation_sha256"], f"{year} reconciliation changed")
    record = read(reconciliation)
    seals = seal["blocks_evidence"] if year == 2022 else seal["evidence"]
    require(len(record["blocks"]) == len(seals) == seal["blocks"], f"{year} block count changed")
    rows, compact = [], []
    for entry, evidence in zip(record["blocks"], seals, strict=True):
        require(entry["block"] == evidence["block"], f"{year} block order changed")
        scored, review = Path(entry["path"]), Path(entry["review_path"])
        require(scored.resolve().is_relative_to(run_root) and review.resolve().is_relative_to(run_root),
                f"{year} receipt points outside the local run root")
        payload = scored / "cases.partial.jsonl"
        require(sha(payload) == entry["predictions_sha256"] == evidence["predictions_sha256"],
                f"Changed scored payload: {entry['block']}")
        require(sha(review) == entry["review_sha256"], f"Changed independent review: {entry['block']}")
        report = read(review)
        require(report["cases"] == entry["cases"] and report["prediction_payload_sha256"] == sha(payload),
                f"Independent review does not bind payload: {entry['block']}")
        score_exit = scored / "actual_exit.json"
        review_exit = next((p for p in (review.parent / "review_actual_exit.json",
                          review.parent / "independent_review_actual_exit.json") if p.is_file()), None)
        score_key, review_key = (("scoring_exit_sha256", "review_exit_sha256") if year == 2022 else
                                 ("score_actual_exit_sha256", "review_actual_exit_sha256"))
        require(review_exit is not None and sha(score_exit) == evidence[score_key]
                and sha(review_exit) == evidence[review_key], f"Changed exits: {entry['block']}")
        require(read(score_exit)["actual_process_exit"] == read(review_exit)["actual_process_exit"] == 0,
                f"Unaccepted exit: {entry['block']}")
        with payload.open(encoding="utf-8") as stream:
            block = [json.loads(line) for line in stream]
        require(len(block) == entry["cases"], f"Payload count changed: {entry['block']}")
        rows.extend(block)
        compact.append({"block": entry["block"], "cases": len(block), "predictions_sha256": sha(payload),
                        "scoring_exit_sha256": sha(score_exit), "review_exit_sha256": sha(review_exit),
                        "independent_review_sha256": sha(review)})
    require([row["id"] for row in rows] == record["ordered_ids"], f"{year} sealed case order changed")
    return rows, {"source": f"school workstation accepted {year} block archives",
                  "year_seal_sha256": sha(seal_path), "reconciliation_sha256": sha(reconciliation),
                  "blocks": compact}


def main(index, archive_path, run_root, output):
    require(sha(index) == INDEX_SHA, "Frozen primary index changed")
    require(sha(archive_path) == ZIP_SHA, "Historical source ZIP changed")
    with gzip.open(index, "rt", encoding="utf-8", newline="") as stream:
        frozen = list(csv.DictReader(stream))
    require(len(frozen) == 45403, "Unexpected frozen primary support")
    accepted = set()
    sources = {}
    with zipfile.ZipFile(archive_path) as archive:
        for year, count in COUNTS.items():
            rows, receipt = (archive_rows(archive, year) if year in (2021, 2025) else sealed_rows(run_root, year))
            expected = [row for row in frozen if int(row["stored_year"]) == year]
            require(len(rows) == len(expected) == count, f"{year} case count changed")
            for prediction, source in zip(rows, expected, strict=True):
                ident = source["target_sample_id"]
                require(prediction["id"] == ident and ident not in accepted
                        and int(prediction["stored_year"]) == year
                        and int(prediction["sharp16_row"]) == int(source["sharp16_row"])
                        and int(prediction["y_true"]) == int(source["label_48h_final"]),
                        f"{year} case position, label or SHARP row mismatch: {ident}")
                accepted.add(ident)
            sources[str(year)] = receipt | {"cases": count, "year_order_verified": True}
    ordered = [row["target_sample_id"] for row in frozen]
    require(len(accepted) == len(set(ordered)) == 45403 and accepted == set(ordered),
            "Primary union has duplicate or missing cases")
    ordered_digest = digest("".join(f"{ident}\n" for ident in ordered).encode())
    receipt = {"status": "reconciled_primary_case_support", "scope": "primary_cycle25, 2021–2025",
               "cases": len(ordered), "duplicates": 0, "omissions": 0,
               "within_year_order_matches_frozen_index": True, "published_order": "frozen primary index order",
               "ordered_case_ids_sha256": ordered_digest,
               "ordered_case_ids_encoding": "UTF-8, LF-terminated, one ID per line",
               "frozen_index_sha256": INDEX_SHA, "historical_source_zip_sha256": ZIP_SHA, "years": sources,
               "inference_ran": False, "performance_metrics_computed": False, "supplementary_2026": "pending and excluded"}
    with output.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
        stream.write("\n")
    print(f"Reconciled {len(ordered):,} primary cases. Ordered ID SHA-256: {ordered_digest}")


if __name__ == "__main__":
    main(*(Path(value).resolve() for value in sys.argv[1:]))
