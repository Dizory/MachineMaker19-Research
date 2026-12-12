"""Inventory one installed MachineMaker tree and decompile each distinct PE image."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys


ROOT = Path(os.environ["ProgramData"]) / "Sprut Technology/SprutCAM/Version 19/MachineMaker"
CACHE = Path(os.environ["LOCALAPPDATA"]) / "MachineModelResearch"
DEST = CACHE / "full-v19"
component = os.environ.get("MM19_COMPONENT")
if component in ("support-bundle", "uploader-bundle"):
    DEST = DEST / component
    ROOT = DEST / "files"
SCRIPTS = Path(__file__).resolve().parent


def image_kind(data):
    if data[:2] != b"MZ" or len(data) < 64:
        return "data"
    pe = struct.unpack_from("<I", data, 60)[0]
    if data[pe:pe+4] != b"PE\0\0":
        return "data"
    opt = pe + 24
    dirs = opt + (112 if struct.unpack_from("<H", data, opt)[0] == 0x20b else 96)
    if struct.unpack_from("<I", data, dirs - 4)[0] > 14 and all(struct.unpack_from("<II", data, dirs + 14*8)):
        return "managed"
    return "native"


def inventory():
    rows = []
    for path in sorted(ROOT.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            rows.append(dict(path=path.relative_to(ROOT).as_posix(), kind=image_kind(data),
                             bytes=len(data), sha256=hashlib.sha256(data).hexdigest()))
    DEST.mkdir(parents=True, exist_ok=True)
    with (DEST / "inventory.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def process_nested(component):
    env = dict(os.environ, MM19_COMPONENT=component)
    for tool, args in [("decompile_install.py", ["inventory"]), ("decompile_install.py", ["managed"]),
                       ("audit_managed.py", []), ("coverage_report.py", [])]:
        subprocess.run([sys.executable, "-B", SCRIPTS / tool, *args], env=env, check=True)


def run(kind, modules, large=False):
    with (DEST / "inventory.csv").open(encoding="utf-8-sig") as f:
        rows = {r["sha256"]: r for r in csv.DictReader(f) if r["kind"] == kind}
    spy = next((CACHE / "ilspy").rglob("ilspycmd.exe"))
    ghidra = next((CACHE / "tools").glob("ghidra*/support/analyzeHeadless.bat"))
    env = os.environ.copy()
    env["JAVA_HOME"] = str(next(p for p in (CACHE / "tools").glob("jdk*") if p.is_dir()))
    env["PATH"] = str(Path(env["JAVA_HOME"]) / "bin") + os.pathsep + env["PATH"]
    env["DOTNET_PROCESSOR_COUNT"] = "3"
    managed = ROOT / "MachineMaker_Data/Managed"
    order = {name.casefold(): i for i, name in enumerate(modules)}
    for r in sorted(rows.values(), key=lambda v: (order.get(Path(v["path"]).name.casefold(), 0), int(v["bytes"]))):
        path = ROOT / r["path"]
        if order and path.name.casefold() not in order:
            continue
        out = DEST / kind / (path.name + "-" + r["sha256"][:12])
        out.mkdir(parents=True, exist_ok=True)
        marker = out / "result.json"
        if marker.is_file():
            saved = json.loads(marker.read_text())
            if saved["status"] == "ok":
                continue
            if saved.get("functions_failed") and (out / "ghidra/Program.gpr").exists():
                print(f"Existing analysis for {path.name}. See coverage.csv and repair_native.py.", flush=True)
                continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != r["sha256"]:
            raise RuntimeError(f"Image changed: {path}")
        if kind == "managed":
            args = [spy, "-p", "-r", path.parent, "-o", out / "project", path]
            if managed.is_dir() and managed != path.parent:
                args[2:2] = ["-r", managed]
        else:
            project = out / "ghidra"
            project.mkdir(exist_ok=True)
            args = [ghidra, project, "Program", "-import", path, "-overwrite", "-max-cpu", "3",
                    "-scriptPath", SCRIPTS]
            if large:
                env["GHIDRA_HEADLESS_MAXMEM"] = "3600M"
                args.extend(["-preScript", "LargeImage.java"])
            args.extend(["-postScript", "ExportFunctions.java", out])
        print(f"Start {kind}: {path.name}", flush=True)
        with (out / "run.log").open("wb") as log:
            rc = subprocess.run([str(x) for x in args], stdout=log, stderr=subprocess.STDOUT, env=env).returncode
        report = {"path":r["path"], "sha256":r["sha256"], "exit_code":rc}
        if kind == "managed":
            report["cs_files"] = sum(1 for _ in (out / "project").rglob("*.cs"))
            good = any((out / "project").glob("*.csproj")) and report["cs_files"] > 0
        else:
            report["large_image"] = large
            counts = out / "counts.txt"
            good = counts.is_file()
            if good:
                report["functions_ok"], report["functions_failed"] = map(int, counts.read_text().split())
                good = report["functions_ok"] > 0 and not report["functions_failed"]
        report["status"] = "ok" if rc == 0 and good else "review"
        marker.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"{report['status']}: {path.name}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("inventory", "managed", "native"))
    parser.add_argument("--module", action="append", default=[], help="Process only this filename (repeatable)")
    parser.add_argument("--large", action="store_true", help="Use the memory-limited analysis profile for large PE images")
    args = parser.parse_args()
    if args.stage == "inventory":
        inventory()
    else:
        run(args.stage, args.module, args.large)
