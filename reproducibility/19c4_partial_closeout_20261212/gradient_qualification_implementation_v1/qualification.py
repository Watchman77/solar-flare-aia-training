import importlib.util
import io
import json
import math
from pathlib import Path
import subprocess
import sys
import time
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F
from torch.utils.data import Dataset

HERE=Path(__file__).resolve().parent
GATE=HERE.parent
ROOT=GATE.parent
PROTOCOL=GATE/'gradient_qualification_protocol_v1'
EP=GATE/'endpoint_125_implementation_v1/endpoint.py'

def load_source(path,name,digest):
    import hashlib
    blob=path.read_bytes()
    if hashlib.sha256(blob).hexdigest()!=digest:raise ValueError(str(path))
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    exec(compile(blob,str(path),'exec'),module.__dict__)
    return module

def require(ok,message):
    if not ok:raise ValueError(message)

def metrics(scalar,combined,index,lim):
    require(scalar.shape==combined.shape and scalar.ndim>=2,'gradient shape')
    require(bool(torch.isfinite(scalar).all() and torch.isfinite(combined).all()),'nonfinite gradient')
    g=scalar.detach().to(torch.float64)
    d=g[index]
    delta=(d-combined[index].to(torch.float64)).abs()
    diag_peak=float(d.abs().max());diag_mass=float(d.abs().sum())
    off=[dict(slot=j,peak=float(x.abs().max()),l1=float(x.abs().sum())) for j,x in enumerate(g) if j!=index]
    off_peak=max(x['peak'] for x in off);off_mass=sum(x['l1'] for x in off)
    off_ok=off_peak<=lim['off_diagonal_abs_floor']+lim['off_diagonal_peak_relative']*diag_peak and off_mass<=lim['off_diagonal_mass_floor']+lim['off_diagonal_mass_relative']*diag_mass
    ratio=float(delta.sum())/max(diag_mass,lim['diagonal_l1_denominator_floor'])
    diag_ok=bool((delta<=lim['diagonal_element_atol']+lim['diagonal_element_rtol']*d.abs()).all()) and ratio<=lim['diagonal_relative_l1']
    return dict(output_slot=index,off_slots=off,diagonal_peak=diag_peak,diagonal_l1=diag_mass,max_diag_delta=float(delta.max()),diagonal_relative_l1=ratio,off_pass=off_ok,diagonal_pass=diag_ok)

def derivatives(z,args,selected,lim,stop,emit):
    require(z.ndim==1 and len(z)==len(args[0]) and bool(torch.isfinite(z).all()),'invalid output')
    stop()
    summed=torch.autograd.grad(z.sum(),args,retain_graph=True)
    for i in range(len(z)):
        stop()
        scalar=torch.autograd.grad(z[i],args,retain_graph=i+1<len(z))
        for branch,(single,total) in enumerate(zip(scalar,summed,strict=True)):
            require(single.shape==total.shape==args[branch].shape,'unexpected input derivative shape')
            result=metrics(single,total,i,lim)
            emit(dict(branch=branch,**result))
            require(result['off_pass'] and (i not in selected or result['diagonal_pass']),f'derivative mismatch at slot {i} branch {branch}')

def modes(model):
    return [(m.training,'forward' in m.__dict__,m.__dict__.get('forward')) for m in model.modules()]

def frozen(model,expected_modes,digest,kernel):
    kernel.require_frozen(model)
    require(modes(model)==expected_modes and kernel.digest(model)==digest and all(p.grad is None for p in model.parameters()),'model state, modes or parameter gradients changed')

def frame(e,obj,n,review):
    with np.load(io.BytesIO(e.image_bytes(obj)),allow_pickle=False) as z:
        require('channels' in z.files or 'wavelengths' in z.files,'no channel metadata')
        if 'channels' in z.files:require([str(v) for v in z['channels'].tolist()]==n['channel_order'],'channel order')
        if 'wavelengths' in z.files:require(np.array_equal(z['wavelengths'],[94,131,171,193,211,335]),'wavelength order')
        x=z['x'].astype(np.float32,copy=False)
    require(x.shape==(512,512,6) and np.isfinite(x).all(),'image shape or finiteness')
    a,b,c=[np.asarray(n['channel_'+key],dtype=np.float32) for key in ('scale','mean','std')]
    if review:
        return torch.stack([F.interpolate(torch.from_numpy(np.ascontiguousarray((np.arcsinh(x[:,:,i]/a[i])-b[i])/c[i]))[None,None],(256,256),mode='bilinear',align_corners=False)[0,0] for i in range(6)])
    v=torch.from_numpy((np.arcsinh(x/a)-b)/c).permute(2,0,1).contiguous()
    return F.interpolate(v[None],(256,256),mode='bilinear',align_corners=False)[0]

def inputs_for(e,group,obj,arrays,n,review):
    a=[];s=[]
    for slot in group['ordered_slots']:
        e.stop(HERE,GATE)
        require([q['lag_minutes'] for q in slot['images']]==[288,192,96],'lag order')
        a.append(torch.stack([frame(e,obj[q['uri'],q['generation']],n if 'sharp' not in n else n['aia'],review) for q in slot['images']]))
        if 'sharp' in n:
            raw=arrays[slot['sharp_array']][slot['sharp_row']].astype(np.float32)
            mean=np.asarray(n['sharp']['feature_mean'],dtype=np.float32)
            std=np.asarray(n['sharp']['feature_std'],dtype=np.float32)
            value=np.column_stack([(raw[:,k]-mean[k])/std[k] for k in range(15)]) if review else (raw-mean)/std
            s.append(torch.from_numpy(value))
    return (torch.stack(a),torch.stack(s)) if s else (torch.stack(a),)

def verify_coverage(rows,plan):
    expected=[(g['chain'],g['batch_index'],k,branch,slot) for g in plan['groups'] for k in plan['alpha_numerators'] for slot in range(8) for branch in range(2 if g['chain'].startswith('fusion:') else 1)]
    actual=[tuple(row[x] for x in ('chain','batch','k','branch','output_slot')) for row in rows]
    require(actual==expected,'incomplete, duplicate or disordered qualification output')

def phase(e,kernel,plan,mode):
    out=HERE/mode;out.mkdir()
    def stop():e.stop(HERE,GATE)
    stop()
    require('6B1A-A0EA' in subprocess.check_output(['cmd','/c','vol','D:'],text=True,timeout=10),'Seagate identity')
    e.admission(out)
    torch.set_num_threads(2)
    torch.backends.cudnn.allow_tf32=True
    torch.backends.cuda.matmul.allow_tf32=False
    old=e.read(GATE/'endpoint_125_implementation_v1/review/runtime.json')
    runtime=dict(torch=torch.__version__,numpy=np.__version__,cuda=torch.version.cuda,cudnn=torch.backends.cudnn.version(),gpu=torch.cuda.get_device_name(),cudnn_tf32=torch.backends.cudnn.allow_tf32,matmul_tf32=torch.backends.cuda.matmul.allow_tf32,cudnn_benchmark=torch.backends.cudnn.benchmark,cudnn_deterministic=torch.backends.cudnn.deterministic,deterministic=torch.are_deterministic_algorithms_enabled(),autocast=torch.is_autocast_enabled('cuda'))
    require(all(old[k]==v for k,v in runtime.items()),'accepted endpoint runtime settings')
    e.pin(Path(torch._C.__file__),e.read(GATE/'review_summary.json')['runtime']['torch_binary_sha256'])
    e.dump(out/'runtime.json',runtime)
    lim=plan['limits']
    if mode=='review':
        require(e.read(HERE/'worker/actual_exit.json')['exit_code']==0,'worker exit')
        prior=e.read(HERE/'worker/summary.json')
        require(prior['points']==20 and prior['diagnostic_rows']==240,'worker coverage')
        e.pin(HERE/'worker/results.jsonl',prior['results_sha256'])
        prior_rows=[json.loads(x) for x in (HERE/'worker/results.jsonl').read_bytes().splitlines()]
        verify_coverage(prior_rows,plan)
    obj={(x['uri'],x['generation']):x for x in plan['objects']}
    arrays={k:np.load(io.BytesIO(e.pin(Path(v['path']),v['sha256'])),allow_pickle=False) for k,v in plan['sharp_arrays'].items()}
    fs=e.read(GATE/'review_summary.json')
    count=0;points=0
    with (out/'results.jsonl').open('x',encoding='utf8') as log, (out/'forward_state.jsonl').open('x',encoding='utf8') as forwards:
        for group in plan['groups']:
            stop()
            name=group['chain'].split(':')[0]
            ns=dict(torch=torch,np=np,nn=nn,F=F,Dataset=Dataset,IMAGE_SIZE=256,DROPOUT=.30,AIA_DROPOUT=.30,SHARP_DROPOUT=.15,FUSION_DROPOUT=.30)
            path=ROOT/'aia_19c4_input_review_20261211'/(name+'_class_source.txt')
            exec(compile(e.pin(path,fs['class_hashes'][name]),str(path),'exec'),ns)
            files={k:e.pin(Path(x['path']),x['sha256']) for k,x in plan['models'][name].items()}
            model=ns['Model' if name=='aia' else 'TemporalAIASHARPFusion']()
            model.load_state_dict(torch.load(io.BytesIO(files['model']),map_location='cpu',weights_only=True),strict=True)
            model.requires_grad_(False).eval().cuda()
            require(all(m.track_running_stats and m.running_mean is not None and m.running_var is not None for m in model.modules() if isinstance(m,nn.BatchNorm2d)),'BatchNorm running state')
            baseline=kernel.digest(model); mode0=modes(model)
            tensors=inputs_for(e,group,obj,arrays,json.loads(files['normalisation']),mode=='review')
            picked={p['slot']:p for p in group['accepted_pair_records']}
            for slot,p in picked.items():
                require(group['ordered_slots'][slot]['target']==p['target'],'selected slot')
                require(e.sha(tensors[0][slot].numpy().tobytes())==p['tensor_digests']['aia'][slot],'selected AIA bytes')
                if len(tensors)==2:require(e.sha(tensors[1][slot].numpy().tobytes())==p['tensor_digests']['sharp'][slot],'selected SHARP bytes')
            all_hashes=[[e.sha(x.contiguous().numpy().tobytes()) for x in t] for t in tensors]
            require(all(all_hashes[0]==p['tensor_digests']['aia'] and (len(tensors)==1 or all_hashes[1]==p['tensor_digests']['sharp']) for p in picked.values()),'accepted companion tensor bytes')
            cal=json.loads(files['calibrator']); threshold=json.loads(files['threshold'])['threshold']
            tensors=tuple(t.cuda() for t in tensors)
            require(all(t.dtype==torch.float32 and bool(torch.isfinite(t).all()) for t in tensors),'input dtype or finiteness')
            try:
                with kernel.backward_gru_backend(model):
                    raise RuntimeError('fixture interruption')
            except RuntimeError as exc:
                require(str(exc)=='fixture interruption','wrapper setup failed')
            frozen(model,mode0,baseline,kernel)
            for k in plan['alpha_numerators']:
                stop()
                a=k/plan['alpha_denominator']
                args=tuple((torch.zeros_like(t)+a*t).detach().requires_grad_(True) for t in tensors)
                with torch.no_grad():
                    z0=model(*args).detach()
                with kernel.backward_gru_backend(model):
                    z=model(*args)
                    require(bool(torch.isfinite(z0).all() and torch.isfinite(z).all() and torch.isclose(z,z0,rtol=1e-5,atol=1e-5).all()),'mode logit mismatch')
                    if k==plan['alpha_denominator']:
                        for slot,p in picked.items():
                            v=float(z[slot].detach())
                            v0=float(z0[slot])
                            for value in (v,v0):
                                decision=int(1/(1+np.exp(-(cal['coefficient']*value+cal['intercept'])))>=threshold)
                                require(abs(value-p['reference_logit'])<=1e-5+1e-5*abs(p['reference_logit']) and decision==p['reference_decision'] and threshold==p['threshold'],'alpha 1 endpoint mismatch')
                    def emit(metrics_row):
                        nonlocal count
                        item=dict(chain=group['chain'],batch=group['batch_index'],k=k,**metrics_row)
                        if mode=='review':
                            q=prior_rows[count]
                            require(all(q[v]==item[v] for v in ('chain','batch','k','branch','output_slot')),'review output identity')
                            require(q['off_pass'] and q['diagonal_pass'] if item['output_slot'] in picked else q['off_pass'],'worker recorded failure')
                        log.write(json.dumps(item)+'\n');log.flush()
                        count+=1
                    derivatives(z,args,picked,lim,stop,emit)
                frozen(model,mode0,baseline,kernel)
                forwards.write(json.dumps(dict(chain=group['chain'],batch=group['batch_index'],k=k,state_before=baseline,state_after=kernel.digest(model),mode_and_binding_restored=True,grad_logits=z.detach().cpu().tolist(),reference_mode_logits=z0.cpu().tolist(),tensor_hashes=all_hashes))+'\n');forwards.flush()
                points+=1
                del args,z,z0
            del model,tensors
    require(points==20 and count==240,'incomplete qualification output')
    verify_coverage([json.loads(x) for x in (out/'results.jsonl').read_bytes().splitlines()],plan)
    e.dump(out/'summary.json',dict(points=points,forward_state_sha256=e.sha((out/'forward_state.jsonl').read_bytes()),diagnostic_rows=count,max_cuda_allocated=torch.cuda.max_memory_allocated(),max_cuda_reserved=torch.cuda.max_memory_reserved(),results_sha256=e.sha((out/'results.jsonl').read_bytes())))

def main():
    manifest=json.loads((HERE/'implementation_manifest.json').read_bytes())
    e=load_source(EP,'endpoint_bound',manifest['endpoint_sha256'])
    for n,h in manifest['files'].items():e.pin(HERE/n,h)
    plan=json.loads(e.pin(PROTOCOL/'qualification_inputs.json',manifest['plan_sha256']))
    for p,h in plan['source_pins'].items():e.pin(Path(p),h)
    kernel=load_source(Path(manifest['kernel_path']),'kernel_bound',manifest['kernel_sha256'])
    mode=sys.argv[1]
    if mode in ('worker','review'):
        phase(e,kernel,plan,mode)
        return
    require(mode=='supervise','invalid phase')
    for label in ('worker','review'):
        e.stop(HERE,GATE)
        start=time.monotonic()
        with (HERE/(label+'.stderr')).open('xb') as err:
            child=subprocess.Popen([sys.executable,'-B',__file__,label],stderr=err)
            reason=None
            while child.poll() is None:
                used=sum(p.stat().st_size for d in ('worker','review') for p in (HERE/d).glob('*') if p.is_file())
                reason=e.stop_reason(start,time.monotonic(),used,any((p/'STOP').exists() for p in (HERE,GATE)))
                if reason:
                    subprocess.run(['taskkill.exe','/PID',str(child.pid),'/T','/F'],capture_output=True,timeout=15)
                    break
                time.sleep(.2)
            code=child.wait(timeout=15)
        d=HERE/label
        d.mkdir(exist_ok=True)
        e.dump(d/'actual_exit.json',dict(exit_code=code,seconds=time.monotonic()-start,pid=child.pid,stop_reason=reason))
        print(label,code,flush=True)
        if code or reason:raise SystemExit(2)
    e.dump(HERE/'acceptance.json',dict(status='Sampled gradient qualification only; seven historical-reproduction pairs blocked; production attribution not authorized',worker=e.read(HERE/'worker/summary.json'),review=e.read(HERE/'review/summary.json')))
if __name__=='__main__':
    main()
