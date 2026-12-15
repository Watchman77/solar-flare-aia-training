"""Fixed-model joint input Integrated Gradients; no source files or model fitting."""
from contextlib import contextmanager
import hashlib
import time
import numpy as np
import torch

def digest(model):
    h=hashlib.sha256()
    for name,v in sorted(model.state_dict().items()):
        h.update(name.encode());h.update(str(v.dtype).encode());h.update(str(tuple(v.shape)).encode())
        h.update(v.detach().cpu().contiguous().numpy().tobytes())
    return h.hexdigest()

def require_frozen(model):
    assert all(not m.training for m in model.modules()),'Evaluation mode required'
    assert all(not p.requires_grad for p in model.parameters()),'Frozen parameters required'

@contextmanager
def backward_gru_backend(model):
    """Restore every instance forward even if attribution fails; no state mutation."""
    restored=[]
    try:
        for m in model.modules():
            if not isinstance(m,torch.nn.GRU):continue
            assert m.num_layers==1 and m.dropout==0 and not m.bidirectional and not m.training
            had='forward' in m.__dict__;old=m.__dict__.get('forward');bound=m.forward
            def forward(*args,_m=m,_bound=bound,**kwargs):
                # Request cuDNN backward reserve only during this dropout-free,
                # single-layer GRU call. No optimizer or parameter gradient.
                assert not _m.training
                _m.training=True
                try:return _bound(*args,**kwargs)
                finally:_m.training=False
            m.forward=forward;restored.append((m,had,old))
        yield len(restored)
    finally:
        for m,had,old in restored:
            if had:m.forward=old
            else:del m.forward

def joint_ig(model, inputs, steps=(32,64,128,256), baseline=None, deadline=None, progress=None):
    require_frozen(model);before=digest(model)
    assert steps and len(set(steps))==len(steps) and all(type(n)==int and n>0 for n in steps)
    maximum=max(steps);assert all(maximum%n==0 for n in steps)
    assert inputs and all(x.dtype==torch.float32 and torch.isfinite(x).all() for x in inputs)
    assert all(len(x)==len(inputs[0]) for x in inputs) and len(inputs[0])>0
    base=tuple(torch.zeros_like(x) for x in inputs) if baseline is None else baseline
    assert len(base)==len(inputs) and all(b.shape==x.shape and b.dtype==x.dtype and b.device==x.device and torch.isfinite(b).all() for b,x in zip(base,inputs))
    delta=tuple((x-b).detach() for x,b in zip(inputs,base))
    accum={n:[torch.zeros_like(x,dtype=torch.float64) for x in inputs] for n in steps}
    endpoints={}
    for k in range(maximum+1):
        if deadline is not None and time.monotonic()>deadline:raise TimeoutError('Attribution pilot wall-time cap')
        args=tuple((b+(k/maximum)*d).detach().requires_grad_(True) for b,d in zip(base,delta))
        z=model(*args);assert z.shape==(len(inputs[0]),) and torch.isfinite(z).all()
        grads=torch.autograd.grad(z.sum(),args,create_graph=False,retain_graph=False)
        assert all(g.shape==x.shape and torch.isfinite(g).all() for g,x in zip(grads,inputs))
        if k in (0,maximum):endpoints[k]=z.detach().cpu().numpy().astype(np.float64)
        for n in steps:
            if k%(maximum//n)==0:
                weight=.5 if k in (0,maximum) else 1.
                for acc,g in zip(accum[n],grads):acc.add_(g.detach().to(torch.float64),alpha=weight)
        if progress is not None and (k%32==0 or k==maximum):progress(k,maximum)
        del z,grads,args
    arrays={n:tuple(((acc/n)*d).to(torch.float32).cpu().numpy() for acc,d in zip(accum[n],delta)) for n in steps}
    assert digest(model)==before;require_frozen(model)
    return arrays,endpoints[0],endpoints[maximum],before

def diagnostics(arrays,start,end):
    ref=arrays[max(arrays)];delta=np.asarray(end)-np.asarray(start)
    def totals(parts,absolute=False):
        return sum((np.abs(a) if absolute else a).astype(np.float64).reshape(len(a),-1).sum(1) for a in parts)
    refmass=totals(ref,True);results=[]
    for steps,parts in sorted(arrays.items()):
        signed=totals(parts);mass=totals(parts,True)
        diff=sum(np.abs(a.astype(np.float64)-b.astype(np.float64)).reshape(len(a),-1).sum(1) for a,b in zip(parts,ref))
        error=np.abs(signed-delta);ratio=diff/np.maximum(refmass,1e-8)
        for i in range(len(delta)):
            results.append(dict(case=i,steps=steps,baseline_logit=float(start[i]),input_logit=float(end[i]),logit_difference=float(delta[i]),
                signed_sum=float(signed[i]),absolute_mass=float(mass[i]),completeness_absolute_error=float(error[i]),
                completeness_limit=float(.01+.05*abs(delta[i])),relative_l1_difference_to_256=float(ratio[i]),reference_zero_mass=bool(refmass[i]==0),
                completeness_pass=bool(error[i]<=.01+.05*abs(delta[i])),stability_pass=bool(ratio[i]<=.10)))
    return results
