import json
import pathlib
import subprocess
import sys
import time

root = pathlib.Path(__file__).resolve().parent
diagnostic = pathlib.Path(sys.argv[1])
out = root / sys.argv[2]
count = sys.argv[3]
guard_args = sys.argv[4:]
out.mkdir()
start = time.monotonic()
reason = None
with (out / "console.txt").open("w") as log:
    command = [sys.executable, "-B", str(root / "validate_candidate.py"), str(diagnostic),
               str(root / "20261211_svml_canary"), str(out), count, *guard_args]
    child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
    while child.poll() is None:
        if time.monotonic() - start >= 600:
            reason = "runtime_limit"
        elif sum(path.stat().st_size for path in out.iterdir() if path.is_file()) > 200 * 1024**2:
            reason = "output_limit"
        if reason:
            child.kill()
            break
        time.sleep(0.2)
    code = child.wait()
receipt = {"actual_process_exit": code, "elapsed_seconds": time.monotonic() - start,
           "limit_hit": reason, "case_count": int(count), "guard": guard_args[0] if guard_args else "v3"}
(out / "actual_exit.json").write_text(json.dumps(receipt, indent=2) + "\n")
print((out / "console.txt").read_text(), end="")
print(json.dumps(receipt))
sys.exit(1 if reason else code)
