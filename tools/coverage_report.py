"""Verify exported artifacts against the installation inventory and write a coverage ledger."""
import csv
import json
import mmap
import re
from collections import Counter
import sys

from decompile_install import CACHE, DEST, ROOT


def read_marker(path):
    return json.loads(path.read_bytes()) if path.is_file() else {}


def outside_listing(directory, address, digest):
    if address == "18176b9e0":
        proof = read_marker(DEST / "unity-copy.json")
        if proof.get("sha256") == digest and proof.get("verified") == 540:
            return "manual: verify_unity_copy.py"
    if address in ("00950db0", "00db1f00"):
        proof = read_marker(DEST / f"branch-{address}.json")
        if proof.get("sha256") == digest and proof.get("verified") == 160:
            return "manual: verify_osd_branch.py"
    if address in ("00596660", "00802b70", "00802900"):
        proof = read_marker(DEST / f"frame-{address}.json")
        if proof.get("sha256") == digest and proof.get("verified") == 284 and proof.get("components") == 16:
            return "manual: verify_ch_frame.py"
    if address == "1802b5740" and directory.name.startswith("mono-2.0-bdwgc.dll-"):
        parts = directory / "dispatch"
        if (parts / "regions.tsv").is_file() and (parts / "switch.tsv").is_file():
            with (parts / "regions.tsv").open() as stream:
                regions = list(csv.DictReader(stream, delimiter="\t"))
            with (parts / "switch.tsv").open() as stream:
                cases = list(csv.DictReader(stream, delimiter="\t"))
            valid = {r["region"] for r in regions if r["status"] == "ok" and
                     (parts / (r["region"] + ".c")).stat().st_size > 0}
            if len(valid) == 108 and len(cases) == 328 and all(r["target"] in valid for r in cases):
                return "split: dispatch/regions.tsv"
    records = {
        ("0064e83f", "63d0765924c6"): ("STXTReader.dll", b"TValueCollection", b"GetEnumerator"),
        ("0046e840", "a10bb7a939e3"): ("STJTReader.dll", b"GetProc", b"SetProc"),
    }
    if (address, digest[:12]) in records:
        sys.path.insert(0, str(CACHE / "tools/geometry-python"))
        import pefile
        from audit_ranges import extract_ranges
        module, left, right = records[address, digest[:12]]
        source = ROOT / "OSDMaker/bin" / module
        position = int(address, 16)
        with pefile.PE(str(source), fast_load=True) as image:
            window = image.get_data(position - image.OPTIONAL_HEADER.ImageBase - 48, 240)
        covered = any(p <= position < end for p, end in extract_ranges(source).items())
        if not covered and left in window and right in window:
            return f"data: Delphi RTTI, {left.decode()} / {right.decode()}"
    return ""


def measure(kind, digest, paths):
    directories = list((DEST / kind).glob("*-" + digest[:12]))
    row = dict(kind=kind, paths=" | ".join(paths), sha256=digest, status="pending",
               csharp_files="", method_defs="", il_declarations="", c_functions="", failed_functions="",
               reviewed="", unresolved="")
    if not directories:
        return row
    directory, = directories
    row["status"] = "incomplete"
    marker = read_marker(directory / "result.json")
    if not marker or (directory / "ghidra/Program.lock").exists():
        return row
    ok = marker["exit_code"] == 0 and marker["sha256"] == digest
    if kind == "managed":
        project = directory / "project"
        count = sum(1 for _ in project.rglob("*.cs"))
        row["csharp_files"] = count
        ok = ok and count > 0 and count == marker.get("cs_files") and any(project.glob("*.csproj"))
        il = read_marker(directory / "il-audit.json")
        if not il:
            row["status"] = "C# only" if ok else "review"
            return row
        row.update(method_defs=il["method_defs"], il_declarations=il["listed"])
        ok = ok and il["status"] == "ok" and il["sha256"] == digest and (directory / "listing.il").is_file()
    else:
        index, listing = directory / "functions.tsv", directory / "listing.c"
        if not index.is_file() or not listing.is_file():
            row["status"] = "review"
            return row
        with index.open(encoding="utf-8", newline="") as stream:
            entries = list(csv.DictReader(stream, delimiter="\t"))
        addresses = []
        if listing.stat().st_size:
            with listing.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
                addresses = [match[1].decode("ascii").lower() for match in
                             re.finditer(rb"\n/\* ([0-9a-fA-F]+) \*/\r?\n", data)]
        successes = [r["address"].lower() for r in entries if r["status"] == "ok"]
        errors = [r["address"] for r in entries if r["status"] == "failed"]
        failed = len(errors)
        reviewed = [f"{addr} {note}" for addr in errors if (note := outside_listing(directory, addr, digest))]
        row.update(c_functions=len(successes), failed_functions=failed, reviewed=" | ".join(reviewed),
                   unresolved=failed - len(reviewed))
        ok = (ok and len(successes) + failed == len(entries) and len({r["address"] for r in entries}) == len(entries)
              and sorted(successes) == sorted(addresses) and len(successes) == marker.get("functions_ok")
              and failed == len(reviewed)
              and failed == marker.get("functions_failed") and len(entries) > 0
              and (directory / "ghidra/Program.gpr").is_file())
    row["status"] = ("documented" if row["reviewed"] else "ok") if ok else "review"
    return row


def main():
    with (DEST / "inventory.csv").open(encoding="utf-8-sig") as file:
        groups = {}
        for row in csv.DictReader(file):
            if row["kind"] != "data":
                groups.setdefault((row["kind"], row["sha256"]), []).append(row["path"])
    rows = [measure(kind, digest, paths) for (kind, digest), paths in groups.items()]
    path = DEST / "coverage.csv"
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)
    print(dict(Counter((r["kind"], r["status"]) for r in rows)))
    print({col: sum(r[col] or 0 for r in rows) for col in
           ("csharp_files", "method_defs", "il_declarations", "c_functions", "failed_functions", "unresolved")})


if __name__ == "__main__":
    main()
