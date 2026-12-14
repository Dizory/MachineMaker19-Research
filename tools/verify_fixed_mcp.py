"""Cross-check opt-in milling routes and Base poses over stdio without creating drafts."""
import argparse
from copy import deepcopy
from hashlib import sha256
from itertools import permutations
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_base_points import HEAD, SLIDE, tetrahedron
from verify_fixed_empty import DIRECT, EMPTY, MATRIX, SHARED
from verify_fixed_groups import MIB, inputs
from verify_fixed_plan import plan_images
from verify_layout import EXAMPLE, load, stdio_session
from verify_line_blocks import HEADER


def verify(server, installation):
    fixture = load(EXAMPLE / "fixed-example.json")
    ids = fixture["fixedNodeIds"]
    layout = fixture["layout"]
    poses = load(EXAMPLE / "poses.json")
    doc = load(EXAMPLE / "example.mm.json")
    doc["diagnostics"] = []
    slide, head = tetrahedron(SLIDE), tetrahedron(HEAD)
    with TemporaryDirectory() as temp, stdio_session(server, installation, timeout=180) as send:
        root = Path(temp).resolve()
        manifest = root / "case.mm.json"
        (root / "images").mkdir()

        def prepare(document, models):
            for m in document["models"]:
                data = models[m["path"]]
                (root / m["path"]).write_bytes(data)
                m["sha256"] = sha256(data).hexdigest()
            manifest.write_bytes(json.dumps(document, ensure_ascii=False).encode())

        def call(request, error=None):
            name = "localize_milling_poses" if "basePoses" in request else "check_milling_export"
            result = send("tools/call", dict(name=name, arguments=dict(path=str(manifest), **request)))
            text = result["content"][0]["text"]
            if error:
                if not result.get("isError") or text.rsplit(": ", 1)[-1] != error:
                    raise ValueError(f"Expected {error}, got {text[:180]}")
                return
            if result.get("isError"):
                raise ValueError(text[:180])
            return json.loads(text)

        def check(request, blockers, statuses=None):
            report = call(request)
            rows = report["assignments"]
            if (report["blockers"] != blockers or report["inputsAccepted"] != (not blockers)
                    or statuses is not None and [a["status"] for a in rows] != statuses):
                raise ValueError((report["blockers"], [a["status"] for a in rows]))
            return rows

        for label in ("Carriage", "Суппорт № 1"):
            for node in doc["nodes"]:
                if node["model"] == SHARED:
                    node["name"] = label
            prepare(doc, {SHARED: slide, DIRECT: head})
            for order in permutations(layout["bindings"]):
                job = dict(layout=dict(layout, bindings=list(order)), poses=poses)
                old = call(job)
                if old != call(dict(job, fixedNodeIds=[])) or old["blockers"] != ["TARGET_REUSED"]:
                    raise ValueError("Default report changed")
                for selected in (ids, ids[::-1], ids[:1]):
                    expected = plan_images(old, selected)
                    rows = check(dict(job, fixedNodeIds=selected), [])
                    for reference, actual, route in zip(old["assignments"], rows, expected, strict=True):
                        if actual != dict(reference, **route):
                            raise ValueError("Opt-in report disagrees with proposed route")
        for selected, code in (([None], "FIXED_NODE"), (ids * 2, "FIXED_NODE"),
                               (["/Items/9"], "FIXED_NODE"), (["/Items/2"], "FIXED_TARGET")):
            call(dict(job, fixedNodeIds=selected), code)
        call(dict(job, fixedNodeIds=ids, allowEmptyAxes=["X"]), "EMPTY_AXIS_TARGET")

        # Compare three assignments on each axis with the original absolute poses.
        base = load(EXAMPLE / "base-poses.json")
        world = {p["nodeId"]: p["matrixRowMajor"] for p in base["placements"]}
        for axis in "XYZ":
            same = deepcopy(layout)
            for binding in same["bindings"]:
                binding["target"] = axis
            args = dict(layout=same, basePoses=base)
            for selection in ([], ids[:1]):
                call(dict(args, fixedNodeIds=selection), "TARGET_REUSED")
            localized = call(dict(args, fixedNodeIds=ids))
            rows = check(dict(layout=same, poses=localized["poses"], fixedNodeIds=ids), [])
            for row, node in zip(rows, doc["nodes"][2:], strict=True):
                expected = world[node["id"]].copy()
                if axis == "Z":
                    expected[11] -= 400
                if row["nodeId"] != node["id"] or row["matrixRowMajor"] != expected:
                    raise ValueError("Wrong pose or occurrence")
        same = deepcopy(layout)
        for binding in same["bindings"]:
            binding["target"] = "X"
        all_x = dict(layout=same, poses=poses, fixedNodeIds=ids, allowEmptyAxes=["X"])
        blank, meta = "EMPTY_AXIS", "OSD_NO_PRIMITIVES"
        prepare(doc, {SHARED: EMPTY, DIRECT: head})
        check(all_x, ["EMPTY_MESH"], [meta, meta, "ok"])
        check(dict(job, fixedNodeIds=ids[:1], allowEmptyAxes=["X"]), ["EMPTY_MESH"], [blank, meta, "ok"])
        prepare(doc, {SHARED: slide, DIRECT: EMPTY})
        check(all_x, [], ["ok", "ok", blank])
        check(dict(all_x, fixedNodeIds=ids[:1]), ["TARGET_REUSED"])
        prepare(doc, {SHARED: slide, DIRECT: EMPTY + MATRIX})
        check(all_x, ["MODEL_UNAVAILABLE"], ["ok", "ok", "OSD_MULTIPLE_MATRICES"])
        (root / SHARED).write_bytes(head)
        check(all_x, ["MODEL_UNAVAILABLE"], ["OSD_DIGEST_MISMATCH"] * 2 + ["OSD_MULTIPLE_MATRICES"])

        for count in (65, 64):
            many, tree, local = inputs(count, slide)
            prepare(many, {SHARED: slide})
            fixed = [n["id"] for n in many["nodes"] if n["model"]]
            request = dict(layout=tree, poses=local, fixedNodeIds=fixed)
            if count == 65:
                call(request, "IMAGE_COUNT")
                call(dict(layout=tree, basePoses=dict(local, frame="Base"), fixedNodeIds=fixed), "IMAGE_COUNT")
                continue
            rows = check(request, [])
            if len({a["image"] for a in rows}) != 64:
                raise ValueError("Unexpected image count")

        # Metadata-only input keeps this size check independent of the installed mesh reader.
        # All 64 children must still be rejected for lacking a surface.
        for has_matrix in (True, False):
            data = HEADER + (MATRIX if has_matrix else bytes([6]) + bytes(64))
            data += bytes([5, 0]) * ((2 * MIB - len(data)) // 2)
            if len(data) != 2 * MIB:
                raise ValueError("Padded fixture size")
            prepare(many, {SHARED: data})
            check(request, ["EMPTY_MESH"] + ([] if has_matrix else ["IMAGE_BYTES"]), [meta] * 64)
        prepare(many, {SHARED: slide})
        check(request, [])
        print("Fixed preflight: 36 routes, 3 axes, empty scope, hashes, 64/65 and byte boundaries passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("installation", type=Path)
    args = parser.parse_args()
    verify(args.server.resolve(strict=True), args.installation.resolve(strict=True))
