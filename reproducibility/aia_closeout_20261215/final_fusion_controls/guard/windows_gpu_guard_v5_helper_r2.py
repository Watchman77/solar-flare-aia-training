"""Workload-aware, fail-closed GPU preflight for the reviewed WDDM workstation."""

import csv
import json
import math
import ntpath
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path


MIN_FREE_MIB = 8192
REQUIRED_COMPUTE_ENGINES = {"cuda", "compute_0", "compute_1"}
HELPER_SHA256 = "d2a85fc742690d006928d3bf50927d6cfcc751b1ff9f476508d49a843d3091b2"
HELPER_PARENT_SHA256 = "ada453372ca46d25fb296970b793fd2d0b76870c1cfc7591a208161858171b55"
HELPER_SIGNER_THUMBPRINT = "2B93182B3874435C20C7DE03523C350EAC0C0275"
PARENT_SIGNER_THUMBPRINT = "2B93182B3874435C20C7DE03523C350EAC0C0275"
HELPER_PARENT_PATH = r"C:\Program Files\WindowsApps\OpenAI.Codex_26.1209.5187.0_x64__2p2nqsd0c76g0\app\ChatGPT.exe"
SYSTEM_APPS = {
    "searchapp.exe", "shellexperiencehost.exe", "textinputhost.exe",
    "startmenuexperiencehost.exe", "systemsettings.exe", "explorer.exe",
}
APP_LOCATIONS = {
    "chrome.exe": r"google\chrome\application\chrome.exe",
    "msedge.exe": r"microsoft\edge\application\msedge.exe",
    "onedrive.exe": r"microsoft onedrive\onedrive.exe",
    "copilotapp.exe": r"microsoft\copilot\application\copilotapp.exe",
    "winword.exe": r"microsoft office\root\office16\winword.exe",
    "adsso.exe": r"autodesk\autodesk adsso\adsso.exe",
    "adskaccessuihost.exe": r"autodesk\adodis\v1\setup\ui-launcher\adskaccessuihost.exe",
}


def normalized(path):
    return ntpath.normcase(ntpath.normpath(path)) if path and ntpath.isabs(path) else ""


def reviewed_path(name, path, evidence, proc=None, processes=None):
    if not path or ntpath.basename(path) != name:
        return False
    windows = normalized(os.environ.get("SystemRoot", r"C:\Windows"))
    roots = [normalized(os.environ.get(key, default)) for key, default in (
        ("ProgramFiles", r"C:\Program Files"), ("ProgramFiles(x86)", r"C:\Program Files (x86)"))]
    if name in SYSTEM_APPS:
        return (path in (windows + "\\" + name, windows + "\\system32\\" + name)
                or path.startswith(windows + "\\systemapps\\")
                or path == windows + r"\immersivecontrolpanel\systemsettings.exe")
    if name in APP_LOCATIONS:
        return any(path == root + "\\" + APP_LOCATIONS[name] for root in roots)
    if name == "msedgewebview2.exe":
        return any(re.fullmatch(re.escape(root + "\\microsoft\\edgewebview\\application\\")
                                + r"[0-9.]+\\msedgewebview2\.exe", path) for root in roots)
    if name == "chatgpt.exe":
        return any(re.fullmatch(re.escape(root + "\\windowsapps\\openai.codex_")
                                + r"[0-9.]+_x64__[a-z0-9]+\\app\\chatgpt\.exe", path) for root in roots)
    if name != "codex-computer-use-swift.exe" or not proc or not processes:
        return False
    expected = normalized(os.path.join(os.environ.get("LOCALAPPDATA", ""), r"OpenAI\Codex\runtimes\cua_node\0ee090206302a6d4\bin\node_modules\@oai\sky\bin\windows\swift\x64\codex-computer-use-swift.exe"))
    parent = processes.get(proc.get("parent"), {})
    return (bool(expected) and path == expected == normalized(evidence.get("helper_path"))
            and normalized(parent.get("path")) == normalized(HELPER_PARENT_PATH)
            and parent.get("session") == proc.get("session")
            and bool(parent.get("started")) and bool(proc.get("started"))
            and parent["started"] <= proc["started"]
            and evidence.get("helper_signature") == "Valid"
            and evidence.get("parent_signature") == "Valid"
            and evidence.get("helper_thumbprint") == HELPER_SIGNER_THUMBPRINT
            and evidence.get("parent_thumbprint") == PARENT_SIGNER_THUMBPRINT
            and (evidence.get("parent_sha256") or "").lower() == HELPER_PARENT_SHA256
            and (evidence.get("helper_sha256") or "").lower() == HELPER_SHA256)


def evaluate(resources, before, after, evidence):
    reasons = []
    if len(resources) != 2 or any(index != "0" or mode != "WDDM" or int(driver.split(".")[0]) < 580
                                 or int(memory) < MIN_FREE_MIB or not 0 <= int(util) <= 100
                                 for index, mode, driver, memory, util in resources):
        reasons.append("WDDM/driver, free-memory floor, or utilization telemetry check failed")
    if before != after:
        reasons.append("NVIDIA client snapshot changed during review")

    samples = evidence["samples"]
    active_compute = set()
    activity = []
    valid_samples = []
    for sample in samples:
        valid = [row for row in sample if row["status"] in (0, 1)
                 and math.isfinite(row["value"]) and 0 <= row["value"] <= 100]
        valid_samples.append(valid)
        for row in valid:
            if row["engine"].lower().startswith(("cuda", "compute")) and row["value"] > 0:
                active_compute.add(row["pid"])
                activity.append(row)
    if len(samples) != 3 or any(not sample for sample in valid_samples):
        reasons.append("Windows engine evidence unavailable")
    if any(row["engine"].lower().startswith(("cuda", "compute")) and row not in valid
           for sample, valid in zip(samples, valid_samples) for row in sample):
        reasons.append("Invalid CUDA or compute counter evidence")
    if active_compute:
        reasons.append("Active CUDA or compute engine activity")

    processes = {row["pid"]: row for row in evidence["processes"]}
    reviewed, rejected = [], []
    for pid, client in sorted(after.items()):
        kind, nvidia_path = client
        proc = processes.get(pid, {})
        name = proc.get("name", "").lower()
        path = normalized(proc.get("path"))
        covered = len(valid_samples) == 3 and all(
            REQUIRED_COMPUTE_ENGINES.issubset({row["engine"].lower() for row in sample if row["pid"] == pid})
            for sample in valid_samples
        )
        detail = None
        if kind not in ("G", "C+G"):
            detail = f"Compute-only or unknown NVIDIA context: {kind}"
        elif not proc or proc["session"] != evidence["session"]:
            detail = "Missing process identity or another Windows session"
        elif not covered or pid in active_compute:
            detail = "Active compute or insufficient per-process engine evidence"
        elif name == "dwm.exe" and not path and not normalized(nvidia_path):
            parent = processes.get(proc["parent"], {})
            desktop = (parent.get("name", "").lower() == "winlogon.exe"
                       and parent.get("session") == proc["session"]
                       and parent.get("started", "~") <= proc["started"]
                       and evidence["dwm_signature"] == "Valid"
                       and (evidence.get("dwm_signer") or "").startswith("CN=Microsoft Windows,")
                       and any(row["pid"] == pid and row["engine"].lower() == "3d"
                               for sample in valid_samples for row in sample))
            if not desktop:
                detail = "Protected DWM identity could not be corroborated"
            else:
                reviewed.append({"pid": pid, "name": name, "type": kind, "identity": "protected DWM",
                                 "parent_pid": proc["parent"], "session": proc["session"]})
                continue
        elif not path or path != normalized(nvidia_path) or not reviewed_path(name, path, evidence, proc, processes):
            detail = "Unreviewed or inconsistent executable path"
        row = {"pid": pid, "name": name, "path": path, "nvidia_path": nvidia_path, "type": kind}
        if detail:
            rejected.append(row | {"reason": detail})
        else:
            reviewed.append(row)
    if rejected:
        reasons.append("One or more GPU clients failed review")
    return {"reasons": reasons, "reviewed": reviewed, "rejected": rejected,
            "active_compute_samples": activity,
            "graphics_activity_samples": [row for sample in valid_samples for row in sample
                                          if row["pid"] in after and row["value"] > 0
                                          and row["engine"].lower().startswith(("3d", "graphics"))]}


def capture_evidence(out, dump):
    evidence_path = Path(__file__).with_name("wddm_evidence_v5_helper_r2.ps1")
    pwsh = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    environment = os.environ.copy()
    environment["PSModulePath"] = str(pwsh.parent / "Modules")
    capture = subprocess.run([str(pwsh), "-NoProfile", "-NonInteractive", "-File", str(evidence_path)],
                             capture_output=True, text=True, timeout=45, env=environment)
    dump(out / "telemetry_process.json", { "actual_exit": capture.returncode, "stderr": capture.stderr })
    if capture.returncode:
        raise RuntimeError(f"WDDM evidence capture failed: {capture.stderr}")
    return json.loads(capture.stdout)


def inspect(smi, out, dump):
    receipt = {"version": 5, "minimum_free_mib": MIN_FREE_MIB,
               "aggregate_utilization_policy": "recorded for context, not a workload classification",
               "required_compute_engines": sorted(REQUIRED_COMPUTE_ENGINES),
               "exclusive_gpu_ownership_proven": False}

    def nvidia(args):
        result = smi(args)
        if result.get("exit") != 0:
            raise RuntimeError(f"NVIDIA query failed: {result}")
        return result["stdout"]

    def resource():
        rows = list(csv.reader(nvidia([
            "--query-gpu=index,driver_model.current,driver_version,memory.free,utilization.gpu",
            "--format=csv,noheader,nounits",
        ]).splitlines(), skipinitialspace=True))
        if len(rows) != 1:
            raise RuntimeError("Expected exactly one NVIDIA GPU")
        return [value.strip() for value in rows[0]]

    def clients():
        xml = ET.fromstring(nvidia(["-q", "-x"]))
        nodes = xml.findall("gpu")
        if len(nodes) != 1 or nodes[0].find("processes") is None:
            raise RuntimeError("NVIDIA process evidence incomplete")
        records = {}
        processes = nodes[0].find("processes")
        if (processes.text or "").strip() or any(node.tag != "process_info" for node in processes):
            raise RuntimeError("NVIDIA process evidence contains unclassified entries")
        for node in nodes[0].findall("processes/process_info"):
            pid = int(node.findtext("pid"))
            if pid <= 0 or pid in records:
                raise RuntimeError("Ambiguous NVIDIA process identity")
            records[pid] = (node.findtext("type"), node.findtext("process_name"))
        return records

    try:
        first = resource()
        receipt["resources"] = [first]
        before = clients()
        receipt["nvidia_clients_before"] = before
        evidence = capture_evidence(out, dump)
        after = clients()
        receipt["nvidia_clients_after"] = after
        receipt["resources"].append(resource())
        receipt["sample_process_ids"] = [sorted({row["pid"] for row in sample}) for sample in evidence["samples"]]
        receipt["engine_samples"] = [[row for row in sample if row["pid"] in after or
                                      (row["engine"].lower().startswith(("cuda", "compute")) and row["value"] > 0)]
                                     for sample in evidence["samples"]]
        receipt["windows_client_identities"] = [row for row in evidence["processes"] if row["pid"] in after]
        dwm_parents = {row["parent"] for row in receipt["windows_client_identities"]
                       if row["name"].lower() == "dwm.exe"}
        receipt["dwm_parent_identities"] = [row for row in evidence["processes"] if row["pid"] in dwm_parents]
        receipt["dwm_signature"] = [evidence["dwm_signature"], evidence["dwm_signer"]]
        receipt.update(evaluate(receipt["resources"], before, after, evidence))
        if receipt["reasons"]:
            raise RuntimeError("; ".join(receipt["reasons"]))
        receipt["accepted"] = True
    except Exception as error:
        receipt["accepted"] = False
        receipt["failure"] = str(error)
        raise
    finally:
        dump(out / "gpu_guard_v5.json", receipt)
