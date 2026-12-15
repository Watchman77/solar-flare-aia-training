"""Portable, offline, fixed eight-case numerical diagnostic. No training."""
import argparse,datetime,hashlib,importlib.metadata,json,pathlib,platform,subprocess,sys,time,traceback,zipfile,os
ROOT=pathlib.Path(__file__).resolve().parent
EXPECTED={'torch':'2.14.0','numpy':'2.2.6','pandas':'2.3.3','scikit-learn':'1.7.2','scipy':'1.15.3'}
def sha(p):
 h=hashlib.sha256()
 with pathlib.Path(p).open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def dump(p,v):p.write_text(json.dumps(v,indent=2,allow_nan=False)+'\n')
def smi(args):
 try:
  p=subprocess.run(['nvidia-smi']+args,capture_output=True,text=True,timeout=15)
  return {'exit':p.returncode,'stdout':p.stdout,'stderr':p.stderr}
 except (OSError,subprocess.TimeoutExpired) as e:return {'error':str(e)}
def verify():
 m=json.loads((ROOT/'manifest_remaining66.json').read_text())
 for n,d in m['files'].items():
  p=ROOT/n;assert p.is_file() and p.stat().st_size==d['bytes'] and sha(p)==d['sha256'],n
 return m
def check():
 packages={}
 for n in EXPECTED:
  try:packages[n]=importlib.metadata.version(n)
  except importlib.metadata.PackageNotFoundError:packages[n]=None
 return {'python':sys.version,'platform':platform.platform(),'machine':platform.machine(),'packages':packages,'expected':EXPECTED,'gpu':smi(['--query-gpu=index,name,driver_version,memory.total,memory.used','--format=csv,noheader']),'scientific_acceptance':False}
def worker(mode,out):
 import numpy as np,pandas as pd,torch,scipy,importlib.util
 from scipy.special import expit
 for n,v in EXPECTED.items():assert importlib.metadata.version(n).split('+')[0]==v,(n,'wrong package version')
 assert sys.version_info[:2] in [(3,10),(3,11),(3,12)],'Use Python 3.10-3.12'
 cases=json.loads((ROOT/'cases_remaining66.json').read_text());assert len(cases['cases'])==66
 torch.set_num_threads(2);torch.set_float32_matmul_precision('highest')
 spec=importlib.util.spec_from_file_location('frozen_diagnostic_kernel',ROOT/'frozen_kernel.py');k=importlib.util.module_from_spec(spec);spec.loader.exec_module(k)
 norm=json.loads((ROOT/'data/normalisation.json').read_text());raw=np.load(ROOT/'data/sharp_raw_remaining66.npy',allow_pickle=False);assert raw.shape==(66,3,16)
 def td(x):
  x=np.ascontiguousarray(x);return hashlib.sha256(str(x.dtype).encode()+str(x.shape).encode()+x.tobytes()).hexdigest()
 stages={};inputs=[];magnetic=[];digests=[]
 for i,case in enumerate(cases['cases']):
  imgs=[]
  for j,name in enumerate(case['images']):
   with np.load(ROOT/name,allow_pickle=False) as z:
    assert 'channels' in z.files or 'wavelengths' in z.files
    if 'channels' in z.files:assert z['channels'].tolist()==k.EXPECTED_CHANNELS
    if 'wavelengths' in z.files:assert z['wavelengths'].tolist()==[94,131,171,193,211,335]
    x=z['x'].astype(np.float32,copy=False)
   assert x.shape==(512,512,6) and np.isfinite(x).all()
   scaled=x/np.asarray(norm['aia']['channel_scale'],np.float32).reshape(1,1,6)
   transformed=np.arcsinh(scaled)
   normalized=(transformed-np.asarray(norm['aia']['channel_mean'],np.float32).reshape(1,1,6))/np.asarray(norm['aia']['channel_std'],np.float32).reshape(1,1,6)
   image=torch.from_numpy(normalized).permute(2,0,1).contiguous()
   resized=torch.nn.functional.interpolate(image[None],size=(256,256),mode='bilinear',align_corners=False)[0]
   if i==0:
    for n,v in [('raw',x),('scaled',scaled),('arcsinh',transformed),('normalised',normalized),('resized',resized.numpy())]:stages[f'image{j}_{n}']=v
   imgs.append(resized)
  ai=torch.stack(imgs);si=(np.asarray(raw[i],np.float32)-np.asarray(norm['sharp']['feature_mean'],np.float32))/np.asarray(norm['sharp']['feature_std'],np.float32)
  inputs.append(ai);magnetic.append(torch.from_numpy(si));ref=case['tensor_reference']
  digests.append({'id':case['id'],'aia':td(ai.numpy()),'sharp':td(si),'aia_matches_frozen':td(ai.numpy())==ref['aia_sha256'],'sharp_matches_frozen':td(si)==ref['sharp_sha256']})
 np.savez(out/'first_case_preprocessing.npz',**stages)
 a=torch.stack(inputs);s=torch.stack(magnetic);report={'mode':mode,'platform':check(),'input_digests':digests,'all_inputs_exact':all(d['aia_matches_frozen'] and d['sharp_matches_frozen'] for d in digests),'scientific_acceptance':False,'original_tolerances':{'rtol':1e-5,'atol':1e-5},'fixed_cases':66,'stage_digests':{n:td(v) for n,v in stages.items()}}
 if mode=='cuda':
  # Fresh driver/workload gate before initializing CUDA. No driver changes.
  from windows_gpu_guard_v3 import inspect
  inspect(smi,out,dump)
  assert torch.version.cuda and torch.version.cuda.startswith('13.0'),torch.version.cuda
  assert torch.cuda.is_available(),'CUDA not available'
  torch.cuda.set_device(0);torch.backends.cudnn.benchmark=False;torch.backends.cudnn.allow_tf32=True;torch.backends.cuda.matmul.allow_tf32=False
  model=k.TemporalAIASHARPFusion();model.load_state_dict(torch.load(ROOT/'data/model.pt',map_location='cpu',weights_only=True),strict=True);model.eval().requires_grad_(False)
  def state():return {n:td(t.detach().cpu().numpy()) for n,t in model.state_dict().items()}
  before=state();model.to('cuda:0');layers={};hooks=[]
  names=['aia.frame_encoder.encoder.0','aia.frame_encoder.encoder.1','aia.frame_encoder.encoder.2','aia.frame_encoder.encoder.3','aia.frame_encoder.proj','aia.gru','aia.norm','sharp.step_encoder','sharp.gru','sharp.norm','head']
  for name,layer in model.named_modules():
   if name in names:
    def hook(_m,_i,v,n=name):
     v=v[0] if isinstance(v,tuple) else v
     # AIA frame branch flattens batch*time; retain first case's three frames.
     count=3 if n.startswith('aia.frame_encoder') else 1
     if n not in layers:layers[n]=v[:count].detach().cpu().numpy()
    hooks.append(layer.register_forward_hook(hook))
  # Preserve every original cohort/year/endpoint batch and original within-batch order.
  groups=[]
  for i,c in enumerate(cases['cases']):
   if not groups or groups[-1]['key']!=c['group']:groups.append({'key':c['group'],'start':i,'stop':i+1})
   else:groups[-1]['stop']=i+1
  assert sum(g['stop']-g['start'] for g in groups)==66 and all(1<=g['stop']-g['start']<=8 for g in groups)
  zs=[]
  with torch.inference_mode():
   for group in groups:
    lo,hi=group['start'],group['stop'];zs.append(model(a[lo:hi].cuda(),s[lo:hi].cuda()).cpu().numpy().astype(np.float64))
  z=np.concatenate(zs)
  report['original_batches']=groups
  for h in hooks:h.remove()
  assert state()==before,'Model state changed'
  np.savez(out/'first_case_cuda_layers.npz',**layers)
  ref=np.array([c['reference']['raw_logit'] for c in cases['cases']]);prob=expit(cases['coefficient']*z+cases['intercept']);rp=np.array([c['reference']['calibrated_probability'] for c in cases['cases']]);dec=[int(v>=cases['threshold']) for v in prob]
  report.update(gpu_name=torch.cuda.get_device_name(0),model_state_unchanged=True,predictions=[{'id':c['id'],'raw_logit':float(z[i]),'probability':float(prob[i]),'decision':dec[i]} for i,c in enumerate(cases['cases'])],logits_close=bool(np.allclose(z,ref,rtol=1e-5,atol=1e-5)),probabilities_close=bool(np.allclose(prob,rp,rtol=1e-5,atol=1e-5)),decisions_exact=dec==[c['reference']['prediction'] for c in cases['cases']],maximum_logit_difference=float(abs(z-ref).max()),first_case_layer_digests={n:td(v) for n,v in layers.items()})
 dump(out/'diagnostic.json',report)
 if sum(f.stat().st_size for f in out.iterdir() if f.is_file())>200*1024**2:raise RuntimeError('Output allowance exceeded')
 print('DIAGNOSTIC CAPTURE COMPLETE. This is not scientific acceptance.')
def main():
 ap=argparse.ArgumentParser();ap.add_argument('mode',choices=['check','cuda']);ap.add_argument('--worker',type=pathlib.Path,help=argparse.SUPPRESS);args=ap.parse_args()
 verify()
 if args.worker:
  try:worker(args.mode,args.worker)
  except BaseException:dump(args.worker/'failure.json',{'traceback':traceback.format_exc(),'scientific_acceptance':False});raise
  return
 out=ROOT/('RESULTS_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'));out.mkdir()
 if args.mode=='check':dump(out/'system_check.json',check());print((out/'system_check.json').read_text());return
 if sys.version_info[:2] not in [(3,10),(3,11),(3,12)]:raise RuntimeError('Use a separate Python3.10-3.12 environment')
 start=time.monotonic()
 with (out/'console.txt').open('w') as log:
  child=subprocess.Popen([sys.executable,str(pathlib.Path(__file__).resolve()),args.mode,'--worker',str(out)],stdout=log,stderr=subprocess.STDOUT)
  try:code=child.wait(timeout=600)
  except subprocess.TimeoutExpired:child.kill();child.wait();code=124
 dump(out/'actual_exit.json',{'exit':code,'seconds':time.monotonic()-start,'maximum_seconds':600,'mode':args.mode,'scientific_acceptance':False})
 archive=out.with_suffix('.zip')
 with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
  for f in out.iterdir():
   if f.is_file():z.write(f,f.name)
 print('Exit:',code,'Return this file:',archive.name);sys.exit(code)
if __name__=='__main__':main()
