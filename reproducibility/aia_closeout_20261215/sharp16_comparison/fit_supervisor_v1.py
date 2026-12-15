"""Bound a child attempt and preserve its actual exit independently."""
from pathlib import Path
import json
import subprocess
import time

from fit_controller_v1 import atomic_write


def supervise(command, out, seconds, output_cap):
    out = Path(out)
    begin = time.monotonic()
    deadline = begin + seconds
    reason = None
    with (out / 'worker.log').open('xb') as log:
        child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        try:
            while child.poll() is None:
                if (out / 'STOP').exists():
                    reason = 'STOP'
                elif time.monotonic() >= deadline:
                    reason = 'wall limit'
                elif sum(p.stat().st_size for p in out.iterdir() if p.is_file()) >= output_cap:
                    reason = 'output limit'
                if reason:
                    child.kill()
                    break
                time.sleep(.05)
        except BaseException:
            reason = 'supervisor interruption'
            if child.poll() is None:
                child.kill()
        code = child.wait()
    if time.monotonic() >= deadline or (out / 'STOP').exists():
        reason = reason or 'completion wall limit or STOP'
    if sum(p.stat().st_size for p in out.iterdir() if p.is_file()) >= output_cap:
        reason = reason or 'completion output limit'
    result = {'actual_exit': code, 'stop_reason': reason,
              'elapsed_seconds': time.monotonic() - begin}
    atomic_write(out / 'actual_exit.json', lambda f: f.write(json.dumps(result).encode()))
    if code or reason:
        raise RuntimeError('worker failed or stopped')
    output = out / 'fit_receipt.json'
    if not output.is_file() or json.loads(output.read_text()).get('status') != 'complete':
        raise RuntimeError('worker exited without complete receipt')
    return result
