"""Build a byte-offset index into the main and supplemental native listings."""
import csv
import json
import mmap
import re
from collections import Counter

from decompile_install import DEST


def blocks(path):
    if not path.stat().st_size:
        return
    with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        current = None
        for match in re.finditer(rb"^/\* ([a-fA-F0-9]+) \*/\r?\n", data, re.MULTILINE):
            if current:
                yield current[1].decode(), current.start(), match.start(), data[current.end():match.start()]
            current = match
        if current:
            yield current[1].decode(), current.start(), len(data), data[current.end():]


def emit(directory, module, index, listing, writer, totals):
    path = directory / listing
    with (directory / index).open(encoding="utf-8", newline="") as stream:
        entries = {int(row["address"], 16): row for row in csv.DictReader(stream, delimiter="\t")
                   if row["status"] in ("ok", "failed") and (index == "functions.tsv" or row["status"] == "ok")}
    for address, offset, end, body in blocks(path):
        row = entries.pop(int(address, 16))
        if row["status"] != "ok" or not body.strip():
            raise ValueError(f"{module} invalid block at {address}")
        warnings = body.count(b"WARNING:")
        bad = b"halt_baddata(" in body
        indirect = b"Could not recover jumptable" in body
        totals[listing] += 1
        totals["with_warnings"] += bool(warnings)
        totals["halt_baddata"] += bad
        totals["unrecovered_jumptable"] += indirect
        writer.writerow([module, address, row.get("name", ""), "ok", path.relative_to(DEST).as_posix(),
                         offset, end - offset, warnings, int(bad), int(indirect)])
    for row in entries.values():
        if row["status"] != "failed":
            raise ValueError(f"{module} missing block {row['address']}")
        totals["failed"] += 1
        writer.writerow([module, row["address"], row["name"], "failed", "", "", "", "", "", ""])


def main():
    index = DEST / "native-functions.csv"
    all_totals = Counter()
    dirs = sorted(p.parent for p in (DEST / "native").glob("*/result.json"))
    with index.with_suffix(".tmp").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["module", "address", "name", "status", "listing", "offset", "bytes", "warnings",
                         "halt_baddata", "unrecovered_jumptable"])
        for directory in dirs:
            info = json.loads((directory / "result.json").read_bytes())
            if info.get("exit_code") != 0 or (directory / "ghidra/Program.lock").exists():
                raise ValueError(f"Incomplete {directory}")
            module = info["path"].replace(chr(92), "/").split("/")[-1]
            totals = Counter()
            emit(directory, module, "functions.tsv", "listing.c", writer, totals)
            if (directory / "extra.tsv").exists():
                emit(directory, module, "extra.tsv", "extra.c", writer, totals)
            if totals["listing.c"] != info["functions_ok"] or totals["failed"] != info["functions_failed"]:
                raise ValueError(module)
            (directory / "index.json").write_text(json.dumps(totals, indent=2))
            all_totals.update(totals)
    index.with_suffix(".tmp").replace(index)
    print(len(dirs), dict(all_totals))


if __name__ == "__main__":
    main()
