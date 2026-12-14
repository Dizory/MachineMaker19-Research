"""Verify translation rebasing of four synthetic Swiss OSD parts over MCP stdio."""

import argparse
import json
import math
import os
from pathlib import Path
import struct
from unittest.mock import patch

from scan_osd import V2_SIZES
from verify_layout import compare
from verify_milling_worker import split_pose
from verify_step_import_mcp import stdio_session
from verify_swiss_manual_b_mcp import CENTER, IDENTITY, check_matrix, check_number, multiply, setup
from verify_swiss_osd_groups import (BODY_OFFSET, BRANCHES, HEADER_SIZE, box, check_assembly,
                                     create_package, digest, make_source)
from verify_swiss_osd_package import ASSEMBLY_TO_X1, call, check_vector, require


TRANSLATIONS = ((2.5, -7.25, 3.125), (-5.25, 1.5, 9.75),
                (-4.375, 3.5, 12.25), (7.5, -8.125, 4))
QUARTER_TURN_Z = [0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
PARENTS = {"rotating": "AxisB", "fixed": "AxisX1"}
DESIGN = 12.5
ANGLES = (DESIGN, 45.25)
SNAP_FIELDS = {8: (("position", 0),), 9: (("start", 0), ("end", 3)),
               10: (("center", 0), ("start", 7), ("end", 10))}
NORMAL_FIELDS = {8: 3, 9: 6, 10: 3}


def translation_matrix(vector, basis=IDENTITY):
    matrix = basis.copy()
    matrix[3:12:4] = vector
    return matrix


def records(body):
    offset = 0
    while offset < len(body):
        opcode = body[offset]
        end = offset + 1 + V2_SIZES[opcode]
        yield opcode, body[offset:end]
        offset = end


def add(vector, delta):
    return tuple(value + shift for value, shift in zip(vector, delta, strict=True))


def shift_body(body, delta):
    """Translate only position fields of the known synthetic fixture records."""
    for opcode, raw in records(body):
        layout = (("f", (0,)) if opcode == 3 else
                  ("d", tuple(i for _, i in SNAP_FIELDS[opcode])) if opcode in SNAP_FIELDS else None)
        if layout is None:
            yield raw
            continue
        kind, fields = layout
        xyz = struct.Struct("<3" + kind)
        rewritten = bytearray(raw)
        for field in fields:
            offset = 1 + field * (xyz.size // 3)
            xyz.pack_into(rewritten, offset, *add(xyz.unpack_from(raw, offset), delta))
        yield bytes(rewritten)


def place(matrix, vector, direction=False):
    return tuple(sum(matrix[i + j] * value for j, value in enumerate(vector))
                 + (0 if direction else matrix[i + 3]) for i in (0, 4, 8))


def axis_b(initial):
    angle = math.radians(initial - DESIGN)
    c, s = math.cos(angle), math.sin(angle)
    x, y, z = CENTER
    return [0, 0, 1, x, s, c, 0, y, -c, s, 0, z, 0, 0, 0, 1]


def check_geometry(source_body, image_body, image_pose, preview, label):
    source_pose = preview["matrixRowMajor"]
    snaps = iter(preview["snapPreview"])
    compare(3, preview["snapCount"], label)
    for (opcode, source), (image_opcode, image) in zip(records(source_body), records(image_body), strict=True):
        compare(opcode, image_opcode, label)
        if opcode == 3:
            vector = struct.Struct("<3f")
            check_vector(list(place(image_pose, vector.unpack_from(image, 1))),
                         place(source_pose, vector.unpack_from(source, 1)), label + " drawing vertex")
        if opcode not in SNAP_FIELDS:
            continue
        snap = next(snaps)
        compare(opcode, snap["opcode"], label)
        geometry = snap["geometry"]
        for name, field in SNAP_FIELDS[opcode]:
            point = struct.unpack_from("<3d", image, 1 + field * 8)
            check_vector(geometry[name], place(image_pose, point), f"{label} Snap {name}")
        normal = struct.unpack_from("<3d", image, 1 + NORMAL_FIELDS[opcode] * 8)
        expected = place(image_pose, normal, direction=True)
        check_vector(geometry["normal"], expected, label + " Snap normal")
        check_vector(snap["readerNormal"], tuple(-value for value in expected), label + " reader normal")
        if opcode == 10:
            radius, = struct.unpack_from("<d", image, 1 + 6 * 8)
            check_number(geometry["radius"], radius, label + " arc radius")
    require(next(snaps, None) is None, label + " unexpected Snap entry")


def check_image(row, path, branch, parts, nodes, previews, quarter_turn=False):
    selected = [index for index, value in enumerate(BRANCHES) if value == branch]
    first = selected[0]
    parent = PARENTS[branch]
    compare(dict(branch=branch, parentId=parent, model=path.name, status="ok", snapCount=6),
            {key: row[key] for key in ("branch", "parentId", "model", "status", "snapCount")})
    raw = path.read_bytes()
    compare(digest(raw), row["sha256"])
    without_pose, matrix, _ = split_pose(raw)
    check_matrix(row["localMatrixRowMajor"], matrix, f"{parent} receipt Matrix")

    expected_bodies, shifted_bounds, group_translations = [], [], []
    for index, source in zip(selected, row["sources"], strict=True):
        original, body, bounds = parts[index]
        delta = tuple(t - a for t, a in zip(TRANSLATIONS[index], TRANSLATIONS[first], strict=True))
        if quarter_turn:
            # R transpose maps the assembly displacement into the +90 degree Z frame.
            x, y, z = delta
            delta = (y, -x, z)
        expected = dict(nodeId=nodes[index]["id"], sourceModel=nodes[index]["model"],
                        sourceOsdSha256=digest(original), status="ok", snapCount=3)
        compare(expected, {key: source[key] for key in expected})
        require(tuple(source["translationToGroupMm"]) == delta, f"{parent}: wrong translation for {index}")
        group_translations.append(delta)
        shifted_bounds.append(add(bounds, delta * 2))
        expected_bodies.append(b"".join(shift_body(body, delta)))

    union = tuple((min if axis < 3 else max)(bounds[axis] for bounds in shifted_bounds) for axis in range(6))
    prefix = parts[first][0][:HEADER_SIZE] + box(union)
    require(without_pose == prefix + b"".join(expected_bodies), f"{parent}: wrong header, Box or body bytes")
    snap_bytes = b"".join(raw for opcode, raw in records(without_pose[len(prefix):]) if opcode in SNAP_FIELDS)
    compare(dict(points=2, lines=2, arcs=2, rawSha256=digest(snap_bytes)), row["snaps"])

    for angle, placements in previews.items():
        group_pose = multiply(axis_b(angle), matrix) if branch == "rotating" else matrix
        label = f"{parent} angle={angle}"
        offset = len(prefix)
        for index, delta in zip(selected, group_translations, strict=True):
            source_body = parts[index][1]
            end = offset + len(source_body)
            preview = placements[nodes[index]["id"]]
            check_matrix(multiply(group_pose, translation_matrix(delta)), preview["matrixRowMajor"],
                         f"{label} occurrence {index} pose")
            check_geometry(source_body, without_pose[offset:end], group_pose,
                           preview, f"{label} occurrence {index}")
            offset = end


def verify(server, root, installation=None, *, quarter_turn=False):
    scratch = root / "temp"
    scratch.mkdir()
    items, parts = [], []
    for index, (branch, translation) in enumerate(zip(BRANCHES, TRANSLATIONS, strict=True)):
        base, body, bounds, _ = make_source(index, branch)
        matrix = translation_matrix(translation, QUARTER_TURN_Z if quarter_turn else IDENTITY)
        packed = struct.pack("<B16d", 7, *(matrix[4*r+c] for c in range(4) for r in range(4)))
        raw = base[:HEADER_SIZE] + box(bounds) + packed + base[BODY_OFFSET:]
        path = root / f"source-{index}.osd"
        path.write_bytes(raw)
        items.append(dict(path=str(path), sourceSha256=digest(raw)))
        parts.append((raw, body, bounds))

    with stdio_session(server, root / "absent", root, scratch) as send:
        manifest, pin, nodes, models = create_package(send, scratch, items)
        bindings = [dict(nodeId=node["id"], branch=branch)
                    for node, branch in reversed(list(zip(nodes, BRANCHES, strict=True)))]
        request = dict(path=str(manifest), manifestSha256=pin, bindings=bindings,
                       assemblyToX1=dict(frame="X1", units="mm", matrixRowMajor=ASSEMBLY_TO_X1))
        previews = {}
        for angle in ANGLES:
            preview = call(send, "preview_swiss_osd_package", **request, setup=setup(angle, DESIGN))
            compare([node["id"] for node in nodes], [row["nodeId"] for row in preview["placements"]])
            previews[angle] = {row["nodeId"]: row for row in preview["placements"]}
        request.update(setup=setup(ANGLES[-1], DESIGN), groupByBranch=True, rebaseTranslations=True)
        result = call(send, "create_swiss_osd_images", **request)

    receipt = root / ("swiss-osd-quarter-turn.json" if quarter_turn else "swiss-osd-translations.json")
    receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    compare(("mm.swiss-osd-images/2", pin, "mm"), (result["schema"], result["manifestSha256"], result["units"]))
    directory = Path(result["directory"])
    require(directory.parent == scratch and directory.resolve(strict=True) == directory,
            f"Unexpected image directory {directory}")
    compare(list(PARENTS), [row["branch"] for row in result["images"]])
    compare({parent + ".osd" for parent in PARENTS.values()}, {path.name for path in directory.iterdir()})
    for row in result["images"]:
        branch = row["branch"]
        path = directory / (PARENTS[branch] + ".osd")
        require(path.resolve(strict=True) == path and path.is_file(), f"Unexpected file {path}")
        check_image(row, path, branch, parts, nodes, previews, quarter_turn)
    compare(pin, digest(manifest.read_bytes()))
    for node, (raw, _, _), item in zip(nodes, parts, items, strict=True):
        model = node["model"]
        compare(digest(raw), models[model])
        require((manifest.parent / model).read_bytes() == raw and Path(item["path"]).read_bytes() == raw,
                f"{model}: changed source bytes")
    summary = dict(manifestSha256=pin, images=len(result["images"]), angles=ANGLES, receipt=str(receipt))
    if installation:
        summary["editorVersion"] = check_assembly(server, installation, root, scratch, request, result)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serverDll", type=Path, help="Path to MachineMakerMcp.dll")
    parser.add_argument("newScratch", type=Path, help="New directory for all synthetic inputs and outputs")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--installation", type=Path, help="Also generate a pinned MachineCore skeleton and audit the result")
    mode.add_argument("--quarter-turn", action="store_true", help="Use a common +90 degree Z rotation in each branch")
    args = parser.parse_args()
    server = args.serverDll.resolve(strict=True)
    root = args.newScratch.resolve()
    root.mkdir()
    if args.installation:
        print(json.dumps(verify(server, root, args.installation.resolve(strict=True))))
    else:
        with patch.dict(os.environ, MM_CAM_EXE=str(root / "absent.exe")):
            print(json.dumps(verify(server, root, quarter_turn=args.quarter_turn)))
