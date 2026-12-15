"""Independent read-only release reconciliation. Imports no fitting code."""
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile
from collections import Counter


def read(path, sha):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise ValueError(f'pin mismatch: {Path(path).name}')
    return data


def csv_rows(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline='')))


def review(file):
    config = json.loads(file.read_text(encoding='utf-8-sig'))
    for path, sha in config['hashes'].items():
        read(path, sha)
    for key in ('index_zip', 'array_zip'):
        item = config['inputs'][key]
        archive = read(item['path'], item['sha256'])
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            member = z.read(item['member'])
        if hashlib.sha256(member).hexdigest() != item['member_sha256']:
            raise ValueError('official archive member changed')
        if key == 'index_zip':
            parent = csv_rows(gzip.decompress(member))
    by_id = {r['target_sample_id']: r for r in parent}
    if len(by_id) != 55871 or len(parent) != len(by_id):
        raise ValueError('official parent support changed')
    reserved = {r['region_component_id'] for r in parent if r['role'] in (
        'cycle24_calibration_holdout', 'cycle24_threshold_holdout')}
    seal_ref = config['inputs']['seal']
    seal_path = Path(seal_ref['path'])
    seal = json.loads(read(seal_path, seal_ref['sha256']).decode('utf-8-sig'))
    if [seal['worker_exit'], seal['reviewer_exit']] != [0, 0] or len(reserved) != 244:
        raise ValueError('accepted release role evidence changed')
    for split, support in config['support'].items():
        name = split + '.csv'
        rows = csv_rows(read(seal_path.parent / name, seal['files'][name]))
        if len(rows) != len(parent) or {r['case'] for r in rows} != set(by_id):
            raise ValueError('split rows differ from parent')
        found = Counter()
        positives = Counter()
        groups = {k: set() for k in support}
        for row in rows:
            p = by_id[row['case']]
            if p['label_48h_final'] != row['label'] or p['region_component_id'] != row['component']:
                raise ValueError('archived label/component binding changed')
            role = row['decision']
            if role in support:
                if p['role'] != 'cycle24_final_refit_pool' or row['component'] in reserved:
                    raise ValueError('reserved role leakage')
                found[role] += 1
                positives[role] += int(row['label'])
                groups[role].add(row['component'])
        if {r: [found[r], positives[r]] for r in support} != support:
            raise ValueError('counts changed')
        if split != 'final' and groups['train'] & groups['validation']:
            raise ValueError('development region leakage')
    if config['fit_cumulative_seconds'] != 1800 or config['threads'] != 2 or config['device'] != 'cpu':
        raise ValueError('reviewed runtime policy changed')
    if any('diagnostic' in i['path'].lower() or 'cpu_e2e_assessment' in i['path'].lower()
           for i in config['inputs'].values()):
        raise ValueError('diagnostic path in official inputs')
    print(json.dumps({'status': 'read-only release support passed', 'support': config['support'],
                      'reserved_components': len(reserved),
                      'official_payloads': ['accepted raw array', 'accepted index', 'sealed memberships'],
                      'fits_launched': 0}, indent=2))


if __name__ == '__main__':
    review(Path(sys.argv[1]))
