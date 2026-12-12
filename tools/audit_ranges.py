"""Reconcile x64 PE exception ranges with the primary Ghidra export and recover extra code."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

from decompile_install import CACHE, DEST, ROOT, SCRIPTS

sys.path.insert(0, str(CACHE / "tools/geometry-python"))
import pefile


def extract_ranges(path):
    with pefile.PE(str(path), fast_load=True) as image:
        if image.FILE_HEADER.Machine != 0x8664:
            return {}
        directory = image.OPTIONAL_HEADER.DATA_DIRECTORY[3]
        base = image.OPTIONAL_HEADER.ImageBase
        if not directory.Size:
            return {}
        data = image.get_data(directory.VirtualAddress, directory.Size)
        return {base + begin: base + end for begin, end, unwind in struct.iter_unpack("<III", data)
                if 0 < begin < end <= image.OPTIONAL_HEADER.SizeOfImage and unwind}


def export(out, module):
    env = os.environ.copy()
    env["JAVA_HOME"] = str(next((CACHE / "tools").glob("jdk*/bin/java.exe")).parents[1])
    env["PATH"] = str(Path(env["JAVA_HOME"]) / "bin") + os.pathsep + env["PATH"]
    env["GHIDRA_HEADLESS_MAXMEM"] = "1200M"
    ghidra = next((CACHE / "tools").glob("ghidra*/support/analyzeHeadless.bat"))
    args = [ghidra, out / "ghidra", "Program", "-process", module, "-readOnly", "-noanalysis",
            "-max-cpu", "2", "-scriptPath", SCRIPTS, "-postScript", "ExtraRanges.java", out]
    with (out / "extra.log").open("wb") as file:
        subprocess.run(args, stdout=file, stderr=subprocess.STDOUT, env=env, check=True)


def table_shape(image, row):
    """Recognize a sequence of code RVAs optionally followed by byte-sized selectors."""
    if row["status"] not in ("undecoded", "failed"):
        return None
    address = int(row["address"], 16)
    size = int(row["end"], 16) - address
    content = image.get_data(address - image.OPTIONAL_HEADER.ImageBase, size)
    if len(content) != size:
        return None
    def code_rva(offset):
        if offset + 4 > size:
            return False
        value, = struct.unpack_from("<I", content, offset)
        section = image.get_section_by_rva(value)
        return bool(section and section.Characteristics & 0x20000000)

    cursor = total_entries = total_selectors = padding = 0
    while cursor < size:
        start = cursor
        while code_rva(cursor):
            cursor += 4
        count = (cursor - start) // 4
        if count < 2:
            return None
        total_entries += count
        while cursor < size:
            # A final selector followed by a 3-byte NOP may also look like a small RVA.
            if (cursor % 4 == 0 and code_rva(cursor) and code_rva(cursor + 4)
                    and not content.startswith(b"\x0f\x1f\x00", cursor + 1)):
                break
            alignment = (-cursor) % 4
            nop = {2: b"\x66\x90", 3: b"\x0f\x1f\x00"}.get(alignment)
            if nop and content.startswith(nop, cursor) and (
                    cursor + alignment == size or code_rva(cursor + alignment)):
                cursor += alignment
                padding += alignment
                break
            if content[cursor] >= count:
                return None
            cursor += 1
            total_selectors += 1
    return total_entries, total_selectors, padding


def audit(out, run):
    info = json.loads((out / "result.json").read_bytes())
    source = ROOT / info["path"]
    if hashlib.sha256(source.read_bytes()).hexdigest() != info["sha256"]:
        raise ValueError(f"Image changed: {source}")
    ranges = extract_ranges(source)
    with (out / "functions.tsv").open(encoding="utf-8") as file:
        starts = {int(row["address"], 16) for row in csv.DictReader(file, delimiter="\t")}
    missing = sorted(ranges.keys() - starts)
    manifest = "".join(f"{p:x}\t{ranges[p]:x}\n" for p in missing)
    plan = out / "missing.tsv"
    if not plan.exists() or plan.read_text() != manifest:
        plan.write_text(manifest)
    extra = out / "extra.tsv"
    if missing and run and not extra.exists():
        export(out, source.name)
    records = []
    if extra.exists():
        with extra.open(encoding="utf-8") as file:
            records = list(csv.DictReader(file, delimiter="\t"))
        if [(int(r["address"], 16), int(r["end"], 16)) for r in records] != [(p, ranges[p]) for p in missing]:
            raise ValueError(f"Incomplete supplemental pass for {source.name}")
        extra_starts = [int(r["address"], 16) for r in records if r["status"] == "ok"]
        with (out / "extra.c").open("rb") as stream:
            headings = [int(match[1], 16) for line in stream
                        if (match := re.fullmatch(rb"/\* ([a-fA-F0-9]+) \*/\r?\n", line))]
        if headings != extra_starts:
            raise ValueError(f"Mismatch between extra.tsv and extra.c for {source.name}")
        known = starts.union(extra_starts)
        unknown = [r for r in records if r["status"] == "contained" and int(r["parent"], 16) not in known]
        if unknown:
            raise ValueError(f"{source.name}: missing {len(unknown)} parent records, first {unknown[0]}")
    counts = Counter(r["status"] for r in records)
    tables = []
    with pefile.PE(str(source), fast_load=True) as image:
        for r in records:
            shape = table_shape(image, r)
            if shape:
                tables.append([r["address"], r["end"], *shape])
    if records:
        with (out / "tables.tsv").open("w", newline="") as file:
            writer = csv.writer(file, delimiter="\t")
            writer.writerow(["address", "end", "code_rvas", "byte_selectors", "padding_bytes"])
            writer.writerows(tables)
    return dict(module=source.name, ranges=len(ranges), primary=len(ranges) - len(missing),
                contained=counts["contained"], additional=counts["ok"],
                tables=len(tables), unresolved=len(missing) - counts["ok"] - counts["contained"] - len(tables))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--module", default="*")
    args = parser.parse_args()
    outputs = [m.parent for m in sorted((DEST / "native").glob(args.module + "-*/counts.txt"))
               if (m.parent / "result.json").exists() and not (m.parent / "ghidra/Program.lock").exists()]
    errors = 0
    for folder in outputs:
        try:
            row = audit(folder, args.export)
            (folder / "ranges.json").write_text(json.dumps(row, indent=2))
            print(row, flush=True)
        except Exception as error:
            print(folder.name, error, flush=True)
            errors += 1
    if errors:
        raise SystemExit(f"Range audit failed on {errors} modules")
    results = [json.loads(p.read_bytes()) for p in sorted((DEST / "native").glob("*/ranges.json"))]
    if results:
        with (DEST / "ranges.csv").open("w", newline="", encoding="utf-8-sig") as file:
            writer = csv.DictWriter(file, fieldnames=results[0].keys())
            writer.writeheader()
            writer.writerows(results)


if __name__ == "__main__":
    main()
