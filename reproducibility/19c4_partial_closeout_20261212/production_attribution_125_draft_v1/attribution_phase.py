"""Finite production worker/reviewer phase. This file is not invoked during review."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F
from torch.utils.data import Dataset
import attribution_core as core

HERE=Path(__file__).resolve().parent
GATE=HERE.parent
ROOT=GATE.parent

def read(p):
    return json.loads(p.read_bytes())

def load(p,name):
    s=importlib.util.spec_from_file_location(name,p)
    mod=importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    return mod

def run(mode,number):
    core.require(mode in ('worker','review'),'phase')
    e=load(GATE/'endpoint_125_implementation_v1/endpoint.py','endpoint_bound')
    plan=read(HERE/'release.json')
    for p,h in plan['pins'].items():e.pin(Path(p),h)
    g=read(Path(plan['grouping']))
    e.validate_grouping(g)
    cut=plan['slices'][number]
    groups=g['groups'][cut['start']:cut['stop']]
    index={(x['model'],x['ordinal']):x for x in g['selected_pairs']}
    expected={(x['model'],x['ordinal']) for group in groups for x in e.selected_slots(group,index)}
    core.require(len(expected)==cut['pairs'],'slice scope')
    output=HERE/'outputs'/mode/f'{number:02d}'
    output.mkdir(parents=True)
    start=time.monotonic()
    deadline=start+plan['seconds_per_slice']
    def stop():
        e.stop(HERE,GATE)
        core.require(time.monotonic()<deadline,'slice time exhausted')
    stop()
    core.require('6B1A-A0EA' in subprocess.check_output(['cmd','/c','vol','D:'],text=True,timeout=10),'Seagate identity')
    guard=load(Path(plan['guard']),'production_guard_bound')
    import shutil
    def smi(args):
        p=subprocess.run([shutil.which('nvidia-smi'),*args],capture_output=True,text=True,timeout=20)
        return dict(exit=p.returncode,stdout=p.stdout,stderr=p.stderr)
    guard.inspect(smi,output,e.dump)
    torch.set_num_threads(2)
    torch.backends.cudnn.allow_tf32=True
    torch.backends.cuda.matmul.allow_tf32=False
    target_runtime=read(GATE/'gradient_qualification_recovery_r2/review/runtime.json')
    runtime=dict(torch=torch.__version__,numpy=np.__version__,cuda=torch.version.cuda,cudnn=torch.backends.cudnn.version(),gpu=torch.cuda.get_device_name(),cudnn_tf32=torch.backends.cudnn.allow_tf32,matmul_tf32=torch.backends.cuda.matmul.allow_tf32,cudnn_benchmark=torch.backends.cudnn.benchmark,cudnn_deterministic=torch.backends.cudnn.deterministic,deterministic=torch.are_deterministic_algorithms_enabled(),autocast=torch.is_autocast_enabled('cuda'))
    core.require(runtime==target_runtime,'qualified runtime mismatch')
    frozen=read(GATE/'review_summary.json')
    e.pin(Path(torch._C.__file__),frozen['runtime']['torch_binary_sha256'])
    e.dump(output/'runtime.json',dict(**runtime,release_sha256=e.sha((HERE/'release.json').read_bytes())))
    kernel=load(Path(plan['kernel']),'kernel_bound')
    q=load(GATE/'gradient_qualification_implementation_v1/qualification.py','input_reconstruction')
    q.HERE=HERE
    worker=HERE/'outputs'/'worker'/f'{number:02d}'
    if mode=='review':
        core.require(read(worker/'actual_exit.json')['exit_code']==0,'worker actual exit')
        baseline=[json.loads(l) for l in (worker/'selected.jsonl').read_bytes().splitlines()]
        core.reconcile(baseline,expected)
        worker_rows={tuple(x['pair']):x for x in baseline}
    arrays={k:np.load(io.BytesIO(e.pin(Path(x['path']),x['sha256'])),allow_pickle=False) for k,x in g['sharp_arrays'].items()}
    objects={(x['uri'],x['generation']):x for x in g['objects']}
    accepted={(x['model'],x['ordinal']):x for x in read(GATE/'endpoint_125_implementation_v1/review/selected_in_frozen_order.json')}
    models={}
    emitted=[]
    with (output/'selected.jsonl').open('x',encoding='utf8') as log:
        for group in groups:
            stop()
            name=group['chain'].split(':')[0]
            if name not in models:
                namespace=dict(torch=torch,np=np,nn=nn,F=F,Dataset=Dataset,IMAGE_SIZE=256,DROPOUT=.30,AIA_DROPOUT=.30,SHARP_DROPOUT=.15,FUSION_DROPOUT=.30)
                source=ROOT/'aia_19c4_input_review_20261211'/(name+'_class_source.txt')
                exec(compile(e.pin(source,frozen['class_hashes'][name]),str(source),'exec'),namespace)
                files={k:e.pin(Path(x['path']),x['sha256']) for k,x in frozen['model_files'][name].items()}
                mod=namespace['Model' if name=='aia' else 'TemporalAIASHARPFusion']()
                mod.load_state_dict(torch.load(io.BytesIO(files['model']),map_location='cpu',weights_only=True),strict=True)
                mod.requires_grad_(False).eval().cuda()
                core.require(all(m.track_running_stats and m.running_mean is not None and m.running_var is not None for m in mod.modules() if isinstance(m,nn.BatchNorm2d)),'BatchNorm running state')
                models[name]=(mod,json.loads(files['normalisation']),json.loads(files['calibrator']),json.loads(files['threshold'])['threshold'])
            mod,norm,cal,threshold=models[name]
            pairs=e.selected_slots(group,index)
            if mode=='review':
                # Reference membership and extraction are also recomputed independently.
                expected_slots={p['slot']:p['target'] for p in pairs}
                core.require(all(group['slots'][i]['target']==sid for i,sid in expected_slots.items()),'review selected-slot identity')
            inputs=q.inputs_for(e,dict(ordered_slots=group['slots']),objects,arrays,norm,mode=='review')
            actual=dict(aia=[core.sha_array(t.contiguous().numpy()) for t in inputs[0]],sharp=[core.sha_array(t.contiguous().numpy()) for t in inputs[1]] if len(inputs)==2 else [])
            for p in pairs:core.require(actual==accepted[name,p['ordinal']]['tensor_digests'],'frozen batch tensor mismatch')
            result=core.selected_outputs(kernel,mod,tuple(t.cuda() for t in inputs),pairs,cal,threshold,deadline,stop)
            for item in result:
                if mode=='worker': record=core.save_pair(output,item)
                else:
                    core.verify_saved_pair(worker,item,worker_rows[item['pair']])
                    record={k:v for k,v in item.items() if k!='arrays'}
                log.write(json.dumps(record)+'\n');log.flush()
                emitted.append(record)
            core.require(all(x['endpoint_ok'] for x in result),'path endpoint failed; batch evidence preserved')
            del inputs,result
    flags=core.reconcile(emitted,expected)
    e.dump(output/'slice_summary.json',dict(pairs=len(expected),nonconvergent=flags,mode=mode,results_sha256=e.sha((output/'selected.jsonl').read_bytes())))

if __name__=='__main__':
    run(sys.argv[1],int(sys.argv[2]))
