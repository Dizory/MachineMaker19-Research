"""Probe fixed visual children with new synthetic files in isolated MachineCore processes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from verify_base_points import BASE, EXAMPLE, HEAD, SLIDE, compare_points, load, static_chains, tetrahedron
from verify_milling_worker import check_image, check_template, split_pose


def check_xml(machine, axes):
    """Check added nodes, then verify the unchanged template on the remaining in-memory tree."""
    for axis in axes:
        parent, = machine.findall(f"Schema//SCType[@ID='Axis{axis}'][@Type='TMachineAxis']")
        child, = parent.findall(f"SCType[@ID='{axis}Aux'][@Type='TMachineAxis']")
        image, = child.findall("ImageFile")
        if (image.attrib["DefaultValue"].replace("\\", "/") != f"Images/{axis}Aux.osd"
                or any(child.find(key) is not None for key in
                       ("ParameterName", "AxisType", "Matrix", "Direction", "SCType"))):
            raise ValueError(f"Unexpected fixed child under {axis}")
        parent.remove(child)
    check_template(machine, {"X", "Z"})
    return static_chains(machine)


def verify(server, installation, cam_exe, keep=None):
    if keep is not None and keep.exists():
        raise ValueError("A new destination is required")
    poses = {r["nodeId"]: r["matrixRowMajor"] for r in load(EXAMPLE / "poses.json")["placements"]}
    points = {"X": SLIDE, "XAux": HEAD, "Z": HEAD, "ZAux": SLIDE}
    matrices = {"X": poses["/Items/0/Items/0"], "XAux": poses["/Items/1"],
                "Z": poses["/Items/2"], "ZAux": BASE}
    sources = {key: tetrahedron(vertices) for key, vertices in points.items()}
    plan = {key: dict(matrix=matrices[key], sha256=sha256(data).hexdigest()) for key, data in sources.items()}
    probe = Path(__file__).with_name("Probe-FixedImages.ps1")
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        for key, data in sources.items():
            (root / f"{key}.osd").write_bytes(data)
        (root / "cases.json").write_text(json.dumps(plan), encoding="utf-8")
        for axes in ("", "X", "Z", "XZ"):
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(probe), "-MachineMaker", str(installation),
                                     "-CamExe", str(cam_exe), "-Server", str(server), "-CaseRoot", str(root),
                                     "-Variant", axes or "none"], stdout=subprocess.PIPE, check=True, timeout=90)
            report = json.loads(result.stdout.decode("utf-8-sig"))
            folder = (root / report["id"]).resolve(strict=True)
            if folder.parent != root or not folder.name.startswith("MM09_"):
                raise ValueError("Unexpected destination")
            xml, = folder.glob("*.xml")
            machine, = ET.parse(xml).getroot().findall("SCType[@Type='AbstractMachine']")
            if (report["nodes"] != 5 + len(axes) or folder.name != xml.stem or xml.stem != report["id"]
                    or machine.get("ID") != xml.stem or machine.find("GUID").get("DefaultValue") != report["guid"]):
                raise ValueError("Unexpected identity or node count")
            chains = check_xml(machine, axes)
            targets = {"X", "Z"} | {axis + "Aux" for axis in axes}
            if {p.name for p in (folder / "Images").iterdir()} != {f"{t}.osd" for t in targets}:
                raise ValueError("Image set mismatch")
            error = 0
            for key in sorted(targets):
                saved = (folder / f"Images/{key}.osd").read_bytes()
                if not check_image(saved, split_pose(sources[key])[0], matrices[key]):
                    raise ValueError("Missing OSD matrix")
                delta, _ = compare_points(saved, chains[key[0]], key[0], points[key], matrices[key])
                error = max(error, delta)
            if any((root / f"{k}.osd").read_bytes() != data for k, data in sources.items()):
                raise ValueError("Source modified")
            print(f"{axes or 'control'} nodes={report['nodes']} AxesCount={report['axesCount']} "
                  f"images={len(targets)} addresses=3 maxError={error:.3g}")
        if keep is not None:
            copytree(folder, keep)
            print("Local copy:", keep / xml.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("server", "installation", "cam_exe"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--keep", type=Path, help="Keep the checked XZ copy in a new directory")
    args = parser.parse_args()
    verify(*(path.resolve(strict=True) for path in (args.server, args.installation, args.cam_exe)), keep=args.keep)
