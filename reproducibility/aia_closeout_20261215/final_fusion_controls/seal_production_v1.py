from pathlib import Path
import json, sys
from production_controls_v1 import digest, module, review_grus

b=Path(__file__).resolve().parent
parent=b/'SEALED_GRADIENT_ONLY_RECOVERY_R1.json'
assert digest(parent)=='7c1316cf20ee93e3a11badf5d8be87f287de1713d40b145337a1d90c04e0ef18'
r=json.loads(parent.read_bytes())
root=Path(r['output_parent'])
accepted=root/'GRADIENT_QUALIFICATION_ACCEPTANCE_20261214.json'
assert digest(accepted)=='a759dc7c0d4dcbe0726fee91c5d2a12400a3d2cc8c0b06b4ba202a134225d70d'
e=json.loads(accepted.read_bytes())
assert e['release_sha256']==digest(parent) and e['cases']==7 and e['path_points_per_role']==21
for p,h in e['files'].items():assert digest(p)==h,p
for p,h in r['pins'].items():assert digest(p)==h,p
assert Path(r['python']).resolve()==Path(sys.executable).resolve()
helper=root.parent/'AIA_19C4_Original_Protocol_20261211/scripts/19c4_sensitivity_helpers_20261001.py'
kernel=module('v3_class_inventory',r['paths']['kernel'])
reset=module('v3_reset_inventory',helper)
fixture=kernel.TemporalAIASHARPFusion().eval().requires_grad_(False)
review_grus(fixture)
inventories={k:reset.stage_modules(fixture,k) for k in reset.STAGES}
assert set(inventories['head'])=={'head.0','head.1','head.4'}
assert set(inventories['head_temporal'])==set(inventories['head'])|{'aia.gru','sharp.gru'}
assert set(inventories['head_temporal'])<set(inventories['all'])
manifest=root/'RECOVERED_RUNTIME_MANIFEST.json'
probe=root/'RECOVERED_RUNTIME_CUDA_PROBE.json'
runtime=json.loads(probe.read_bytes())
assert runtime['cuda']=='13.0' and runtime['cudnn']==92400 and runtime['synthetic_gradient']==[4.,6.]
tests=b/'production_synthetic_exit.json'
assert json.loads(tests.read_bytes())['actual_exit']==0
files=[parent,accepted,helper,manifest,probe,root/'RECOVERED_RUNTIME_CUDA_PROBE_EXIT.json',tests]
files.extend(b/n for n in ('production_controls_v1.py','production_map_core.py','test_production_map_core.py',
    'production_synthetic_tests.txt','PRODUCTION_CONTROLS_V1_REVIEW.md','AMENDMENT.md'))
r['pins'].update(e['files'])
r['pins'].update({str(p):digest(p) for p in files})
r['paths'].update(reset_helper=str(helper),runtime_manifest=str(manifest))
r.update(status='sealed for review; no execution authorized',reset_modules=inventories,
         phase_seconds={'zero':{'worker':900,'reviewer':900},'controls':{'worker':4500,'reviewer':4500}},
         cumulative_seconds=10800,output_limit_bytes=2*1024**3,map_ceiling=84,
         scope='final-fusion controls only; seven fixed case-level diagnostics')
r['criteria'].update(production_maps=84,integration_steps=[64,256],completeness_atol=0.01,
                     completeness_rtol=0.05,stability_max=0.10,stability_denominator_floor=1e-8)
f=b/'SEALED_PRODUCTION_CONTROLS_V1.json'
with f.open('x',encoding='utf8') as out:json.dump(r,out,indent=2)
print(digest(f),len(r['pins']),inventories)
