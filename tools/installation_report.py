"""Verify original and unpacked files and publish only compact per-module metrics."""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from decompile_install import DEST, ROOT, SCRIPTS


def read_csv(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def verify_inventory(directory, source):
    inventory = {row["path"]: row for row in read_csv(directory / "inventory.csv")}
    actual = {p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file()}
    if actual != inventory.keys():
        raise ValueError(f"{directory.name}: file set changed {actual ^ inventory.keys()}")
    for path, row in inventory.items():
        data = (source / path).read_bytes()
        if len(data) != int(row["bytes"]) or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"File changed: {path}")
    print(directory.name, len(actual), "verified")
    return {r["sha256"] for r in inventory.values() if r["kind"] != "data"}


def summary():
    rows = []
    counts = Counter()
    for directory, root in [(DEST, ROOT), (DEST / "support-bundle", DEST / "support-bundle/files"),
                            (DEST / "uploader-bundle", DEST / "uploader-bundle/files")]:
        hashes = verify_inventory(directory, root)
        coverage = read_csv(directory / "coverage.csv")
        if len(coverage) != len(hashes) or {r["sha256"] for r in coverage} != hashes:
            raise ValueError(f"Coverage mismatch {directory}")
        for item in coverage:
            if item["status"] not in ("ok", "documented"):
                raise ValueError(f"Unfinished {item['paths']}")
            kind = item["kind"]
            out, = (directory / kind).glob("*-" + item["sha256"][:12])
            row = dict(source=directory.name, kind=kind, paths=item["paths"], sha256=item["sha256"],
                       status=item["status"])
            if kind == "managed":
                report = json.loads((out / "il-audit.json").read_bytes())
                row.update(csharp=int(item["csharp_files"]), methods=int(item["method_defs"]),
                           with_rva=int(report["with_rva"]))
            else:
                asm, = (directory / "assembly").glob("*-" + item["sha256"][:12])
                disasm = json.loads((asm / "result.json").read_bytes())
                if disasm["sha256"] != item["sha256"] or not disasm["bytes"] or (
                        asm / "listing.asm").stat().st_size != disasm["bytes"]:
                    raise ValueError(f"Invalid assembly export {asm}")
                stats = Counter(json.loads((out / "index.json").read_bytes()))
                ranges = json.loads((out / "ranges.json").read_bytes())
                if (int(item["unresolved"]) or ranges["unresolved"] or stats["extra.c"] != ranges["additional"]
                        or stats["listing.c"] != int(item["c_functions"])
                        or stats["failed"] != int(item["failed_functions"])
                        or sum(ranges[k] for k in ("primary", "contained", "additional", "tables")) != ranges["ranges"]):
                    raise ValueError(f"Unresolved entries {out}")
                row.update(main_c=stats["listing.c"], failed=stats["failed"], extra_c=stats["extra.c"],
                           warnings=stats["with_warnings"], halt_baddata=stats["halt_baddata"],
                           indirect=stats["unrecovered_jumptable"], ranges=ranges["ranges"],
                           primary=ranges["primary"], contained=ranges["contained"], tables=ranges["tables"],
                           reviewed=item["reviewed"])
            rows.append(row)
            counts.update({k: v for k, v in row.items() if isinstance(v, int)})
    for index, count in [("managed-methods.csv", counts["methods"]),
                         ("native-functions.csv", counts["main_c"] + counts["failed"] + counts["extra_c"])]:
        with (DEST / index).open(encoding="utf-8-sig", newline="") as stream:
            if sum(1 for _ in csv.reader(stream)) != count + 1:
                raise ValueError(f"Index length mismatch {index}")
    print(dict(counts))
    return rows


if __name__ == "__main__":
    records = summary()
    target = SCRIPTS.parent / "module-coverage.csv"
    fields = list(dict.fromkeys(k for row in records for k in row))
    with target.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted(records, key=lambda r: (r["source"], r["kind"], r["paths"])))
