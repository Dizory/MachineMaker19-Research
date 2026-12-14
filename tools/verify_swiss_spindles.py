"""Verify four synthetic Swiss axis images and retain the PowerShell readback."""

import argparse
from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess

from verify_swiss_manual_b_mcp import check_matrix
from verify_swiss_osd_draft import fixture, posed_fixture, split_pose
from verify_swiss_osd_package import require


PROBE = Path(__file__).resolve().with_name("Probe-SwissSpindles.ps1")


def replace_matrix(data, x, y, z):
    buffer = bytearray(data)
    _, _, offset = split_pose(buffer)
    require(offset is not None, "Source OSD is missing its Matrix")
    struct.pack_into(
        "<16d", buffer, offset,
        -1, 0, 0, 0,
        0, -1, 0, 0,
        0, 0, 1, 0,
        x, y, z, 1,
    )
    return bytes(buffer)


def read_output(path, expected_hash):
    require(path.is_file() and path.resolve(strict=True) == path, f"Unexpected output file {path}")
    data = path.read_bytes()
    require(sha256(data).hexdigest() == expected_hash, f"SHA-256 mismatch for {path}")
    return data


def verify(version, scratch):
    scratch.mkdir()
    c1 = fixture()
    c2 = posed_fixture()
    sources = {
        "X1": replace_matrix(c1, 38.5, 2.75, 82.75),
        "B": replace_matrix(c2, 22, 35, 57),
        "C1": c1,
        "C2": c2,
    }
    request = {axis: b64encode(data).decode("ascii") for axis, data in sources.items()}
    temp = str(scratch)
    env = dict(os.environ, TEMP=temp, TMP=temp, TMPDIR=temp)
    process = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-File", PROBE, "-Version", str(version)],
        cwd=scratch,
        env=env,
        input=json.dumps(request),
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=60,
        check=True,
    )
    report = json.loads(process.stdout)

    folder = Path(report["folder"])
    require(folder != scratch and folder.is_relative_to(scratch) and folder.is_dir()
            and folder.resolve(strict=True) == folder, "Unexpected assembly folder")
    xml_path = Path(report["xmlPath"])
    require(xml_path.parent == folder and xml_path.suffix.lower() == ".xml", "Unexpected assembly XML path")
    read_output(xml_path, report["xmlSha256"])

    expected_frames = dict(initialDeg=45.25, designDeg=12.5,
                           centerInX1Mm=[12.5, -25.25, 37.75], thicknessMm=10)
    for field, expected in expected_frames.items():
        require(report["frames"][field] == expected, f"Unexpected frame field {field}")

    images = report["images"]
    require(set(images) == set(sources), "Unexpected axes in image readback")
    for axis, source in sources.items():
        image = images[axis]
        path = folder / "Images" / f"Axis{axis}.osd"
        saved = read_output(path, image["sha256"])
        source_body, source_matrix, source_offset = split_pose(source)
        saved_body, saved_matrix, saved_offset = split_pose(saved)
        require(source_offset is not None and saved_offset == source_offset and saved_body == source_body,
                f"{axis}: changed bytes outside Matrix")
        check_matrix(saved_matrix, source_matrix, f"{axis} saved Matrix")
        check_matrix(image["localMatrixRowMajor"], source_matrix, f"{axis} measured Matrix")
        require(image["vertices"] == 12 and image["snaps"] == 3, f"{axis}: wrong vertex or Snap count")

    receipt = scratch / "spindles.json"
    with receipt.open("x", encoding="utf-8") as file:
        json.dump(report, file, indent=2)
        file.write("\n")
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("version", type=int, choices=(19, 20))
    parser.add_argument("scratch", type=Path, help="New directory for the assembly and readback report")
    args = parser.parse_args()
    print(verify(args.version, args.scratch.resolve()))
