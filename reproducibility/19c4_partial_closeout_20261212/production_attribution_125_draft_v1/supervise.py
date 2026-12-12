import json, shutil, subprocess, sys, time
from pathlib import Path
import attribution_core as core

HERE=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_bytes())
def exclusive_json(p,x):
    with p.open('x',encoding='utf8') as f:json.dump(x,f,indent=2)
def stopped():return any((x/'STOP').exists() for x in (HERE,HERE.parent))
def bytes_used(root):return sum(x.stat().st_size for x in root.rglob('*') if x.is_file())
def main():
    plan=read(HERE/'release.json')
    approval=read(HERE/'execution_release.json')
    import hashlib
    core.require(approval['plan_sha256']==hashlib.sha256((HERE/'release.json').read_bytes()).hexdigest() and approval['authorized'] is True,'execution release not approved')
    for p,h in plan['pins'].items():core.require(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h,'source pin '+p)
    outputs=HERE/'outputs'
    outputs.mkdir()
    scope=read(Path(plan['grouping']))
    expected={(x['model'],x['ordinal']) for x in scope['selected_pairs']}
    for mode in ('worker','review'):
        begin=time.monotonic()
        all_rows=[]
        for i,slice_plan in enumerate(plan['slices']):
            core.require(not stopped(),'STOP')
            remaining=plan['seconds_per_phase']-(time.monotonic()-begin)
            seconds=min(remaining,plan['seconds_per_slice'])
            core.require(seconds>0,'cumulative time ceiling')
            started=time.monotonic()
            with (outputs/f'{mode}_{i:02d}.stderr').open('xb') as err:
                child=subprocess.Popen([sys.executable,'-B',str(HERE/'attribution_phase.py'),mode,str(i)],stderr=err)
                reason=None
                while child.poll() is None:
                    if stopped():reason='STOP'
                    elif time.monotonic()-started>=seconds:reason='time ceiling'
                    elif bytes_used(outputs)>plan['maximum_output_bytes']:reason='output ceiling'
                    elif min(shutil.disk_usage(x).free for x in ('C:/','D:/'))<plan['disk_reserve_bytes']:reason='disk reserve'
                    if reason:
                        subprocess.run(['taskkill.exe','/PID',str(child.pid),'/T','/F'],capture_output=True,timeout=15)
                        break
                    time.sleep(.25)
                code=child.wait(timeout=15)
            folder=outputs/mode/f'{i:02d}';folder.mkdir(parents=True,exist_ok=True)
            exclusive_json(folder/'actual_exit.json',dict(exit_code=code,pid=child.pid,seconds=time.monotonic()-started,stop_reason=reason))
            core.require(code==0 and reason is None,'slice failed; no automatic retries')
            manifest=read(folder/'slice_summary.json')
            rows=[json.loads(x) for x in (folder/'selected.jsonl').read_bytes().splitlines()]
            core.require(len(rows)==manifest['pairs']==slice_plan['pairs'],'slice output support')
            all_rows.extend(rows)
        nonconvergent=core.reconcile(all_rows,expected)
        by={tuple(x['pair']):x for x in all_rows}
        exclusive_json(outputs/f'{mode}_reconciliation.json',dict(pairs=125,nonconvergent_flags=nonconvergent,selected_in_frozen_order=[by[x['model'],x['ordinal']] for x in scope['selected_pairs']]))
    exclusive_json(outputs/'acceptance.json',dict(status='125/132 partial attribution scope only; seven historical-reproduction pairs remain blocked',worker='worker_reconciliation.json',review='review_reconciliation.json'))
if __name__=='__main__':main()
