"""Exercise MachineCore card serialization on temporary synthetic fixed-axis drafts."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from verify_base_points import EXAMPLE, SLIDE, tetrahedron
from verify_fixed_empty import EMPTY
from verify_fixed_images import check_xml
from verify_fixed_transfer import inspect, snapshot


def bitmap():
    """A 16 by 16, 24-bit RGB test pattern with an uncompressed BMP header."""
    pixels = bytes(value for y in range(16) for x in range(16) for value in (x*16, y*16, 128))
    header = struct.pack("<2sIHHI", b"BM", 54+len(pixels), 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, 16, 16, 1, 24, 0, len(pixels), 0, 0, 0, 0)
    return header + info + pixels


def check_output(folder, report, hashes, children, fields, has_bitmap):
    xml, = folder.glob("*.xml")
    machine, = ET.parse(xml).getroot().findall("SCType[@Type='AbstractMachine']")
    if (report["nodes"] != 7 or report["axesCount"] != 6 or report["id"] != xml.stem
            or machine.get("ID") != xml.stem or machine.find("Name").get("DefaultValue") != xml.stem
            or machine.find("GUID").get("DefaultValue") != report["guid"]):
        raise ValueError("Unexpected identity or node count")
    for key, value in (("Image", "Preview.bmp"), ("Group", "Milling")):
        actual = [n.get("DefaultValue") for n in machine.findall(key)]
        if actual != ([value] if fields else []) or report["card"][key] != (value if fields else None):
            raise ValueError(f"{key} in XML or MachineCollectionItem")
    for key in ("ToolChangeMachineState", "Developer"):
        if len(machine.findall(key)) != int(fields):
            raise ValueError(f"Unexpected {key}")
    icon = machine.find("Schema").get("ImageFile")
    if not icon or not icon.endswith("Mill_3Axis_ico.bmp"):
        raise ValueError("Schema icon changed")
    if check_xml(machine, children, {"X"}) != {"Base": [], "X": [], "Y": [], "Z": [400]}:
        raise ValueError("Unexpected static transformations")
    actual = snapshot(folder)
    del actual[xml.name]
    expected = dict(hashes)
    if has_bitmap:
        expected["Preview.bmp"] = sha256(bitmap()).hexdigest()
    if actual != expected:
        raise ValueError(f"Image hashes differ in {folder.name}: {actual}")


def verify(server, installation, cam_exe):
    job, plan, _ = inspect(EXAMPLE / "fixed-x-mcp20")
    children = [key for key in plan if key != "X"]
    hashes = {p: h for p, h in job["hashes"].items() if p.endswith(".osd")}
    probe = Path(__file__).with_name("Probe-FixedImages.ps1").resolve()
    for mode in ("Control", "Fields", "Fresh", "Reference", "Full"):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            inputs = {"Slide": tetrahedron(SLIDE), "Head": EMPTY}
            for key, data in inputs.items():
                (root / f"{key}.osd").write_bytes(data)
            for row in plan.values():
                row["sha256"] = sha256(inputs[row["source"]]).hexdigest()
            (root / "cases.json").write_text(json.dumps(plan), encoding="utf-8")
            if mode not in ("Control", "Fields"):
                (root / "Preview.bmp").write_bytes(bitmap())
            original = snapshot(root)
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(probe), "-Server", str(server),
                                     "-MachineMaker", str(installation), "-CamExe", str(cam_exe),
                                     "-CaseRoot", temp, "-OccurrencePlan", "-CardCase", mode],
                                    cwd=root, env=dict(os.environ, TEMP=temp, TMP=temp, TMPDIR=temp),
                                    capture_output=True, timeout=90)
            if result.returncode:
                raise ValueError(result.stderr.decode("utf-8", "replace")[-950:])
            first, second = json.loads(result.stdout.decode("utf-8-sig"))
            if not all(first[k] == second[k] for k in ("id", "guid")):
                raise ValueError("Identity changed")
            start, = root.glob("MM09_*")
            check_output(start, first, hashes, children, mode != "Control", mode not in ("Control", "Fields"))
            check_output(root / "restored", second, hashes, children, mode not in ("Control", "Fresh"), mode == "Full")
            if any(sha256((root / p).read_bytes()).hexdigest() != h for p, h in original.items()):
                raise ValueError("Input changed")
            print(f"{mode}: XML, MachineCollectionItem, BMP, identity, tree and three OSD hashes verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("server", "installation", "cam_exe"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    verify(*(p.resolve(strict=True) for p in (args.server, args.installation, args.cam_exe)))
