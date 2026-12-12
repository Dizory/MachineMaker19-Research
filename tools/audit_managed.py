"""Export managed IL and compare the listing to the installed MethodDef table."""
import csv
import hashlib
import json
import os
import re
import subprocess

from decompile_install import CACHE, DEST, ROOT


def main():
    spy = next((CACHE / "ilspy").rglob("ilspycmd.exe"))
    env = dict(os.environ, DOTNET_PROCESSOR_COUNT="2")
    with (DEST / "inventory.csv").open(encoding="utf-8-sig") as file:
        rows = {r["sha256"]: r for r in csv.DictReader(file) if r["kind"] == "managed"}
    for digest, row in rows.items():
        path = ROOT / row["path"]
        out = DEST / "managed" / (path.name + "-" + digest[:12])
        report = out / "il-audit.json"
        if report.exists() and json.loads(report.read_bytes())["status"] == "ok":
            continue
        out.mkdir(exist_ok=True, parents=True)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Image changed: {path}")
        table = out / "methods.tsv.txt"
        listing = out / "listing.il"
        with (out / "il.log").open("wb") as errors:
            for options, target in [(["--dump-table", "MethodDef"], table), (["-il"], listing)]:
                with target.open("wb") as stream:
                    subprocess.run([spy, *options, path], env=env, stdout=stream, stderr=errors, check=True)
        entries = re.findall(rb"^\s*\d+\s+0x06[0-9A-Fa-f]{6}\s+(0x[0-9A-Fa-f]+)", table.read_bytes(), re.M)
        with listing.open("rb") as stream:
            listed = sum(line.lstrip().startswith(b".method ") for line in stream)
        status = "ok" if len(entries) == listed and listing.stat().st_size else "review"
        report.write_text(json.dumps(dict(sha256=digest, method_defs=len(entries),
            with_rva=sum(int(e, 16) != 0 for e in entries), listed=listed, status=status), indent=2))
        print(status, path.name, listed, flush=True)


if __name__ == "__main__":
    main()
