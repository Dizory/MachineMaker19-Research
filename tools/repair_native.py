"""Revisit failed Ghidra functions without reanalyzing completed functions."""
import argparse
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess

from decompile_install import CACHE, DEST, SCRIPTS


def repair(out, dispatch=False):
    marker = out / "result.json"
    result = json.loads(marker.read_bytes())
    if not result.get("functions_failed"):
        return
    with (out / "functions.tsv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    ghidra = next((CACHE / "tools").glob("ghidra*/support/analyzeHeadless.bat"))
    env = os.environ.copy()
    env["JAVA_HOME"] = str(next((CACHE / "tools").glob("jdk*/bin/java.exe")).parents[1])
    env["PATH"] = str(Path(env["JAVA_HOME"]) / "bin") + os.pathsep + env["PATH"]
    if dispatch and Path(result["path"]).name != "mono-2.0-bdwgc.dll":
        raise ValueError("This supplemental pass is specific to the Mono runtime")
    env["GHIDRA_HEADLESS_MAXMEM"] = "1152M"
    script = "MonoDispatch.java" if dispatch else "RetryFunctions.java"
    with (out / ("dispatch.log" if dispatch else "repair.log")).open("wb") as stream:
        subprocess.run([ghidra, out / "ghidra", "Program", "-process", Path(result["path"]).name,
                        "-noanalysis", "-readOnly", "-scriptPath", SCRIPTS, "-postScript",
                        script, out], stdout=stream, stderr=subprocess.STDOUT, env=env, check=True)
    if dispatch:
        if not (out / "dispatch/regions.tsv").is_file():
            raise RuntimeError("Missing Mono regions, see dispatch.log")
        return
    if not (out / "repair").is_dir():
        raise RuntimeError(f"No retry outputs for {out.name}. See repair.log")
    for row in rows:
        if row["status"] != "failed":
            continue
        address = row["address"]
        versions = [out / "repair" / f"{address}.{style}.c" for style in ("conservative", "normalize")]
        code = next((p for p in versions if p.is_file()), None)
        if code:
            row.update(status="ok", diagnostic="retry: " + code.name)
    # Keep the original export and regenerate the combined listing from it. A retry is idempotent.
    original = out / "listing.initial.c"
    listing = out / "listing.c"
    if not original.exists():
        os.link(listing, original)
    temporary = listing.with_suffix(".tmp")
    shutil.copyfile(original, temporary)
    with temporary.open("ab") as stream:
        for row in rows:
            if row["diagnostic"].startswith("retry: "):
                stream.write(f"\n/* {row['address']} */\n".encode("ascii"))
                stream.write((out / "repair" / row["diagnostic"][7:]).read_bytes())
    temporary.replace(listing)
    index = out / "functions.tsv"
    with index.with_suffix(".tmp").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    index.with_suffix(".tmp").replace(index)
    ok = sum(r["status"] == "ok" for r in rows)
    failed = len(rows) - ok
    result.update(functions_ok=ok, functions_failed=failed, status="review" if failed else "ok")
    (out / "counts.txt").write_text(f"{ok}\t{failed}\n")
    marker.with_suffix(".tmp").write_text(json.dumps(result, indent=2))
    marker.with_suffix(".tmp").replace(marker)
    print(out.name, ok, failed, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module", default="*")
    parser.add_argument("--mono-dispatch", action="store_true")
    args = parser.parse_args()
    module = "mono-2.0-bdwgc.dll" if args.mono_dispatch else args.module
    for path in sorted((DEST / "native").glob(module + "-*/result.json")):
        repair(path.parent, args.mono_dispatch)
