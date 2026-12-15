"""Repackage the synthetic split head in reverse order and check the customHead workflow."""
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_exchange import stdio_session
from verify_layout import compare
from verify_swiss_manual_b_mcp import check_number
from verify_swiss_osd_assembly import ASSEMBLY_FLAGS, artifact_directory, check_fields, digest, read_artifact
from verify_swiss_osd_package import call, require
from verify_swiss_split_clearance import PINS
from verify_swiss_split_machine import split_assembly_request, split_head_request, with_linear_limits


def check_holder_origins(pose, angle):
    # Independent X1 reference, in mm, for this split-head fixture only.
    # https://github.com/Dizory/MachineMaker19-Research/pull/1#issuecomment-7731840438
    expected = {"lathe7": (7.25, -9.25, 40.25)}
    if angle == 30:
        expected["axial11"] = (17.75, 1.712812921, 55.049038106)
    for key, origin in expected.items():
        matrix = pose["holders"][key]
        for index, value in zip((3, 7, 11), origin, strict=True):
            check_number(matrix[index], value, f"{key}[{index}] in X1 at B={angle}")


def verify(server, root):
    tmp, temp = root / "TMP", root / "TEMP"
    tmp.mkdir()
    temp.mkdir()
    with patch.dict(os.environ, TMP=str(tmp), TMPDIR=str(tmp), TEMP=str(temp)):
        with stdio_session(server, root / "absent") as send:
            seed = call(send, "prepare_swiss_control_example", splitHead=True)
            source = artifact_directory(seed, tmp)
            items = []
            for name in ("part-0002.osd", "part-0001.osd"):
                path = source / name
                items.append(dict(path=str(path), sourceSha256=digest(read_artifact(path))))
            package = call(send, "create_osd_package", items=items, units="mm", placementFrame="assembly-zero")
            manifest = Path(package["manifestPath"])
            require(manifest.is_relative_to(tmp), "Manifest outside scratch")
            compare(package["manifestSha256"], digest(read_artifact(manifest)), "manifest pin")
            rotating, fixed = package["entries"]
            compare([item["sourceSha256"] for item in items],
                    [rotating["sourceSha256"], fixed["sourceSha256"]], "source order")
            head = split_head_request(manifest.parent)
            head.update(path=str(manifest), manifestSha256=package["manifestSha256"], bindings=[
                dict(nodeId=fixed["nodeId"], branch="fixed"),
                dict(nodeId=rotating["nodeId"], branch="rotating"),
            ])
            head["setup"]["initialDeg"] = 30
            result = call(send, "prepare_swiss_control_example", splitHead=True, customHead=head, acceptanceSetup=True)
            directory = artifact_directory(result, tmp)
            check_fields(dict(source="customHead", headPackageVerified=False, usesDefaultHolderPositions=False,
                              manifestSha256=head["manifestSha256"], **ASSEMBLY_FLAGS), result, "prepared")
            compare(head, result["previewArguments"], "preview")
            compare(head, result["imageArguments"], "images")
            compare(dict(head, swissHeadAnglesDeg=[0, 30, 90]), result["headImageArguments"], "poses")
            expected = with_linear_limits(split_assembly_request(directory, head))
            next(row for row in expected["expectedAxes"] if row["role"] == "B")["home"] = 30
            expected.update(generateCh=True, toolChangeMm=dict(x1=0, z1=-100, z2=0))
            compare(expected, result["assemblyArguments"], "assembly")
            extras = expected["spindleImages"] + expected["nodeImages"]
            compare(sorted(Path(row["path"]).name for row in extras),
                    sorted(p.name for p in directory.iterdir()), "template files")
            for row in extras:
                compare(row["sourceSha256"], digest(read_artifact(Path(row["path"]))), "template image")

        # A new session must accept the prepared requests unchanged. Never invoke the native writer.
        with stdio_session(server, root / "absent") as send:
            preview = call(send, "preview_swiss_osd_package", **result["previewArguments"])
            compare({fixed["nodeId"]: "AxisX1", rotating["nodeId"]: "AxisB"},
                    {row["nodeId"]: row["parentId"] for row in preview["placements"]}, "branches")
            images = call(send, "create_swiss_osd_images", **result["headImageArguments"])
            output = artifact_directory(images, tmp)
            compare(PINS, {name: digest(read_artifact(output / name)) for name in PINS}, "localized OSDs")
            for angle, pose in zip([0, 30, 90], images["swissHeads"], strict=True):
                check_number(pose["angleDeg"], angle, "B")
                check_holder_origins(pose, angle)
                gap = pose["surfaceSeparation"]
                compare("separated", gap["status"], "separation")
                check_number(gap["gapMm"], 0.5, "gap")
            compare(head["manifestSha256"], digest(read_artifact(manifest)), "unchanged manifest")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="mm-custom-head-") as directory:
        verify(args.server.resolve(strict=True), Path(directory).resolve())
    print("Custom head passed with reversed OSD order, eight template images, three static poses and X1 holder origins")
