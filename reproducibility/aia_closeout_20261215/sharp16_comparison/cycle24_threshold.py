"""Reserved Cycle24 threshold release. No calibration or evaluation entry point."""
import csv
import io
import json
from pathlib import Path
import sys
import time

import torch
import numpy as np
import scipy
import sklearn
from scipy.special import expit
from sklearn.metrics import roc_curve

from cycle24_calibrate import ARMS, load_bundle, load_json, logits, require, seal_files
from fit_controller_v1 import digest, pinned_bytes
from fit_supervisor_v1 import supervise

MIB = 1024**2


def threshold_rows(config):
    raw, index = load_bundle(config)
    _, final = seal_files(config, 'final')
    parent = list(csv.DictReader(io.StringIO(index.decode('utf-8-sig'))))
    require(len(parent) == 55871 and len({r['target_sample_id'] for r in parent}) == 55871,
            'invalid threshold parent')
    selected = [r for r in csv.DictReader(io.StringIO(final.decode('utf-8-sig')))
                if r['decision'] == 'threshold']
    ids, labels, ordinals, groups = [], [], [], set()
    for row in selected:
        j = int(row['parent_row'])
        p = parent[j]
        require(p['role'] == 'cycle24_threshold_holdout' and p['target_sample_id'] == row['case']
                and int(p['sharp16_row']) == j and p['region_component_id'] == row['component']
                and p['label_48h_final'] == row['label'] and row['label'] in ('0','1'),
                'threshold membership mismatch')
        ids.append(row['case'])
        labels.append(int(row['label']))
        ordinals.append(j)
        groups.add(row['component'])
    require(len(ids) == len(set(ids)) == 5444 and sum(labels) == 173 and len(groups) == 122,
            'invalid threshold support')
    array = np.load(io.BytesIO(raw), allow_pickle=False)
    require(array.dtype == np.float64 and array.shape == (55871,3,16), 'array contract changed')
    return ids, np.array(labels), torch.from_numpy(array[ordinals])


def candidates(y, p, independent):
    require(set(y.tolist()) == {0,1} and np.isfinite(p).all(), 'invalid threshold inputs')
    if not independent:
        fpr, tpr, thresholds = roc_curve(y, p, pos_label=1, drop_intermediate=True)
        mask = np.isfinite(thresholds)
        return thresholds[mask], (tpr-fpr)[mask]
    idx = np.argsort(-p, kind='stable')
    scores, labels = p[idx], y[idx]
    ends = np.r_[np.flatnonzero(scores[1:] != scores[:-1]), len(p)-1]
    tp = np.cumsum(labels)[ends]
    fp = ends+1-tp
    if len(tp) > 2:
        keep = np.r_[True, np.logical_or(np.diff(tp, n=2), np.diff(fp, n=2)), True]
        tp, fp, ends = tp[keep], fp[keep], ends[keep]
    return scores[ends], tp/(y==1).sum() - fp/(y==0).sum()


def select(y, p, independent=False):
    thresholds, scores = candidates(y,p,independent)
    at = int(np.argmax(scores))
    value = float(thresholds[at])
    decisions = p >= value
    confusion = {f'{key}': int(np.count_nonzero((y == label) & (decisions == chosen)))
                 for key,label,chosen in (('tn',0,0),('fp',0,1),('fn',1,0),('tp',1,1))}
    return dict(threshold=value, tss=float(scores[at]), finite_grid_size=len(thresholds),
                finite_grid_index=at, confusion=confusion, decisions=decisions.tolist())


def phase(config, root, verify):
    seal_path = config['calibration_seal']
    seal = json.loads(pinned_bytes(seal_path['path'],seal_path['sha256']).decode('utf-8-sig'))
    require(seal['status'] == 'accepted calibrated refits; thresholds pending'
            and all(seal[key] == 0 for key in ('launcher_actual_exit','worker_actual_exit','review_actual_exit')),
            'calibration not accepted')
    ids,y,x = threshold_rows(config)
    evidence={}
    for arm in ARMS:
        cal=seal['arms'][arm]
        require(cal['checkpoint_sha256'] == config['checkpoints'][arm]['sha256'], 'calibration refit changed')
        z=logits(config,arm,x,64 if verify else 128)
        a,b=cal['coefficient'],cal['intercept']
        p=expit(a*z+b)
        path=root/'worker'/(arm+'.json')
        if verify:
            previous=load_json(path)
            require(previous['ids']==ids and previous['labels']==y.tolist()
                    and previous['checkpoint_sha256']==cal['checkpoint_sha256']
                    and previous['coefficient']==a and previous['intercept']==b, 'threshold binding mismatch')
            saved=np.asarray(previous['logits'], dtype=np.float64)
            np.testing.assert_allclose(z,saved,atol=1e-6,rtol=1e-5)
            worker_probs=np.asarray(previous['probabilities'],dtype=np.float64)
            np.testing.assert_allclose(expit(a*saved+b),worker_probs,atol=1e-12,rtol=0)
            independent=select(y,worker_probs,True)
            require(independent==previous['selection'], 'threshold choice, TSS or confusion mismatch')
            grid1,tss1=candidates(y,worker_probs,False)
            grid2,tss2=candidates(y,worker_probs,True)
            require(np.array_equal(grid1,grid2) and np.array_equal(tss1,tss2),'ROC grid discrepancy')
            evidence[arm]={'worker_output_sha256':digest(path.read_bytes()),
                           'threshold':independent['threshold'],'confusion':independent['confusion'],
                           'replay_logit_max_error':float(np.max(np.abs(z-saved)))}
        else:
            path.write_text(json.dumps({'ids':ids,'labels':y.tolist(),'logits':z.tolist(),
                'probabilities':p.tolist(),'checkpoint_sha256':cal['checkpoint_sha256'],
                'coefficient':a,'intercept':b,'selection':select(y,p)}))
    out=root/('review' if verify else 'worker')/'fit_receipt.json'
    out.write_text(json.dumps({'status':'complete','cases':len(ids),'positives':int(y.sum()),
                               'evidence':evidence}))


def main():
    mode,release,approval,root_value=sys.argv[1:]
    root=Path(root_value)
    data=Path(release).read_bytes()
    config=json.loads(data.decode('utf-8-sig'))
    require(load_json(approval)=={'release_sha256':digest(data),'output':str(root),
                                  'scope':'Cycle24 threshold selection only'}, 'approval missing or changed')
    for path,h in config['hashes'].items():
        pinned_bytes(path,h)
    require((sys.version,str(torch.__version__),np.__version__,sklearn.__version__,scipy.__version__)
            ==tuple(config['runtime'][k] for k in ('python','torch','numpy','sklearn','scipy')),
            'runtime changed')
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    if mode=='launch':
        root.mkdir()
        begin=time.monotonic()
        for stage,cap in (('worker',5*MIB),('review',2*MIB)):
            path=root/stage
            path.mkdir()
            remaining=min(90,180-(time.monotonic()-begin))
            require(remaining>0 and not (root/'STOP').exists(),'threshold release stopped')
            supervise([sys.executable,'-B',__file__,stage,release,approval,str(root)],path,remaining,cap)
    elif mode in ('worker','review'):
        phase(config,root,mode=='review')
    else:
        raise ValueError('unknown threshold mode')


if __name__=='__main__':
    main()
