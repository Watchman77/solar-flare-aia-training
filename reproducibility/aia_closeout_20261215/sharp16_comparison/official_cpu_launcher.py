"""Official CPU fit launcher. Requires a separate approval bound to the release."""
from collections import Counter
import gzip
import io
import json
import math
from pathlib import Path
import shutil
import sys
import time
import zipfile

import numpy as np
import torch

from fit_controller_v1 import (Fit, atomic_write, digest, load_split, pinned_bytes,
                               run_fit, scores_for)
from fit_supervisor_v1 import supervise
from matched_models import choose_epoch

FOLDS = ('2013', '2014', '2015')
ARMS = ('recurrent', 'transformer')
JOBS = tuple((a, f) for f in FOLDS for a in ARMS) + tuple((a, 'final') for a in ARMS)
MIB = 1024 ** 2


def verify_approval(approval, release_hash, root):
    if (approval != {'release_sha256': release_hash, 'output': str(root),
                     'scope': 'authorize eight CPU fits only'}):
        raise ValueError('missing or mismatched explicit approval')


def load_bundle(config):
    result = []
    for key, expanded_limit in (('array_zip', 22 * MIB), ('index_zip', 32 * MIB)):
        item = config['inputs'][key]
        path = Path(item['path'])
        if path.stat().st_size > (32 if key == 'array_zip' else 12) * MIB:
            raise ValueError('archive exceeds bound')
        archive = pinned_bytes(path, item['sha256'])
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            member = bundle.getinfo(item['member'])
            if member.file_size > expanded_limit:
                raise ValueError('archive member exceeds bound')
            data = bundle.read(member)
        if digest(data) != item['member_sha256']:
            raise ValueError('archive member changed')
        if key == 'index_zip':
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                data = stream.read(expanded_limit + 1)
            if len(data) > expanded_limit:
                raise ValueError('index exceeds bound')
        result.append(data)
    return result


def seal_files(config, split):
    item = config['inputs']['seal']
    path = Path(item['path'])
    seal = json.loads(pinned_bytes(path, item['sha256']).decode('utf-8-sig'))
    if (seal['worker_exit'], seal['reviewer_exit']) != (0, 0):
        raise ValueError('membership seal lacks acceptance')
    names = split + '.csv', 'final.csv'
    return tuple(pinned_bytes(path.parent / n, seal['files'][n]) for n in names)


def checks(config):
    runtime = config['runtime']
    if (str(torch.__version__) != runtime['torch'] or np.__version__ != runtime['numpy']
            or sys.version != runtime['python'] or
            Path(sys.executable).resolve() != Path(runtime['executable']).resolve()):
        raise ValueError('runtime version changed')
    for path, sha in config['hashes'].items():
        pinned_bytes(path, sha)
    if config['threads'] != 2 or config['device'] != 'cpu':
        raise ValueError('thread or device contract changed')
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)


def write_json(path, payload):
    atomic_write(path, lambda f: f.write(json.dumps(payload, indent=2).encode()))


class AuditedFit(Fit):
    def step(self):
        before = self.epoch
        super().step()
        if before == self.epoch or self.validation is None:
            return
        x, y = self.validation
        logits = scores_for(self.model, x)
        target = self.output / f'epoch_{before:02d}_validation.json'
        write_json(target, {'epoch': before, 'ids': self.val_ids,
                            'labels': y.tolist(), 'logits': logits.tolist(), 'ap': self.ap[-1]})


def selected_grid(root, arm):
    grid = []
    for fold in FOLDS:
        path = root / f'{fold}_{arm}'
        receipt = json.loads((path / 'fit_receipt.json').read_text())
        exit_receipt = json.loads((path / 'actual_exit.json').read_text())
        if receipt['status'] != 'complete' or exit_receipt['actual_exit'] != 0 or exit_receipt['stop_reason']:
            raise ValueError('incomplete development fit')
        pinned_bytes(path / 'checkpoint.pt', receipt['checkpoint_sha256'])
        matches = sorted(path.glob('epoch_*_validation.json'))
        if len(matches) != 9 or len(receipt['ap']) != 9:
            raise ValueError('incomplete validation grid')
        for epoch, path in enumerate(matches, 1):
            payload = json.loads(path.read_text())
            if payload['epoch'] != epoch or payload['ap'] != receipt['ap'][epoch - 1]:
                raise ValueError('epoch AP receipt mismatch')
        grid.append(receipt['ap'])
    choose_epoch(grid)
    return grid


def work(config, arm, split, output, seconds, release_hash):
    if (arm, split) not in JOBS:
        raise ValueError('unauthorised fit job')
    raw, parent = load_bundle(config)
    table, final = seal_files(config, split)
    selected = load_split(raw, parent, table, final, split)
    plan = config['support'][split]
    for role, (_, labels, ids) in selected.items():
        if [len(ids), int(labels.sum())] != plan[role]:
            raise ValueError('accepted class support changed')
    grid = selected_grid(output.parent, arm) if split == 'final' else None
    if grid is not None:
        write_json(output / 'selection.json', {'folds': FOLDS, 'arm': arm, 'ap': grid,
                                                'chosen_epoch': choose_epoch(grid)})
    fit = AuditedFit(selected, arm, split, (release_hash, arm, split), 'cpu', grid)
    fit.output = output
    count = sum(p.numel() for p in fit.model.parameters())
    if count != config['parameters'][arm]:
        raise ValueError('model parameter count changed')
    run_fit(fit, output, seconds)


def launch(config, release, approval_path, root, release_hash):
    verify_approval(json.loads(approval_path.read_text(encoding='utf-8-sig')), release_hash, root)
    if shutil.disk_usage(root.parent).free < config['minimum_free_bytes']:
        raise ValueError('insufficient local space')
    root.mkdir()
    deadline = time.monotonic() + config['fit_cumulative_seconds']
    for arm, split in JOBS:
        if (root / 'STOP').exists():
            raise RuntimeError('release STOP')
        remaining = min(config['per_fit_seconds'], deadline - time.monotonic())
        used = sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
        headroom = min(config['per_fit_output_bytes'], config['fit_output_bytes'] - used - MIB)
        if remaining <= 1 or headroom <= MIB:
            raise RuntimeError('release allowance exhausted')
        output = root / f'{split}_{arm}'
        output.mkdir()
        supervise([sys.executable, '-B', __file__, 'worker', str(release), str(approval_path),
                   str(root), arm, split, str(remaining), release_hash], output, remaining, headroom)
    write_json(root / 'eight_fit_exit_summary.json', {'status': 'complete', 'fits': len(JOBS),
                                                     'release_sha256': release_hash})


def main():
    mode, filename, approval, root_name, *extra = sys.argv[1:]
    release, approval_path, root = Path(filename), Path(approval), Path(root_name)
    data = release.read_bytes()
    release_hash = digest(data)
    config = json.loads(data.decode('utf-8-sig'))
    checks(config)
    if mode == 'launch' and not extra:
        launch(config, release, approval_path, root, release_hash)
    elif mode == 'worker' and len(extra) == 4:
        verify_approval(json.loads(approval_path.read_text(encoding='utf-8-sig')), release_hash, root)
        arm, split, seconds, parent_hash = extra
        if parent_hash != release_hash or not 0 < float(seconds) <= config['per_fit_seconds']:
            raise ValueError('worker bound changed')
        work(config, arm, split, root / f'{split}_{arm}', float(seconds), release_hash)
    else:
        raise ValueError('invalid release invocation')


if __name__ == '__main__':
    main()
