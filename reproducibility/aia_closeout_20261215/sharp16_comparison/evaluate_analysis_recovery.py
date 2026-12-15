"""Frozen SHARP16 CPU scorer, paired analysis and independent output replay."""
import csv
from datetime import datetime, timedelta, timezone
import gzip
import io
import json
import re
from pathlib import Path
import sys
import time

import numpy as np
from scipy.special import expit
import sklearn
from sklearn.metrics import average_precision_score, brier_score_loss, confusion_matrix, log_loss, roc_auc_score
import torch

from aia_cohort_statistics import Statistic, group_codes, interval
from fit_controller_v1 import digest, pinned_bytes, transform
from fit_supervisor_v1 import supervise
from matched_models import Model

ARMS=('recurrent','transformer')
SCOPES=('primary_cycle25','supplementary_2026')
METRICS=('average_precision','tss','roc_auc','brier','log_loss','ece_10')
FIELDS=('target_sample_id','stored_year','region_component_id','issue_utc','label_48h_final')
COLUMNS=('logit','raw_probability','probability','decision')
MIB=1024**2


def require(ok,message):
    if not ok:
        raise ValueError(message)


def dump(path,data):
    def clean(v):
        if isinstance(v,dict):
            return {k:clean(x) for k,x in v.items()}
        if isinstance(v,(tuple,list)):
            return [clean(x) for x in v]
        if isinstance(v,np.generic):
            return clean(v.item())
        return None if isinstance(v,float) and not np.isfinite(v) else v
    path.write_text(json.dumps(clean(data),indent=2,allow_nan=False),encoding='utf-8')


def index_for(spec):
    data=pinned_bytes(spec['index'],spec['index_sha256'])
    rows=list(csv.DictReader(io.StringIO(gzip.decompress(data).decode('utf-8-sig'))))
    support={}
    for i,r in enumerate(rows):
        require(int(r['sharp16_row'])==i and r['label_48h_final'] in ('0','1')
                and r['role']==spec['role'] and r['region_component_id'] and r['target_sample_id'],
                'cohort row binding')
        utc=datetime.fromisoformat(r['issue_utc'].replace('Z','+00:00'))
        # The pinned supplementary issue_utc representation omits the UTC suffix.
        # Verify it against the archived native TAI field before using calendar groups.
        require(utc.utcoffset() is None or utc.utcoffset().total_seconds()==0,'non-UTC issue time')
        native=datetime.strptime(r['issue_raw_TAI'],'%Y.%m.%d_%H:%M:%S_TAI')
        require(native-utc.replace(tzinfo=None)==timedelta(seconds=37)
                and native.year==int(r['stored_year']),'archived clock or stored native year mismatch')
        counts=support.setdefault(r['stored_year'],[0,0])
        counts[0]+=1
        counts[1]+=int(r['label_48h_final'])
    require(support==spec['year_support'] and len({r['target_sample_id'] for r in rows})==len(rows),
            'cohort counts or identity changed')
    return rows


def array_for(spec,n):
    raw=np.load(io.BytesIO(pinned_bytes(spec['array'],spec['array_sha256'])),allow_pickle=False)
    require(raw.shape==(n,3,16) and raw.dtype==np.float64 and np.isfinite(raw).all(),'array contract')
    return raw


def predict(arm,pipeline,raw,batch):
    ck=torch.load(io.BytesIO(pinned_bytes(pipeline['checkpoint'],pipeline['checkpoint_sha256'])),
                  weights_only=True,map_location='cpu')
    require(ck['binding'][1:]==(arm,'final','cpu','2.8.0+cu128',1)
            and ck['epoch']==2 and ck['cursor']==0 and ck['updates']==352,'checkpoint contract')
    model=Model(arm).eval()
    model.load_state_dict(ck['model'],strict=True)
    mean,scale=ck['stats']
    require(mean.shape==scale.shape==(16,) and torch.isfinite(mean).all()
            and torch.isfinite(scale).all() and (scale>0).all(),'frozen transform invalid')
    chunks=[]
    with torch.inference_mode():
        for offset in range(0,len(raw),batch):
            x=transform(torch.from_numpy(raw[offset:offset+batch]),ck['stats'])
            chunks.append(model(x).numpy().astype(np.float64))
    z=np.concatenate(chunks)
    require(np.isfinite(z).all() and all(torch.equal(v,ck['model'][k]) for k,v in model.state_dict().items()),
            'nonfinite logits or model mutation')
    p=expit(pipeline['coefficient']*z+pipeline['intercept'])
    threshold=pipeline['threshold']
    require(np.isfinite(p).all() and 0<threshold<1,'invalid frozen outputs')
    return z,expit(z),p,p>=threshold


def score(cfg,seal,root):
    hashes={}
    for scope in SCOPES:
        rows=index_for(cfg['cohorts'][scope])
        raw=array_for(cfg['cohorts'][scope],len(rows))
        both={a:predict(a,seal['arms'][a],raw,128) for a in ARMS}
        path=root/(scope+'.csv')
        with path.open('x',newline='',encoding='utf-8') as f:
            writer=csv.writer(f)
            writer.writerow((*FIELDS,*(f'{a}_{k}' for a in ARMS for k in COLUMNS)))
            for i,row in enumerate(rows):
                writer.writerow([row[k] for k in FIELDS]+
                    [int(v[i]) if k==3 else float(v[i]) for a in ARMS for k,v in enumerate(both[a])])
        hashes[scope]=digest(path.read_bytes())
    dump(root/'fit_receipt.json',{'status':'complete','predictions':hashes})


def read_scores(cfg,seal,scope,root):
    index=index_for(cfg['cohorts'][scope])
    source=Path(cfg['saved_score_path'])
    receipt=json.loads((source/'fit_receipt.json').read_text())
    blob=pinned_bytes(source/(scope+'.csv'),receipt['predictions'][scope])
    records=list(csv.DictReader(io.StringIO(blob.decode('utf-8'))))
    require(len(records)==len(index) and all(all(r[k]==p[k] for k in FIELDS)
                 for r,p in zip(index,records)),'prediction order mismatch')
    y=np.array([int(r['label_48h_final']) for r in index])
    arrays={}
    for a in ARMS:
        z,raw,p,d=(np.array([float(r[f'{a}_{k}']) for r in records]) for k in COLUMNS)
        model=seal['arms'][a]
        np.testing.assert_array_equal(expit(z),raw)
        np.testing.assert_array_equal(expit(model['coefficient']*z+model['intercept']),p)
        np.testing.assert_array_equal(p>=model['threshold'],d)
        arrays[a]=(z,raw,p,d.astype(int))
    return index,y,arrays


def utc_issue(value):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?', value):
        raise ValueError('invalid issue timestamp')
    value = value[:-1] + '+00:00' if value.endswith('Z') else value
    time = datetime.fromisoformat(value)
    # The reviewed supplementary index stores UTC without a zone suffix.
    if time.tzinfo is None:
        time = time.replace(tzinfo=timezone.utc)
    return time.astimezone(timezone.utc)


def utc_group_index(index, method):
    if method == 'region_component':
        return index
    return [dict(row, issue_utc=utc_issue(row['issue_utc']).isoformat()) for row in index]

def paired(index,y,stats,method):
    groups,codes,partitions=group_codes(utc_group_index(index,method),method)
    pos,neg=(len(set(codes[y==label])) for label in (1,0))
    rng=np.random.default_rng(20260914)
    repeats=2000
    values={a:{m:[] for m in METRICS} for a in (*ARMS,'transformer_minus_recurrent')}
    for _ in range(repeats):
        w=np.zeros(len(groups))
        for part in partitions:
            w[part]=np.bincount(rng.integers(0,len(part),size=len(part)),minlength=len(part))
        by_arm={a:stats[a].get(w[codes]) for a in ARMS}
        for m in METRICS:
            a,b=(by_arm[arm][m] for arm in ARMS)
            values['recurrent'][m].append(a)
            values['transformer'][m].append(b)
            values['transformer_minus_recurrent'][m].append(b-a)
    return dict(groups=len(groups),positive_groups=pos,negative_groups=neg,seed=20260914,
                intervals={a:{m:interval(v,min(pos,neg)>=10,repeats) for m,v in mv.items()}
                           for a,mv in values.items()})


def analyze(cfg,seal,root):
    for scope in SCOPES:
        index,y,arrays=read_scores(cfg,seal,scope,root)
        stats={a:Statistic(y,arrays[a][2],arrays[a][3]) for a in ARMS}
        points={a:stats[a].get(np.ones(len(y))) for a in ARMS}
        delta={m:points['transformer'][m]-points['recurrent'][m] for m in METRICS}
        years=np.array([r['stored_year'] for r in index])
        annual={str(yr):{a:Statistic(y[years==yr],arrays[a][2][years==yr],arrays[a][3][years==yr]
                                   ).get(np.ones((years==yr).sum())) for a in ARMS}
                for yr in sorted(set(years))}
        reliability={}
        for a in ARMS:
            n,npos,sum_p=stats[a].reliability(np.ones(len(y)))
            reliability[a]=[dict(bin=i,n=int(n[i]),positives=int(npos[i]),
                                 mean_probability=sum_p[i]/n[i] if n[i] else None) for i in range(10)]
        raw={a:{'brier':brier_score_loss(y,arrays[a][1]),
                'log_loss':log_loss(y,arrays[a][1],labels=[0,1])} for a in ARMS}
        result=dict(point=points,raw_probability_quality=raw,paired_difference=delta,
                    annual=annual,reliability=reliability,
                    uncertainty={m:paired(index,y,stats,m) for m in ('region_component','calendar_month')})
        dump(root/'analysis'/(scope+'.json'),result)
    dump(root/'analysis'/'fit_receipt.json',{'status':'complete'})


def review(cfg,seal,root):
    outputs={}
    for scope in SCOPES:
        index,y,arrays=read_scores(cfg,seal,scope,root)
        raw=array_for(cfg['cohorts'][scope],len(y))
        path=root/'analysis'/(scope+'.json')
        result=json.loads(path.read_text())
        errors={}
        independent={}
        for a in ARMS:
            z,_,p,dec=arrays[a]
            replay=predict(a,seal['arms'][a],raw,64)
            np.testing.assert_allclose(replay[0],z,rtol=1e-5,atol=1e-6)
            np.testing.assert_array_equal(replay[3],dec)
            errors[a]=float(np.max(np.abs(replay[0]-z)))
            tn,fp,fn,tp=confusion_matrix(y,dec,labels=[0,1]).ravel()
            values=dict(tn=tn,fp=fp,fn=fn,tp=tp,average_precision=average_precision_score(y,p),
                        roc_auc=roc_auc_score(y,p),brier=brier_score_loss(y,p),
                        log_loss=log_loss(y,p,labels=[0,1]),tss=tp/(tp+fn)-fp/(fp+tn))
            for m,value in values.items():
                np.testing.assert_allclose(result['point'][a][m],value,atol=1e-12,rtol=0)
            independent[a]=values
        for m in ('average_precision','tss','roc_auc','brier','log_loss'):
            np.testing.assert_allclose(result['paired_difference'][m],
                independent['transformer'][m]-independent['recurrent'][m],atol=1e-12,rtol=0)
        for method in ('region_component','calendar_month'):
            group=np.array([r['region_component_id'] if method=='region_component' else utc_issue(r['issue_utc']).strftime('%Y-%m')
                            for r in index])
            u=result['uncertainty'][method]
            require((u['groups'],u['positive_groups'],u['negative_groups'],u['seed'])==
                    (len(set(group)),len(set(group[y==1])),len(set(group[y==0])),20260914),
                    'interval support mismatch')
            for a in (*ARMS,'transformer_minus_recurrent'):
                for item in u['intervals'][a].values():
                    require(item['attempted']==2000 and item['valid']+item['undefined']==2000,
                            'interval accounting mismatch')
                    if min(u['positive_groups'],u['negative_groups'])<10 or item['valid']<1800:
                        require(item['ci_low'] is None and item['ci_high'] is None,'interval should be withheld')
                    else:
                        require(item['ci_low']<=item['ci_high'],'invalid reported interval')
        outputs[scope]=dict(analysis_sha256=digest(path.read_bytes()),logit_max_error=errors)
    dump(root/'review'/'fit_receipt.json',{'status':'complete','reviewed':outputs})


def main():
    mode, release, root_value = sys.argv[1:]
    root = Path(root_value)
    data = Path(release).read_bytes()
    cfg = json.loads(data.decode('utf-8-sig'))
    for p,h in cfg['hashes'].items():
        pinned_bytes(p,h)
    for p,h in cfg['saved_evidence_hashes'].items():
        pinned_bytes(p,h)
    seal=json.loads(pinned_bytes(cfg['seal']['path'],cfg['seal']['sha256']).decode('utf-8-sig'))
    require(seal['status']=='accepted complete frozen retrospective SHARP16 pipelines','unaccepted seal')
    require((sys.version,str(torch.__version__),np.__version__,sklearn.__version__)==
            tuple(cfg['runtime'][k] for k in ('python','torch','numpy','sklearn')),'runtime changed')
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    if mode=='launch':
        root.mkdir()
        start=time.monotonic()
        for phase in ('analysis','review'):
            path=root/phase
            path.mkdir()
            used=sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
            seconds=min(cfg['remaining_seconds'][phase],
                        cfg['remaining_seconds']['combined']-(time.monotonic()-start))
            cap=min(cfg['remaining_bytes'][phase],cfg['remaining_bytes']['combined']-used-4096)
            require(seconds>0 and cap>4096 and not (root/'STOP').exists(),'recovery stopped or exhausted')
            supervise([sys.executable,'-B',__file__,phase,release,str(root)],path,seconds,cap)
    elif mode=='analysis':
        analyze(cfg,seal,root)
    elif mode=='review':
        review(cfg,seal,root)
    else:
        raise ValueError('this recovery has no scoring entry point')


if __name__=='__main__':
    main()