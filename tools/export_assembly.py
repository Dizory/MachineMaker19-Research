"""Export an independent machine-code listing for each distinct native image."""
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

from decompile_install import DEST, ROOT


def main():
    dumpbin = shutil.which("dumpbin")
    if not dumpbin:
        studio = Path(os.environ["ProgramFiles(x86)"], "Microsoft Visual Studio")
        dumpbin = next(studio.glob("*/*/VC/Tools/MSVC/*/bin/Hostx64/x64/dumpbin.exe"))
    with (DEST / "inventory.csv").open(encoding="utf-8-sig") as file:
        rows = {r["sha256"]: r for r in csv.DictReader(file) if r["kind"] == "native"}
    for digest, row in rows.items():
        path = ROOT / row["path"]
        out = DEST / "assembly" / (path.name + "-" + digest[:12])
        out.mkdir(exist_ok=True, parents=True)
        marker = out / "result.json"
        listing = out / "listing.asm"
        if marker.is_file() and json.loads(marker.read_bytes())["bytes"] == listing.stat().st_size:
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Image changed: {path}")
        with (out / "run.log").open("wb") as stream:
            subprocess.run([dumpbin, "/nologo", "/disasm", "/out:" + str(listing), path],
                           stdout=stream, stderr=subprocess.STDOUT, check=True)
        with listing.open("rb") as stream:
            if not any(b": " in line and line.lstrip()[:1] in b"0123456789ABCDEF" for line in stream):
                raise RuntimeError(f"Empty instruction listing: {listing}")
        marker.write_text(json.dumps(dict(path=row["path"], sha256=digest, bytes=listing.stat().st_size)))
        print(path.name, listing.stat().st_size, flush=True)


if __name__ == "__main__":
    main()
