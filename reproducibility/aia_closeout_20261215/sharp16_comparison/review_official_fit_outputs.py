"""Independent read-only review of official CPU fits and validation records."""
import csv
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import time
import zipfile

import numpy as np
import torch

ARMS = ('recurrent', 'transformer')
YEARS = ('2013', '2014', '2015')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified(path, expected):
    data = Path(path).read_bytes()
    require(sha(data) == expected, f'changed bytes: {path}')
    return data


def ap(logits, labels):
    require(len(logits) == len(labels) and set(labels) == {0, 1}, 'invalid AP support')
    ordered = sorted(zip(logits, labels), reverse=True)
    require(all(math.isfinite(score) for score, _ in ordered), 'nonfinite validation score')
    tp = seen = 0
    terms = []
    for _, group in __import__('itertools').groupby(ordered, key=lambda v: v[0]):
        values = [label for _, label in group]
        seen += len(values)
        new_tp = sum(values)
        tp += new_tp
        terms.append(new_tp * tp / seen)
    return math.fsum(terms) / sum(labels)


def member(item):
    with zipfile.ZipFile(io.BytesIO(verified(item['path'], item['sha256']))) as z:
        value = z.read(item['member'])
    require(sha(value) == item['member_sha256'], 'input member changed')
    return value


def main(release_path, root, out):
    begin = time.monotonic()
    release_bytes = release_path.read_bytes()
    release = json.loads(release_bytes.decode('utf-8-sig'))
    release_hash = sha(release_bytes)
    for path, hash_value in release['hashes'].items():
        verified(path, hash_value)
    launch = json.loads((release_path.parent / 'official_launcher_actual_exit.json').read_text(
        encoding='utf-8-sig'))
    require(launch['actual_exit'] == 0 and launch['release_sha256'] == release_hash
            and launch['elapsed_seconds'] <= release['fit_cumulative_seconds'],
            'official launcher receipt mismatch')
    summary = json.loads((root / 'eight_fit_exit_summary.json').read_text())
    require(summary == {'status': 'complete', 'fits': 8, 'release_sha256': release_hash},
            'missing or invalid official fit summary')
    total_bytes = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
    require(total_bytes <= release['fit_output_bytes'], 'cumulative output limit exceeded')
    seal_spec = release['inputs']['seal']
    seal_file = Path(seal_spec['path'])
    seal = json.loads(verified(seal_file, seal_spec['sha256']).decode('utf-8-sig'))
    raw = np.load(io.BytesIO(member(release['inputs']['array_zip'])), allow_pickle=False)
    parent = list(csv.DictReader(io.StringIO(
        gzip.decompress(member(release['inputs']['index_zip'])).decode('utf-8-sig'))))
    reserved = {p['region_component_id'] for p in parent
                if p['role'] in ('cycle24_calibration_holdout', 'cycle24_threshold_holdout')}
    members = {}
    for year in YEARS + ('final',):
        filename = year + '.csv'
        rows = list(csv.DictReader(io.StringIO(
            verified(seal_file.parent / filename, seal['files'][filename]).decode('utf-8-sig'))))
        require(len(rows) == len(parent), 'membership row count changed')
        members[year] = {role: [r for r in rows if r['decision'] == role]
                         for role in release['support'][year]}
        for role, support in members[year].items():
            require([len(support), sum(int(x['label']) for x in support)] ==
                    release['support'][year][role], 'class support changed')
            for row in support:
                original = parent[int(row['parent_row'])]
                require((row['case'], row['label'], row['component']) == (
                    original['target_sample_id'], original['label_48h_final'],
                    original['region_component_id']) and original['role'] == 'cycle24_final_refit_pool'
                    and row['component'] not in reserved, 'holdout or original row mismatch')
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    results = {arm: {'development': {}} for arm in ARMS}
    file_hashes = {}
    train_time = 0
    for arm in ARMS:
        grid = []
        for year in YEARS + ('final',):
            job = root / f'{year}_{arm}'
            require(job.is_dir() and sum(p.stat().st_size for p in job.iterdir()) <=
                    release['per_fit_output_bytes'], 'per-fit output cap exceeded')
            actual = json.loads((job / 'actual_exit.json').read_text())
            require(actual['actual_exit'] == 0 and actual['stop_reason'] is None
                    and actual['elapsed_seconds'] <= release['per_fit_seconds'], 'failed actual fit exit')
            train_time += actual['elapsed_seconds']
            receipt = json.loads((job / 'fit_receipt.json').read_text())
            require(receipt['status'] == 'complete', 'fit receipt incomplete')
            ckpt_data = verified(job / 'checkpoint.pt', receipt['checkpoint_sha256'])
            ckpt = torch.load(io.BytesIO(ckpt_data), map_location='cpu', weights_only=True)
            training = members[year]['final_refit' if year == 'final' else 'train']
            train_array = raw[[int(r['parent_row']) for r in training]]
            observed_mean, observed_scale = ckpt['stats']
            np.testing.assert_allclose(observed_mean.numpy(), train_array.mean(axis=(0, 1)),
                                       atol=1e-9, rtol=1e-12)
            np.testing.assert_allclose(observed_scale.numpy(), train_array.std(axis=(0, 1)),
                                       atol=1e-9, rtol=1e-12)
            del train_array
            if year == 'final':
                means = [math.fsum(row[i] for row in grid) / 3 for i in range(9)]
                epoch_count = means.index(max(means)) + 1
                selection = json.loads((job / 'selection.json').read_text())
                require(selection['arm'] == arm and selection['folds'] == list(YEARS)
                        and selection['chosen_epoch'] == epoch_count, 'refit selection mismatch')
                np.testing.assert_allclose(selection['ap'], grid, atol=1e-12, rtol=0)
                require(receipt['ap'] == [], 'refit performed unapproved validation')
                require(not any(job.glob('epoch_*_validation.json')), 'refit output includes validation')
                results[arm]['selected_epoch'] = epoch_count
                results[arm]['mean_development_ap'] = means[epoch_count - 1]
                results[arm]['final_checkpoint_sha256'] = receipt['checkpoint_sha256']
            else:
                epoch_count = 9
                observed = []
                rows = members[year]['validation']
                expected_ids = [r['case'] for r in rows]
                expected_labels = [int(r['label']) for r in rows]
                require(len(list(job.glob('epoch_*_validation.json'))) == 9, 'epoch grid incomplete')
                for epoch in range(1, 10):
                    payload = json.loads((job / f'epoch_{epoch:02d}_validation.json').read_text())
                    require(payload['epoch'] == epoch and payload['ids'] == expected_ids
                            and payload['labels'] == expected_labels, 'validation provenance mismatch')
                    value = ap(payload['logits'], expected_labels)
                    require(abs(value - payload['ap']) <= 1e-12, 'AP disagrees with predictions')
                    observed.append(value)
                np.testing.assert_allclose(receipt['ap'], observed, atol=1e-12, rtol=0)
                # Apply the selection rule to the original pinned AP values after numeric reconciliation.
                grid.append(receipt['ap'])
                results[arm]['development'][year] = {'ap': observed,
                    'checkpoint_sha256': receipt['checkpoint_sha256']}
            require(ckpt['epoch'] == epoch_count + 1 and ckpt['cursor'] == 0
                    and ckpt['updates'] == receipt['updates'] ==
                        epoch_count * math.ceil(len(training) / 128), 'checkpoint progress mismatch')
            expected_binding = ((release_hash, arm, year), arm, year, 'cpu',
                                release['runtime']['torch'], epoch_count)
            require(ckpt['binding'] == expected_binding, 'checkpoint release binding mismatch')
            require(sum(v.numel() for k, v in ckpt['model'].items() if k != 'position')
                    == release['parameters'][arm]
                    and all(torch.isfinite(v).all() for v in ckpt['model'].values()),
                    'checkpoint model size or finite-state failure')
            for state in ckpt['optimizer']['state'].values():
                require(int(state['step']) == ckpt['updates'] and
                        all(torch.isfinite(v).all() for v in state.values()),
                        'optimizer progress or state invalid')
            for f in job.iterdir():
                if f.is_file():
                    file_hashes[str(f.relative_to(root))] = sha(f.read_bytes())
    require(train_time <= release['fit_cumulative_seconds'], 'cumulative fit execution cap exceeded')
    require(time.monotonic() - begin < 600, 'independent review wall exceeded')
    result = {'status': 'independent numerical review passed', 'release_sha256': release_hash,
              'actual_fit_seconds_sum': train_time, 'fit_output_bytes': total_bytes,
              'results': results, 'reviewed_outputs_sha256': file_hashes,
              'calibration_threshold_later_years_run': False}
    out.write_text(json.dumps(result, indent=2), encoding='utf-8')
    require(out.stat().st_size < 16 * 1024 ** 2, 'independent review output cap exceeded')


if __name__ == '__main__':
    main(*map(Path, sys.argv[1:]))
