"""Fit controller primitives. A separately reviewed launcher must admit real fits."""
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import random
import tempfile
import time

import numpy as np
import torch

from matched_models import (BATCH, EPOCHS, SEED, Model, average_precision,
                            choose_epoch, criterion, epoch_order, fit_transform,
                            optimizer, transform)

EXPECTED_TABLES = {'2013', '2014', '2015', 'final'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pinned_bytes(path, expected):
    data = Path(path).read_bytes()
    if digest(data) != expected:
        raise ValueError(f'changed input: {Path(path).name}')
    return data


def read_csv(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True))


def unique_keys(rows, key):
    result = {}
    for row in rows:
        value = row[key]
        if value in result:
            raise ValueError(f'duplicate {key}')
        result[value] = row
    return result


def load_split(raw_bytes, parent_bytes, table_bytes, final_bytes, split):
    """Read already pinned bytes, retaining parent order and audited dispositions."""
    if split not in EXPECTED_TABLES:
        raise ValueError('invalid split')
    parent = read_csv(parent_bytes)
    indexed = unique_keys(parent, 'target_sample_id')
    table = read_csv(table_bytes)
    final = unique_keys(read_csv(final_bytes), 'case')
    unique_keys(table, 'case')
    if len(parent) != len(table) or set(indexed) != set(final):
        raise ValueError('incomplete membership')
    reserved_roles = {'cycle24_calibration_holdout', 'cycle24_threshold_holdout'}
    reserved = {r['region_component_id'] for r in parent if r['role'] in reserved_roles}
    allowed = {'final_refit'} if split == 'final' else {'train', 'validation'}
    raw = np.load(io.BytesIO(raw_bytes), allow_pickle=False)
    if raw.dtype != np.dtype('float64') or raw.shape != (len(parent), 3, 16):
        raise ValueError('raw array contract')
    selections = {role: [] for role in allowed}
    for ordinal, row in enumerate(table):
        p = indexed[row['case']]
        j = int(row['parent_row'])
        if (not 0 <= j < len(parent) or parent[j] is not p or int(row['ordinal']) != ordinal
                or int(p['sharp16_row']) != j or p['label_48h_final'] != row['label']
                or p['region_component_id'] != row['component']
                or row['label'] not in ('0', '1')):
            raise ValueError('membership binding mismatch')
        decision = row['decision']
        if decision in allowed:
            if (p['role'] != 'cycle24_final_refit_pool' or row['component'] in reserved
                    or final[row['case']]['decision'] in ('calibration', 'threshold')):
                raise ValueError('holdout leakage')
            selections[decision].append((j, int(row['label']), row['case'], row['component']))
    if split != 'final':
        a, b = (selections[k] for k in ('train', 'validation'))
        if {row[3] for row in a} & {row[3] for row in b}:
            raise ValueError('train/validation component overlap')
    result = {}
    for role, selected in selections.items():
        indices, labels, ids, _ = zip(*selected)
        if set(labels) != {0, 1}:
            raise ValueError('missing class')
        result[role] = (torch.from_numpy(raw[list(indices)]),
                        torch.tensor(labels, dtype=torch.float32), ids)
    return result


def atomic_write(path, writer):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=path.name + '.', suffix='.partial', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            writer(stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def checkpoint_write(path, state):
    atomic_write(path, lambda stream: torch.save(state, stream))


def checkpoint_read(path, expected_sha256):
    return torch.load(io.BytesIO(pinned_bytes(path, expected_sha256)),
                      map_location='cpu', weights_only=True)


def supported_rng():
    numpy = np.random.get_state()
    return {'python': random.getstate(), 'numpy': (numpy[0], numpy[1].tolist(),
                                                   numpy[2], numpy[3], numpy[4]),
            'cpu': torch.get_rng_state(),
            'cuda': torch.cuda.get_rng_state_all() if torch.cuda.is_initialized() else []}


def restore_rng(state):
    random.setstate(state['python'])
    algorithm, keys, pos, gaussian, cached = state['numpy']
    np.random.set_state((algorithm, np.array(keys, dtype=np.uint32), pos, gaussian, cached))
    torch.set_rng_state(state['cpu'])
    if state['cuda']:
        torch.cuda.set_rng_state_all(state['cuda'])


def seed_fresh():
    random.seed(SEED)
    np.random.seed(SEED)
    torch.manual_seed(SEED)


def scores_for(model, x):
    model.eval()
    with torch.no_grad():
        return torch.cat([model(batch).cpu() for batch in x.split(BATCH)])


def finite_model(model):
    return all(torch.isfinite(p).all() for p in model.parameters())


class Fit:
    def __init__(self, selections, arm, split, binding, device='cpu', refit_scores=None):
        role = 'final_refit' if split == 'final' else 'train'
        expected_roles = {role} if split == 'final' else {role, 'validation'}
        if set(selections) != expected_roles:
            raise ValueError('fit scope differs from sealed roles')
        raw, labels, self.ids = selections[role]
        self.stats = fit_transform(raw)
        self.x, self.y = transform(raw, self.stats).to(device), labels.to(device)
        self.validation = None
        if split != 'final':
            val, y, self.val_ids = selections['validation']
            self.validation = transform(val, self.stats).to(device), y
        self.epochs = choose_epoch(refit_scores) if split == 'final' else EPOCHS
        self.binding = (binding, arm, split, device, str(torch.__version__), self.epochs)
        seed_fresh()
        self.model = Model(arm).to(device)
        self.opt = optimizer(self.model)
        self.loss = criterion(self.y)
        self.epoch, self.cursor, self.updates, self.ap = 1, 0, 0, []
        self.order = epoch_order(len(self.ids), self.epoch)

    def save(self, path):
        checkpoint_write(path, {'binding': self.binding, 'model': self.model.state_dict(),
                                'optimizer': self.opt.state_dict(), 'rng': supported_rng(),
                                'order': self.order, 'epoch': self.epoch, 'cursor': self.cursor,
                                'updates': self.updates, 'ap': self.ap, 'stats': self.stats})

    def restore(self, path, expected_sha256):
        state = checkpoint_read(path, expected_sha256)
        if self.binding != state['binding'] or any(
                not torch.equal(a, b) for a, b in zip(self.stats, state['stats'])):
            raise ValueError('checkpoint binding changed')
        epoch, cursor = state['epoch'], state['cursor']
        batches = (len(self.ids) + BATCH - 1) // BATCH
        if not (1 <= epoch <= self.epochs + 1 and 0 <= cursor < len(self.ids)
                and cursor % BATCH == 0 and (epoch <= self.epochs or cursor == 0)
                and state['updates'] == (epoch - 1) * batches + cursor // BATCH):
            raise ValueError('invalid checkpoint cursor')
        expected_order = epoch_order(len(self.ids), min(epoch, self.epochs))
        if not torch.equal(expected_order, state['order']):
            raise ValueError('checkpoint shuffle mismatch')
        if len(state['ap']) != (epoch - 1 if self.validation is not None else 0):
            raise ValueError('checkpoint AP progress mismatch')
        self.model.load_state_dict(state['model'], strict=True)
        self.opt.load_state_dict(state['optimizer'])
        restore_rng(state['rng'])
        self.order, self.epoch, self.cursor = state['order'], epoch, cursor
        self.updates, self.ap = state['updates'], state['ap']

    def step(self):
        if self.epoch > self.epochs:
            raise ValueError('fit already complete')
        self.model.train()
        indices = self.order[self.cursor:self.cursor + BATCH].to(self.x.device)
        self.opt.zero_grad(set_to_none=True)
        loss = self.loss(self.model(self.x[indices]), self.y[indices])
        if not torch.isfinite(loss):
            raise ValueError('nonfinite loss')
        loss.backward()
        if not all(p.grad is not None and torch.isfinite(p.grad).all()
                   for p in self.model.parameters()):
            raise ValueError('nonfinite or missing gradient')
        self.opt.step()
        if not finite_model(self.model):
            raise ValueError('nonfinite model')
        self.updates += 1
        self.cursor += len(indices)
        if self.cursor == len(self.ids):
            if self.validation is not None:
                x, y = self.validation
                self.ap.append(average_precision(scores_for(self.model, x), y))
            self.epoch += 1
            self.cursor = 0
            if self.epoch <= self.epochs:
                self.order = epoch_order(len(self.ids), self.epoch)


def run_fit(fit, out, wall_seconds, checkpoint_every=25):
    """Single attempt. A caller records actual process exit separately."""
    out = Path(out)
    begin = time.monotonic()
    def stopped():
        return (out / 'STOP').exists() or time.monotonic() - begin >= wall_seconds

    try:
        while fit.epoch <= fit.epochs:
            if stopped():
                raise InterruptedError('STOP or wall limit')
            fit.step()
            if fit.cursor == 0 or fit.updates % checkpoint_every == 0:
                fit.save(out / 'checkpoint.pt')
        if stopped():
            raise InterruptedError('completion limits')
        receipt = {'status': 'complete', 'updates': fit.updates,
                   'ap': fit.ap, 'checkpoint_sha256': digest((out / 'checkpoint.pt').read_bytes())}
    except BaseException as error:
        receipt = {'status': 'failed', 'error': type(error).__name__,
                   'message': str(error), 'updates': fit.updates}
        atomic_write(out / 'fit_receipt.json', lambda f: f.write(json.dumps(receipt).encode()))
        raise
    atomic_write(out / 'fit_receipt.json', lambda f: f.write(json.dumps(receipt).encode()))

def from_sealed_membership(*, arm, split, device, seal_path, seal_sha256,
                           parent_path, parent_sha256, raw_path, raw_sha256,
                           selection_path=None, selection_sha256=None):
    """Bind inputs before opening a fit. File paths point to exact staged members."""
    if split not in EXPECTED_TABLES:
        raise ValueError('invalid split')
    seal_path = Path(seal_path)
    seal = json.loads(pinned_bytes(seal_path, seal_sha256).decode('utf-8-sig'))
    if seal['worker_exit'] != 0 or seal['reviewer_exit'] != 0:
        raise ValueError('membership was not accepted')
    pins = seal['files']
    table = split + '.csv'
    table_bytes = pinned_bytes(seal_path.parent / table, pins[table])
    final_bytes = pinned_bytes(seal_path.parent / 'final.csv', pins['final.csv'])
    selections = load_split(pinned_bytes(raw_path, raw_sha256),
                            pinned_bytes(parent_path, parent_sha256), table_bytes, final_bytes, split)
    score_grid = None
    if split == 'final':
        selection = json.loads(pinned_bytes(selection_path, selection_sha256))
        if (selection['membership_sha256'] != seal_sha256 or selection['arm'] != arm
                or selection['folds'] != ['2013', '2014', '2015']):
            raise ValueError('selection binding changed')
        score_grid = selection['ap']
    elif selection_path is not None or selection_sha256 is not None:
        raise ValueError('development cannot load refit selection')
    binding = (seal_sha256, parent_sha256, raw_sha256, pins[table], selection_sha256)
    return Fit(selections, arm, split, binding, device, score_grid)
