"""Generate and independently reload the pinned Swiss example in a fresh MachineCore host."""
import argparse
from base64 import b64encode
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_swiss_manual_b_mcp import CENTER, FIXTURES, POSE_KEYS, check_matrix, multiply, rotate_about_center
from verify_swiss_osd_assembly import digest, read_artifact, require, verify
from verify_swiss_placements_mcp import check_point, transform_point


PROBE = Path(__file__).resolve().with_name("Probe-SwissFinal.ps1")
MANIFEST = "bdfd2fa7b716982d59678574c4c4442383036e9ab61dec9bdd2f006445782794"
PINS = {
    "X1": "b99e0e05d3391e70b45264b753fa60a18a34aa1e3d66457e33fde86574212e7d",
    "B": "ee8ca0cf081c84303a3f5522ec9e4db85eb90423be7eaed3a0feef9834be5baa",
}


def snapshot(result, root):
    require(result["manifestSha256"] == MANIFEST, "Unexpected input manifest")
    folder = Path(result["directory"])
    require(folder.resolve(strict=True) == folder and folder.is_relative_to(root), "Unexpected output path")
    name = result["id"] + ".xml"
    files = {f"Images/Axis{key}.osd": pin for key, pin in PINS.items()}
    files[name] = result["skeleton"]["xmlSha256"]
    require(set(folder.rglob("*")) == {folder / "Images", *(folder / rel for rel in files)}, "Unexpected files")
    entries = result["inventory"]["files"]
    require(len(entries) == 3 and {row["path"]: row["sha256"] for row in entries} == files, "Inventory mismatch")
    encoded = {}
    for entry in entries:
        rel = entry["path"]
        data = read_artifact(folder / rel)
        require(len(data) == entry["size"] and digest(data) == files[rel], f"Changed file {rel}")
        encoded[rel] = b64encode(data).decode("ascii")
    return dict(id=result["id"], guid=result["guid"], manifestSha256=MANIFEST,
                xmlSha256=files[name], xml=encoded[name],
                images={key: encoded[f"Images/Axis{key}.osd"] for key in PINS})


def check_reload(result, version, root):
    job = snapshot(result, root)
    with TemporaryDirectory(prefix="readback-", dir=root) as temp:
        env = dict(os.environ, TEMP=temp, TMP=temp, TMPDIR=temp)
        process = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-File", PROBE, "-Version", str(version)],
                                 cwd=temp, env=env, input=json.dumps(job), text=True, encoding="utf-8",
                                 stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
                                 timeout=60, check=True)
    report = json.loads(process.stdout)
    require(snapshot(result, root) == job, "Original assembly changed")
    for key in ("id", "guid", "xmlSha256"):
        require(report[key] == job[key], f"Unexpected {key}")
    frames = report["frames"]
    expected = dict(initialDeg=45.25, designDeg=12.5, centerInX1Mm=CENTER, thicknessMm=10,
                    minDeg=0, maxDeg=90, control="Manual")
    for key, value in expected.items():
        require(frames[key] == value, f"Unexpected {key}")
    poses = json.loads((FIXTURES / f"v{version}" / "poses.json").read_text(encoding="utf-8-sig"))
    zero = next(row for row in poses if row["Initial"] == row["Design"] == 0)
    rotation = rotate_about_center(32.75, CENTER)
    for field, role in POSE_KEYS.items():
        matrix = zero[role] if field == "lathe7" else multiply(rotation, zero[role])
        check_matrix(frames[field], matrix, role)

    require(set(report["images"]) == set(PINS), "Unexpected images")
    for key, count in (("X1", 3), ("B", 1)):
        image = report["images"][key]
        saved, = [row for row in result["images"] if row["parentId"] == "Axis" + key]
        require(image["vertices"] == 12 and image["snaps"] == count == saved["snapCount"],
                f"Wrong surface or Snap count on {key}")
        check_matrix(image["localMatrixRowMajor"], saved["localMatrixRowMajor"], key)
        # Both synthetic parts carry a point at (1, 2, 3). Compare its X1 coordinates
        # against the independent input placements before the manual rotation.
        point = transform_point(image["localMatrixRowMajor"], (1, 2, 3))
        if key == "B":
            point = transform_point(frames["axisB"], point)
            expected_point = transform_point(rotation, (34.75, 8.25, 76.25))
        else:
            expected_point = (37.5, 0.75, 85.75)
        check_point(point, expected_point, f"{key} point in X1")
        image["pointInX1Mm"] = point
    return report


def run(server, version, root):
    install = Path(os.environ["ProgramData"]) / f"Sprut Technology/SprutCAM/Version {version}/MachineMaker"
    cam = Path(os.environ["ProgramFiles"]) / f"Sprut Technology/SprutCAM {version}/Bin64/sc.exe"
    with patch.dict(os.environ, MM_CAM_EXE=str(cam)):
        result = verify(server, install, root)
    report = check_reload(result, version, root)
    with (root / "swiss-osd-assembly.json").open("x", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
    with (root / "final-readback.json").open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("version", type=int, choices=(19, 20))
    parser.add_argument("scratch", type=Path, help="New directory for the generated assembly and report")
    args = parser.parse_args()
    run(args.server.resolve(strict=True), args.version, args.scratch.resolve())
