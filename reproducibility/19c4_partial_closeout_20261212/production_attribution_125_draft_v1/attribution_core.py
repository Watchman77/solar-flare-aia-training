"""Core production attribution contract. Import only; no dispatch entry point."""
import hashlib
import json
import math
from pathlib import Path

STEPS=(64,256)

def require(ok,message):
    if not ok:
        raise ValueError(message)

def sha_array(value):
    return hashlib.sha256(value.tobytes()).hexdigest()

def selected_outputs(kernel, model, inputs, pairs, calibrator, threshold, deadline, stop):
    """Keep the complete original batch on-path and emit selected slots only."""
    import numpy as np
    from contextlib import nullcontext
    require(len(inputs) in (1,2),'unexpected model branches')
    require(len({p['slot'] for p in pairs})==len(pairs),'duplicate selected slot')
    require(all(0<=p['slot']<len(inputs[0]) for p in pairs),'selected slot outside batch')
    stop()
    before=kernel.digest(model)
    kernel.require_frozen(model)
    binding=[(m,m.training,'forward' in m.__dict__,m.__dict__.get('forward')) for m in model.modules()]
    def guard(step,maximum):
        stop()
    try:
        with kernel.backward_gru_backend(model):
            maps,baseline,end,state=kernel.joint_ig(model,inputs,steps=STEPS,deadline=deadline,progress=guard)
    finally:
        kernel.require_frozen(model)
        require(kernel.digest(model)==before and all(p.grad is None for p in model.parameters()),'model state or parameter gradients changed')
        require(all((m.training,'forward' in m.__dict__,m.__dict__.get('forward'))==(mode,had,fwd) for m,mode,had,fwd in binding),'GRU wrapper or module mode escaped')
    require(state==before and sorted(maps)==list(STEPS),'kernel state or map-grid coverage')
    required_shapes=[tuple(t.shape) for t in inputs]
    for grid in STEPS:
        require(len(maps[grid])==len(inputs),'map branch loss')
        for array,shape in zip(maps[grid],required_shapes,strict=True):
            require(array.shape==shape and array.dtype==np.float32 and np.isfinite(array).all(),'invalid map')
    diagnostic=kernel.diagnostics(maps,baseline,end)
    by={(x['case'],x['steps']):x for x in diagnostic}
    require(len(by)==len(inputs[0])*len(STEPS),'diagnostic support')
    result=[]
    for p in pairs:
        i=p['slot']; ref=p['frozen_reference']; value=float(end[i])
        probability=1/(1+math.exp(-(calibrator['coefficient']*value+calibrator['intercept'])))
        endpoint_ok=bool(np.isclose(value,ref['raw_logit'],rtol=1e-5,atol=1e-5) and int(probability>=threshold)==ref['frozen_prediction'] and threshold==ref['frozen_threshold'])
        diag=[by[i,k] for k in STEPS]
        records={f'{grid}_{branch}':array[i].copy() for grid in STEPS for branch,array in enumerate(maps[grid])}
        result.append(dict(pair=(p['model'],p['ordinal']),target=p['target'],slot=i,endpoint_ok=endpoint_ok,reference_logit=ref['raw_logit'],logit=value,probability=probability,threshold=threshold,decision=int(probability>=threshold),reference_decision=ref['frozen_prediction'],diagnostics=diag,nonconvergent=not all(x['completeness_pass'] and x['stability_pass'] for x in diag),state_sha256=state,arrays=records))
    return result

def verify_saved_pair(root, expected, worker_record):
    """Compare independently recomputed maps and diagnostics with saved worker evidence."""
    import numpy as np
    require(worker_record['pair']==list(expected['pair']),'selected identity mismatch')
    for key in ('target','slot','endpoint_ok','reference_logit','logit','probability','threshold','decision','reference_decision','diagnostics','nonconvergent','state_sha256'):
        require(worker_record[key]==expected[key],f'independent {key} mismatch')
    require(set(worker_record['array_sha256'])==set(expected['arrays']),'map branch/grid support')
    file=(root/worker_record['map_file']).resolve()
    require(file.is_relative_to(root.resolve()),'map path escapes output root')
    require(hashlib.sha256(file.read_bytes()).hexdigest()==worker_record['file_sha256'],'worker map file digest')
    with np.load(file,allow_pickle=False) as saved:
        require(set(saved.files)==set(expected['arrays']),'map archive members')
        for name,array in expected['arrays'].items():
            item=saved[name]
            require(item.shape==array.shape and item.dtype==array.dtype,'map shape/dtype')
            require(sha_array(item)==worker_record['array_sha256'][name]==sha_array(array),'independent map digest mismatch')

def save_pair(out, result):
    import numpy as np
    model,ordinal=result['pair']
    file=out/f'{model}_{ordinal:02d}.npz'
    with file.open('xb') as f:
        np.savez(f,**result['arrays'])
        f.flush()
    record={k:v for k,v in result.items() if k!='arrays'}
    record['pair']=list(result['pair'])
    record['map_file']=file.name
    record['array_sha256']={n:sha_array(a) for n,a in result['arrays'].items()}
    record['file_sha256']=hashlib.sha256(file.read_bytes()).hexdigest()
    return record

def reconcile(records, expected):
    keys=[tuple(x['pair']) for x in records]
    require(len(keys)==len(expected) and len(set(keys))==len(keys) and set(keys)==set(expected),'incomplete, duplicate or out-of-scope attribution output')
    require(all(x['endpoint_ok'] for x in records),'path endpoint failure retained')
    return sum(x['nonconvergent'] for x in records)
