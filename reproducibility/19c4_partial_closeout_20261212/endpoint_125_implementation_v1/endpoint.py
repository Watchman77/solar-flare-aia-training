import base64
import hashlib
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
GATE=HERE.parent
ROOT=GATE.parent
RELEASE=GATE/'endpoint_125_partial_release_v1'
BUNDLE=ROOT/'aia_2026_v5_controller_20261211'
LIMIT=900
OUTPUT_LIMIT=25*1024**2
RESERVE=20*1024**3

def require(ok, message):
    if not ok:
        raise ValueError(message)

def read(p):
    return json.loads(p.read_bytes())

def sha(b):
    return hashlib.sha256(b).hexdigest()

def pin(p, expected):
    b=p.read_bytes()
    require(sha(b)==expected,f'changed input or source: {p}')
    return b

def dump(p, value):
    with p.open('x',encoding='utf8') as f:
        json.dump(value,f,indent=2)

def stop(*roots):
    require(not any((r/'STOP').exists() for r in roots),'STOP marker')

def image_bytes(obj):
    b=pin(Path(obj['local_path']),obj['sha256'])
    require(len(b)==obj['size'],'image size mismatch')
    require(base64.b64encode(hashlib.md5(b).digest()).decode()==obj['historical_md5_base64'],'historical MD5 mismatch')
    return b

def group_key(group):
    return group['chain'],group['batch_index']

def selected_slots(group, index):
    model=group['chain'].split(':')[0]
    pairs=[]
    for n in group['selected_ordinals']:
        pair=index[model,n]
        require((pair['chain'],pair['batch_index'])==group_key(group),'selected batch mismatch')
        require(pair['ordered_batch']==[s['target'] for s in group['slots']],'parent order mismatch')
        require(group['slots'][pair['slot']]['target']==pair['target'],'selected slot mismatch')
        pairs.append(pair)
    return pairs

def validate_grouping(data):
    idx={(x['model'],x['ordinal']):x for x in data['selected_pairs']}
    require(len(idx)==len(data['selected_pairs'])==125,'selected support')
    require(len({n for _,n in idx})==66,'target support')
    require({(x['model'],x['ordinal']) for x in data['excluded_pairs']}=={('aia',i) for i in (4,11,12,13,16,20,22)},'exclusions')
    require(len({group_key(x) for x in data['groups']})==len(data['groups'])==123,'batch count')
    seen=[]
    for group in data['groups']:
        slots=group['slots']
        require(1<=len(slots)<=8 and [x['slot'] for x in slots]==list(range(len(slots))),'batch slots')
        for slot in slots:
            require([o['lag_minutes'] for o in slot['images']]==[288,192,96],'lag order')
        seen.extend((x['model'],x['ordinal']) for x in selected_slots(group,idx))
    require(len(seen)==125 and set(seen)==set(idx),'missing or duplicate selected pair')
    return idx

def records(file,index):
    rows=[json.loads(l) for l in file.read_bytes().splitlines()]
    keys=[(x['model'],x['ordinal']) for x in rows]
    require(len(keys)==len(index) and len(set(keys))==len(keys) and set(keys)==set(index),'incomplete or duplicate endpoint output')
    return dict(zip(keys,rows))

def state_digest(state):
    h=hashlib.sha256()
    for name,array in state.items():
        h.update(json.dumps([name,list(array.shape),str(array.dtype)]).encode())
        h.update(array.tobytes())
    return h.hexdigest()

def stop_reason(start,now,used,requested):
    if requested:return 'STOP marker'
    if now-start>=LIMIT:return 'wall limit'
    if used>OUTPUT_LIMIT:return 'output limit'
    if min(shutil.disk_usage(p).free for p in ('C:/','D:/'))<RESERVE:return 'disk reserve'

def admission(out):
    parent=read(BUNDLE/'release.json')
    for name in ('windows_gpu_guard_v5.py','windows_gpu_guard_v4.py','wddm_evidence_v4.ps1'):
        pin(BUNDLE/name,parent['bundle_files'][name])
    sys.path.insert(0,str(BUNDLE))
    from windows_gpu_guard_v5 import inspect
    def smi(args):
        proc=subprocess.run([shutil.which('nvidia-smi'),*args],capture_output=True,text=True,timeout=20)
        return dict(exit=proc.returncode,stdout=proc.stdout,stderr=proc.stderr)
    inspect(smi,out,dump)

def run(mode):
    require(mode in ('worker','review'),'phase')
    out=HERE/mode
    out.mkdir()
    stop(HERE,GATE)
    group_seal=read(RELEASE/'grouping_seal.json')
    data=json.loads(pin(RELEASE/'limited_grouping.json',group_seal['grouping_sha256']))
    index=validate_grouping(data)
    old={}
    if mode=='review':
        require(read(HERE/'worker/actual_exit.json')['exit_code']==0,'worker process exit')
        old=records(HERE/'worker/results.jsonl',index)
    volume=subprocess.check_output(['cmd','/c','vol','D:'],text=True,timeout=10)
    require('6B1A-A0EA' in volume,'Seagate identity')
    admission(out)
    import numpy as np
    import torch
    from torch import nn
    from torch.nn import functional as F
    from torch.utils.data import Dataset
    torch.set_num_threads(2)
    torch.backends.cudnn.allow_tf32=True
    torch.backends.cuda.matmul.allow_tf32=False
    frozen=read(GATE/'review_summary.json')
    require((torch.__version__,np.__version__)==(frozen['runtime']['torch'],frozen['runtime']['numpy']),'runtime version')
    pin(Path(torch._C.__file__),frozen['runtime']['torch_binary_sha256'])
    runtime=dict(torch=torch.__version__,numpy=np.__version__,python=sys.version,cuda=torch.version.cuda,cudnn=torch.backends.cudnn.version(),gpu=torch.cuda.get_device_name(),cudnn_tf32=torch.backends.cudnn.allow_tf32,matmul_tf32=torch.backends.cuda.matmul.allow_tf32,cudnn_benchmark=torch.backends.cudnn.benchmark,cudnn_deterministic=torch.backends.cudnn.deterministic,autocast=torch.is_autocast_enabled('cuda'),deterministic=torch.are_deterministic_algorithms_enabled(),implementation_sha256=sha(Path(__file__).read_bytes()),grouping_sha256=group_seal['grouping_sha256'])
    dump(out/'runtime.json',runtime)
    model_configs={}
    root_protocol=ROOT/'AIA_19C4_Original_Protocol_20261211'
    refs={p['frozen_reference']['reference_path']:p['frozen_reference']['reference_sha256'] for p in index.values()}
    for path,digest in refs.items():pin(root_protocol/path,digest)
    for name in ('aia','fusion'):
        namespace=dict(torch=torch,np=np,nn=nn,F=F,Dataset=Dataset,IMAGE_SIZE=256,DROPOUT=.30,AIA_DROPOUT=.30,SHARP_DROPOUT=.15,FUSION_DROPOUT=.30)
        source=pin(ROOT/'aia_19c4_input_review_20261211'/(name+'_class_source.txt'),frozen['class_hashes'][name])
        exec(compile(source,name+'::frozen_classes','exec'),namespace)
        model=namespace['Model' if name=='aia' else 'TemporalAIASHARPFusion']()
        files={k:pin(Path(v['path']),v['sha256']) for k,v in frozen['model_files'][name].items()}
        weights=torch.load(io.BytesIO(files['model']),map_location='cpu',weights_only=True)
        model.load_state_dict(weights,strict=True)
        model.requires_grad_(False).eval().cuda()
        def state(mod):
            return state_digest({k:v.detach().cpu().contiguous().numpy() for k,v in mod.state_dict().items()})
        model_configs[name]=(model,state(model),json.loads(files['normalisation']),json.loads(files['calibrator']),json.loads(files['threshold'])['threshold'])
    arrays={k:np.load(io.BytesIO(pin(Path(v['path']),v['sha256'])),allow_pickle=False) for k,v in data['sharp_arrays'].items()}
    objects={(x['uri'],x['generation']):x for x in data['objects']}
    require(len(objects)==len(data['objects']),'image identity duplication')
    def frame(obj,n):
        with np.load(io.BytesIO(image_bytes(obj)),allow_pickle=False) as z:
            require('channels' in z.files or 'wavelengths' in z.files,'missing channel metadata')
            if 'channels' in z.files:require([str(v) for v in z['channels'].tolist()]==n['channel_order'],'channel order')
            if 'wavelengths' in z.files:require(np.array_equal(z['wavelengths'],[94,131,171,193,211,335]),'wavelength order')
            x=z['x'].astype(np.float32,copy=False)
        require(x.shape==(512,512,6) and np.isfinite(x).all(),'image shape or finiteness')
        scale,mean,std=[np.asarray(n['channel_'+k],dtype=np.float32) for k in ('scale','mean','std')]
        if mode=='worker':
            y=(np.arcsinh(x/scale)-mean)/std
            return F.interpolate(torch.from_numpy(y).permute(2,0,1).contiguous()[None],size=(256,256),mode='bilinear',align_corners=False)[0]
        return torch.stack([F.interpolate(torch.from_numpy(np.ascontiguousarray((np.arcsinh(x[:,:,i]/scale[i])-mean[i])/std[i]))[None,None],size=(256,256),mode='bilinear',align_corners=False)[0,0] for i in range(6)])
    def hash_tensor(t):
        return sha(t.contiguous().numpy().tobytes())
    def evidence(log,payload):
        log.write(json.dumps(payload,separators=(',',':'))+'\n')
        log.flush()
    with (out/'results.jsonl').open('x',encoding='utf8') as log, torch.inference_mode():
        for group in data['groups']:
            stop(HERE,GATE)
            name=group['chain'].split(':')[0]
            model,baseline,norm,cal,threshold=model_configs[name]
            ai=[]; sh=[]
            for slot in group['slots']:
                stop(HERE,GATE)
                ai.append(torch.stack([frame(objects[x['uri'],x['generation']],norm if name=='aia' else norm['aia']) for x in slot['images']]))
                if name=='fusion':
                    x=arrays[slot['sharp_array']][slot['sharp_row']].astype(np.float32)
                    s=norm['sharp']; mean=np.asarray(s['feature_mean'],dtype=np.float32); std=np.asarray(s['feature_std'],dtype=np.float32)
                    raw=(x-mean)/std if mode=='worker' else np.column_stack([(x[:,k]-mean[k])/std[k] for k in range(15)])
                    require(raw.shape==(3,15) and np.isfinite(raw).all(),'SHARP rows')
                    sh.append(torch.from_numpy(raw))
            hashes=dict(aia=[hash_tensor(x) for x in ai],sharp=[hash_tensor(x) for x in sh])
            for pair in selected_slots(group,index):
                slot=pair['slot']; want=pair['current_selected_tensor_digests']
                require(hashes['aia'][slot]==want[name],'selected AIA digest')
                if sh:require(hashes['sharp'][slot]==want['sharp'],'selected SHARP digest')
            before=state(model)
            require(before==baseline,'pre-forward model state')
            a=torch.stack(ai).cuda()
            z=(model(a,torch.stack(sh).cuda()) if sh else model(a)).cpu().tolist()
            after=state(model)
            require(after==before and not any(m.training for m in model.modules()) and not any(p.requires_grad for p in model.parameters()),'changed model state or modes')
            require(len(z)==len(ai) and all(math.isfinite(x) for x in z),'invalid logits')
            for pair in selected_slots(group,index):
                slot=pair['slot']; n=pair['ordinal']; ref=pair['frozen_reference']; value=z[slot]
                prob=float(1/(1+np.exp(-(cal['coefficient']*value+cal['intercept']))))
                decision=int(prob>=threshold)
                ok=bool(np.isclose(value,ref['raw_logit'],rtol=1e-5,atol=1e-5) and decision==ref['frozen_prediction'] and threshold==ref['frozen_threshold'])
                if mode=='review':
                    worker=old[name,n]
                    ok=ok and worker['target']==pair['target'] and worker['slot']==slot and worker['tensor_digests']==hashes and worker['state_after']==after and worker['decision']==decision and bool(np.isclose(worker['logit'],ref['raw_logit'],rtol=1e-5,atol=1e-5)) and bool(np.isclose(value,worker['logit'],rtol=1e-5,atol=1e-5))
                evidence(log,dict(model=name,ordinal=n,target=pair['target'],chain=group['chain'],batch=group['batch_index'],slot=slot,tensor_digests=hashes,logit=value,reference_logit=ref['raw_logit'],probability=prob,threshold=threshold,decision=decision,reference_decision=ref['frozen_prediction'],state_before=before,state_after=after,passes=ok))
                require(ok,f'endpoint mismatch: {name} ordinal {n}')
    rows=records(out/'results.jsonl',index)
    dump(out/'selected_in_frozen_order.json',[rows[x['model'],x['ordinal']] for x in data['selected_pairs']])
    dump(out/'summary.json',dict(pairs=125,results_sha256=sha((out/'results.jsonl').read_bytes()),scope='125/132 limited historical-membership endpoint phase'))

def supervise():
    manifest=read(HERE/'implementation_manifest.json')
    for name,h in manifest['files'].items():pin(HERE/name,h)
    for name,h in read(RELEASE/'HASHES.json').items():pin(RELEASE/name,h)
    require(sha((RELEASE/'grouping_seal.json').read_bytes())==manifest['grouping_seal_sha256'],'release grouping seal')
    for p,h in read(RELEASE/'grouping_seal.json')['input_evidence'].items():pin(Path(p),h)
    for mode in ('worker','review'):
        stop(HERE,GATE)
        start=time.monotonic()
        with (HERE/(mode+'.stderr')).open('xb') as stderr:
            proc=subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),mode],stderr=stderr)
            reason=None
            while proc.poll() is None:
                used=sum(p.stat().st_size for d in ('worker','review') for p in (HERE/d).glob('*') if p.is_file())
                reason=stop_reason(start,time.monotonic(),used,any((p/'STOP').exists() for p in (HERE,GATE)))
                if reason:
                    subprocess.run(['taskkill.exe','/PID',str(proc.pid),'/T','/F'],capture_output=True,timeout=15)
                    break
                time.sleep(.15)
            code=proc.wait(timeout=15)
        d=HERE/mode
        d.mkdir(exist_ok=True)
        dump(d/'actual_exit.json',dict(exit_code=code,pid=proc.pid,seconds=time.monotonic()-start,stop_reason=reason))
        print(mode,code,flush=True)
        if code or reason:raise SystemExit(2)
    dump(HERE/'acceptance.json',dict(status='125/132 selected pairs accepted under limited historical-membership endpoint review; seven blocked',worker_summary=read(HERE/'worker/summary.json'),review_summary=read(HERE/'review/summary.json')))

if __name__=='__main__':
    if sys.argv[1]=='supervise':supervise()
    else:run(sys.argv[1])
