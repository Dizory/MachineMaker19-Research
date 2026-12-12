"""Build a cross-module IL lookup table and check every listing has complete method delimiters."""
import csv
import json
from pathlib import Path

from decompile_install import DEST


def methods(path):
    start = None
    rva = ""
    with path.open(encoding="utf-8-sig", errors="replace") as stream:
        for line_no, line in enumerate(stream, 1):
            text = line.lstrip()
            if text.startswith(".method "):
                if start is not None:
                    raise ValueError(f"Unclosed method at {path}:{start}")
                start = line_no
                rva = ""
            elif text.startswith("// Method begins at RVA"):
                rva = text.split()[-1]
            elif text.startswith("} // end of method "):
                if start is None:
                    raise ValueError(f"Missing declaration at {path}:{line_no}")
                name = text.removeprefix("} // end of method ").strip()
                yield (name, rva, start, line_no)
                start = None
    if start is not None:
        raise ValueError(f"Truncated IL at {path}:{start}")


def main():
    target = DEST / "managed-methods.csv"
    temporary = target.with_suffix(".tmp")
    total = 0
    with temporary.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["module", "method", "rva", "first_line", "last_line", "listing"])
        for base in (DEST, DEST / "support-bundle", DEST / "uploader-bundle"):
            for listing in sorted((base / "managed").glob("*/listing.il")):
                marker = json.loads(listing.with_name("il-audit.json").read_bytes())
                info = json.loads(listing.with_name("result.json").read_bytes())
                output_path = listing.relative_to(DEST).as_posix()
                module = Path(info["path"]).name
                count = 0
                for record in methods(listing):
                    writer.writerow([module, *record, output_path])
                    count += 1
                if count != marker["method_defs"]:
                    raise ValueError(f"Method count mismatch for {listing}")
                total += count
    temporary.replace(target)
    print(f"{total} methods indexed")


if __name__ == "__main__":
    main()
