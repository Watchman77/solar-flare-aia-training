"""Separate Cycle 24 calibration and verification phases. No threshold entry point."""
import csv
import io
import json
import math
from pathlib import Path
import sys
import time
import warnings

import numpy as np
import scipy
from scipy.special import expit
import sklearn
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression
import torch

from fit_controller_v1 import digest, pinned_bytes, scores_for, transform
from fit_supervisor_v1 import supervise
from matched_models import Model
from official_cpu_launcher import load_bundle, seal_files

METHOD = dict(C=1e6, max_iter=1000, random_state=20260918, solver='lbfgs',
              tol=1e-4, penalty='l2', fit_intercept=True)
ARMS = ('recurrent', 'transformer')
MIB = 1024 ** 2


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def calibration_rows(config):
    raw, index = load_bundle(config)
    _, final = seal_files(config, 'final')
    parent = list(csv.DictReader(io.StringIO(index.decode('utf-8-sig'))))
    by_id = {r['target_sample_id']: r for r in parent}
    require(len(parent) == len(by_id) == 55871, 'invalid parent support')
    # The sealed final table retains prior holdout order. No other role is scored.
    cal = [r for r in csv.DictReader(io.StringIO(final.decode('utf-8-sig')))
           if r['decision'] == 'calibration']
    ids, labels, ordinals, groups = [], [], [], set()
    for row in cal:
        j = int(row['parent_row'])
        p = by_id[row['case']]
        require(parent[j] is p and int(p['sharp16_row']) == j
                and p['role'] == 'cycle24_calibration_holdout'
                and p['region_component_id'] == row['component']
                and p['label_48h_final'] == row['label']
                and row['label'] in ('0', '1'), 'calibration membership changed')
        ids.append(row['case'])
        labels.append(int(row['label']))
        ordinals.append(j)
        groups.add(row['component'])
    require(len(ids) == len(set(ids)) == 5432 and sum(labels) == 122 and len(groups) == 122,
            'calibration support changed')
    array = np.load(io.BytesIO(raw), allow_pickle=False)
    require(array.shape == (55871, 3, 16) and array.dtype == np.float64, 'raw array changed')
    return ids, np.array(labels), torch.from_numpy(array[ordinals])


def logits(config, arm, values, batch_size):
    spec = config['checkpoints'][arm]
    data = pinned_bytes(spec['path'], spec['sha256'])
    state = torch.load(io.BytesIO(data), weights_only=True, map_location='cpu')
    expected = ((config['fit_release_sha256'], arm, 'final'), arm, 'final', 'cpu',
                config['runtime']['torch'], 1)
    require(state['binding'] == expected and state['epoch'] == 2
            and state['cursor'] == 0 and state['updates'] == 352, 'final checkpoint binding changed')
    model = Model(arm).eval()
    model.load_state_dict(state['model'], strict=True)
    count = sum(p.numel() for p in model.parameters())
    require(count == config['parameters'][arm], 'model parameter count changed')
    stats = state['stats']
    require(all(t.shape == (16,) and t.dtype == torch.float64 and torch.isfinite(t).all()
                for t in stats) and bool((stats[1] > 0).all()), 'invalid frozen transform')
    x = transform(values, stats)
    if batch_size == 128:
        output = scores_for(model, x)
    else:
        with torch.inference_mode():
            output = torch.cat([model(batch) for batch in x.split(batch_size)])
    require(bool(torch.isfinite(output).all())
            and all(torch.equal(p, state['model'][k]) for k, p in model.state_dict().items()),
            'model changed or logits nonfinite')
    return output.numpy().astype(np.float64)


def fit_platt(x, y):
    require(np.isfinite(x).all() and set(y.tolist()) == {0, 1}, 'invalid calibration support')
    with warnings.catch_warnings():
        warnings.simplefilter('error', ConvergenceWarning)
        fit = LogisticRegression(**METHOD).fit(x.reshape(-1, 1), y)
    require(fit.classes_.tolist() == [0, 1] and int(fit.n_iter_[0]) < METHOD['max_iter'],
            'unexpected or incomplete calibration fit')
    a, b = float(fit.coef_[0, 0]), float(fit.intercept_[0])
    require(math.isfinite(a) and math.isfinite(b), 'nonfinite Platt parameters')
    return a, b, int(fit.n_iter_[0])


def verify_score_equations(x, y, a, b):
    # The independently derived L2 logistic objective leaves the intercept unpenalized.
    z = a*x+b
    p = expit(z)
    residual = p-y
    grad = np.array([np.dot(x, residual) + a/METHOD['C'], residual.sum()]) / len(x)
    objective = np.mean(np.logaddexp(0, z)-y*z) + a*a/(2*METHOD['C']*len(x))
    require(np.isfinite(objective) and np.max(np.abs(grad)) <= 1.2e-4,
            'calibration optimizer stationarity failed')
    return p, float(objective), float(np.max(np.abs(grad)))


def worker(config, out):
    ids, y, x = calibration_rows(config)
    for arm in ARMS:
        z = logits(config, arm, x, 128)
        a, b, iterations = fit_platt(z, y)
        p, objective, _ = verify_score_equations(z, y, a, b)
        result = dict(arm=arm, method=METHOD, checkpoint_sha256=config['checkpoints'][arm]['sha256'],
                      ids=ids, labels=y.tolist(), logits=z.tolist(), probabilities=p.tolist(),
                      coefficient=a, intercept=b, iterations=iterations, objective=objective)
        (out / (arm + '.json')).write_text(json.dumps(result), encoding='utf-8')
    (out/'fit_receipt.json').write_text(json.dumps({'status':'complete','cases':len(ids),
                                                    'positives':int(y.sum())}))


def review(config, out):
    # Independently reload both checkpoints and score with different CPU batches.
    ids, y, x = calibration_rows(config)
    reviewed = {}
    for arm in ARMS:
        path = out.parent / 'worker' / (arm + '.json')
        item = load_json(path)
        require(item['ids'] == ids and item['labels'] == y.tolist()
                and item['method'] == METHOD and item['arm'] == arm
                and item['checkpoint_sha256'] == config['checkpoints'][arm]['sha256'],
                'worker bindings mismatch')
        z = np.asarray(item['logits'], dtype=np.float64)
        replay = logits(config, arm, x, 64)
        np.testing.assert_allclose(replay, z, atol=1e-6, rtol=1e-5)
        a, b = item['coefficient'], item['intercept']
        p, objective, grad = verify_score_equations(z, y, a, b)
        np.testing.assert_allclose(p, item['probabilities'], atol=1e-12, rtol=0)
        require(abs(objective-item['objective']) <= 1e-12, 'objective mismatch')
        a2, b2, _ = fit_platt(z, y)
        np.testing.assert_allclose([a,b], [a2,b2], atol=1e-10, rtol=1e-10)
        reviewed[arm] = dict(worker_file_sha256=digest(path.read_bytes()), grad_max=grad,
                             replay_logit_max_error=float(np.max(np.abs(replay-z))))
    (out/'fit_receipt.json').write_text(json.dumps({'status':'complete','arms':reviewed}))


def main():
    mode, release, approval, root_value = sys.argv[1:]
    release, root = Path(release), Path(root_value)
    data = release.read_bytes()
    config = json.loads(data.decode('utf-8-sig'))
    require(load_json(approval) == {'release_sha256': digest(data), 'output': str(root),
                                    'scope': 'Cycle24 calibration only'}, 'approval missing or changed')
    for p, h in config['hashes'].items():
        pinned_bytes(p,h)
    require((sys.version, str(torch.__version__), np.__version__, sklearn.__version__, scipy.__version__)
            == tuple(config['runtime'][k] for k in ('python','torch','numpy','sklearn','scipy')),
            'runtime changed')
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    if mode == 'launch':
        root.mkdir()
        started = time.monotonic()
        for phase, cap in (('worker',5*MIB),('review',2*MIB)):
            path = root/phase
            path.mkdir()
            remaining = min(90,180-(time.monotonic()-started))
            require(remaining > 0 and not (root/'STOP').exists(), 'calibration release stopped')
            supervise([sys.executable,'-B',__file__,phase,str(release),approval,str(root)],path,remaining,cap)
    elif mode == 'worker':
        worker(config, root/'worker')
    elif mode == 'review':
        review(config, root/'review')
    else:
        raise ValueError('unknown calibration mode')


if __name__ == '__main__':
    main()
