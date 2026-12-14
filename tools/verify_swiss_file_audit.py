"""Audit one saved ten-image Type A example without loading it in a native host."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from verify_layout import compare
from verify_step_import_mcp import stdio_session
from verify_swiss_final_load import image_path, snapshot
from verify_swiss_manual_b_mcp import CENTER, FIXTURES, check_matrix, check_number, multiply, rotate_about_center
from verify_swiss_osd_assembly import check_axis_comparison, check_kinematic_chains, read_artifact
from verify_swiss_osd_package import call, require
from verify_swiss_placements_mcp import check_point, transform_point


def verify(server, receipt, head=False):
    assembly = json.loads(read_artifact(receipt))
    reference = json.loads((FIXTURES / "type-a-final-home.json").read_text(encoding="utf-8"))
    pins = {role: row["sha256"] for role, row in reference["images"].items()}
    ids = {"Schema" if role == "Base" else "Axis" + role: role for role in pins}
    original = snapshot(assembly, receipt.parent, pins)
    check_axis_comparison(assembly, True, "assembly", 9)
    xml = read_artifact(Path(assembly["xmlPath"]))
    # Only the small generated file with the ten known references and no CH files is in scope.
    require(len(xml) == 10732 and b"<!" not in xml and b"CHFileName" not in xml, "Unexpected XML profile")
    links = list(ET.fromstring(xml).iter("ImageFile"))
    compare(sorted(image_path(role) for role in pins),
            sorted(node.attrib["DefaultValue"].replace("\\", "/") for node in links), "XML images")
    check_kinematic_chains(xml, assembly["skeleton"]["kinematicChains"], include_y2=True)
    inputs = dict(path=assembly["xmlPath"], sourceSha256=original["xmlSha256"], requiredBodies=list(ids))
    with TemporaryDirectory(prefix="swiss-audit-") as temp, stdio_session(server, temp, temp, temp) as send:
        audit = call(send, "audit_machine_files", **inputs)
        require("swissHead" not in audit and audit["schema"] == "mm.machine-files/1", "Unexpected legacy audit")
        require(audit["sourceSha256"] == original["xmlSha256"] and audit["linkCount"] == 10
                and audit["uniqueBytes"] == 6832, "Inventory mismatch")
        for field in ("complete", "branchActivityChecked", "shapeMatchChecked", "motionChecked", "collisionsChecked"):
            require(audit[field] is False, field)
        compare([dict(id=key, status="ch_required", linkCount=1) for key in ids], audit["requiredBodies"])
        compare(sorted(ids), sorted(row["parentId"] for row in audit["links"]))
        for row in audit["links"]:
            role = ids[row["parentId"]]
            osd = row["osd"]
            require(row["referencesValid"] and row["ch"]["status"] == "unassigned", role)
            compare(dict(status="ok", sha256=pins[role], byteCount=523 if role == "B" else 701,
                         surfaceTriangles=4, reference=image_path(role).replace("/", "\\")), osd, role)

        poses = []
        if head:
            fixed, rotating = (next(row for row in assembly["images"] if row["parentId"] == key)
                               for key in ("AxisX1", "AxisB"))
            # The stored B image is in node coordinates. At zero effective rotation the node's
            # local X points down Z and its local Z points along positive X in the X1 frame.
            neutral = [0, 0, 1, CENTER[0], 0, 1, 0, CENTER[1], -1, 0, 0, CENTER[2], 0, 0, 0, 1]
            for angle in (0, 12.5, 45.25, 90):
                result = call(send, "audit_machine_files", **inputs, swissHeadDeg=angle)
                pose = result.pop("swissHead")
                compare(audit, result, "unchanged audit")
                first = pose.pop("fixedToX1")
                second = pose.pop("rotatingToX1")
                check_number(pose.pop("effectiveDeg"), angle - 12.5, "effective angle")
                compare(dict(frame="X1", units="mm", initialDeg=45.25, designDeg=12.5,
                             centerInX1Mm=CENTER, angleDeg=angle), pose)
                rotation = rotate_about_center(angle - 12.5, CENTER)
                check_matrix(first, fixed["localMatrixRowMajor"], "fixed")
                check_matrix(second, multiply(rotation, multiply(neutral, rotating["localMatrixRowMajor"])), "B")
                point = transform_point(second, reference["sampleInOsd"])
                check_point(transform_point(first, reference["sampleInOsd"]), reference["images"]["X1"]["point"], "X1")
                check_point(point, transform_point(rotation, (34.75, 8.25, 76.25)), "B")
                if angle == 45.25:
                    check_point(point, reference["images"]["B"]["point"], "B at Home")
                poses.append(dict(angleDeg=angle, pointOnBInX1Mm=point))
    require(snapshot(assembly, receipt.parent, pins) == original, "Changed package")
    return dict(editorVersion=assembly["editorVersion"], audit=audit, poses=poses)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("receipt", type=Path, help="swiss-osd-assembly.json from --node-images all --spindles --check-axes")
    parser.add_argument("--head", action="store_true", help="Check the optional swissHeadDeg preview after 0.2.0")
    args = parser.parse_args()
    print(json.dumps(verify(args.server.resolve(strict=True), args.receipt.resolve(strict=True), args.head), indent=2))
