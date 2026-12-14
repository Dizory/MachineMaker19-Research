"""Verify MM-09 layout previews, rejection codes and recovery over one MCP session."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_exchange import stdio_session


EXAMPLE = Path(__file__).resolve().parents[1] / "contracts/layout"
TOOL = "preview_machine_layout"


def compare(expected, actual, path="$"):
    """Report the first differing field without dumping the entire assembly."""
    if type(expected) is not type(actual):
        raise ValueError(f"{path}: expected {type(expected).__name__}, got {type(actual).__name__}")
    if isinstance(expected, dict):
        if expected.keys() != actual.keys():
            raise ValueError(f"{path}: differing keys {sorted(expected.keys() ^ actual.keys())}")
        for key in expected:
            compare(expected[key], actual[key], f"{path}.{key}")
    elif isinstance(expected, list):
        if len(expected) != len(actual):
            raise ValueError(f"{path}: expected {len(expected)} items, got {len(actual)}")
        for i, (left, right) in enumerate(zip(expected, actual)):
            compare(left, right, f"{path}[{i}]")
    elif expected != actual:
        raise ValueError(f"{path}: expected {expected!r}, got {actual!r}")


def invalid_layouts(layout):
    for code, mutate in (
        ("LAYOUT_TREE", lambda p: p["nodes"][2].update(parent="X")),
        ("LAYOUT_SOURCE", lambda p: p["bindings"][0].update(nodeId="/Items/0")),
        ("LAYOUT_TARGET", lambda p: p["bindings"][0].update(target="z")),
        ("LAYOUT_DUPLICATE", lambda p: p["bindings"].append(dict(nodeId="/Items/1", target="X"))),
        ("LAYOUT_INCOMPLETE", lambda p: p["bindings"].pop(0)),
        ("LAYOUT_FORMAT", lambda p: p.update(typo=True)),
    ):
        plan = deepcopy(layout)
        mutate(plan)
        yield code, plan


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def check_geometry(send, installation, layout):
    """Keep installed files read-only, including during the digest mismatch test."""
    data = (installation.parent / "Machines/Schemas/Abstract/Images/LowerEDMHead.osd").read_bytes()
    doc = load(EXAMPLE / "example.mm.json")
    doc["diagnostics"] = []
    with TemporaryDirectory() as temporary:
        root = Path(temporary)
        (root / "images").mkdir()
        for model in doc["models"]:
            (root / model["path"]).write_bytes(data)
            model["sha256"] = sha256(data).hexdigest()
        manifest = root / "case.mm.json"

        def call(name):
            args = {"path": str(manifest)}
            if name != "inspect_assembly":
                args["layout"] = layout
            result = send("tools/call", dict(name=name, arguments=args))
            if result.get("isError"):
                raise ValueError(f"{name} rejected a valid manifest")
            return json.loads(result["content"][0]["text"])

        def check(statuses, complete):
            manifest.write_text(json.dumps(doc), encoding="utf-8")
            inspection = call("inspect_assembly")
            preview = call(TOOL)
            report = call("inspect_machine_layout")
            compare(complete, inspection["complete"])
            compare([statuses[0], statuses[2]], [m["status"] for m in inspection["models"]])
            assignments = [dict(a, status=s) for a, s in zip(preview["assignments"], statuses, strict=True)]
            compare(dict(schema="mm.layout-inspection/1", units=doc["units"], nodes=layout["nodes"],
                         assignments=assignments, models=inspection["models"], diagnostics=doc["diagnostics"],
                         assemblyComplete=complete, geometryChecked=all(s == "ok" for s in statuses),
                         millimetresDeclared=doc["units"] == "mm", chChecked=False, kinematicsChecked=False),
                    report)

        ok = ["ok"] * 3
        check(ok, True)
        doc["units"] = "unknown"
        check(ok, True)
        doc["units"] = "mm"
        doc["diagnostics"] = [{"code": "converter_error", "line": 6}]
        check(ok, False)
        doc["diagnostics"] = []
        doc["models"][1]["ch"] = "error"
        check(ok, False)
        doc["models"][1]["ch"] = "not_requested"
        (root / "images/slide.osd").write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        check(["OSD_DIGEST_MISMATCH", "OSD_DIGEST_MISMATCH", "ok"], False)
        (root / "images/slide.osd").write_bytes(data)
        check(ok, True)
    print("MM-09 geometry passed: six states, two model paths and three occurrences")


def check_placements(send, manifest, layout):
    poses = load(EXAMPLE / "poses.json")
    expected = load(EXAMPLE / "placed.json")

    def check(data, code=None, path=manifest):
        args = dict(path=str(path), layout=layout, poses=data)
        result = send("tools/call", dict(name="preview_machine_placements", arguments=args))
        text = result["content"][0]["text"]
        if code is not None:
            if not result.get("isError") or text.rsplit(": ", 1)[-1] != code:
                raise ValueError(f"Expected {code}, got {text[:160]}")
        elif result.get("isError"):
            raise ValueError(text[:160])
        else:
            compare(expected, json.loads(text))

    check(poses)
    for code, mutate in (
        ("POSE_FORMAT", lambda p: p.update(extra=True)),
        ("POSE_UNITS", lambda p: p.update(units="unknown")),
        ("POSE_SOURCE", lambda p: p["placements"][0].update(nodeId="/Items/0")),
        ("POSE_INCOMPLETE", lambda p: p["placements"].pop()),
        ("POSE_DUPLICATE", lambda p: p["placements"].append(p["placements"][0])),
    ):
        data = deepcopy(poses)
        mutate(data)
        check(data, code)
    for index, value in ((2, -1), (2, 1.01), (0, 0.1), (12, 1), (15, 0), (0, 1e300)):
        data = deepcopy(poses)
        data["placements"][0]["matrixRowMajor"][index] = value
        check(data, "POSE_MATRIX")
    data = deepcopy(poses)
    data["placements"][0]["matrixRowMajor"].pop()
    check(data, "POSE_MATRIX")
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "unknown.mm.json"
        doc = load(manifest)
        doc["units"] = "unknown"
        path.write_text(json.dumps(doc), encoding="utf-8")
        check(poses, "POSE_UNITS", path)
    check(poses)
    print("MM-09 placements passed: three poses, 13 rejections and recovery")


def verify(server, cases=(), rejections=(), installation=None, placements=False):
    manifest = EXAMPLE / "example.mm.json"
    layout = load(EXAMPLE / "layout.json")
    expected = load(EXAMPLE / "expected.json")
    with stdio_session(server, installation, timeout=60) as send:
        def check(source, plan, *, answer=None, code=None):
            args = dict(path=str(Path(source).resolve(strict=True)), layout=plan)
            result = send("tools/call", dict(name=TOOL, arguments=args))
            block, = result["content"]
            text = block["text"]
            if code is not None:
                if result.get("isError") is not True or text.rsplit(": ", 1)[-1] != code:
                    raise ValueError(f"Expected {code}, got {text[:160]}")
            else:
                if result.get("isError"):
                    raise ValueError(f"Unexpected rejection: {text[:160]}")
                compare(answer, json.loads(text))

        check(manifest, layout, answer=expected)
        for code, plan in invalid_layouts(layout):
            check(manifest, plan, code=code)
        check(manifest, layout, answer=expected)
        for source, plan, answer in cases:
            check(source, load(plan), answer=load(answer))
        for source, plan, code in rejections:
            check(source, load(plan), code=code)
        if rejections:
            check(manifest, layout, answer=expected)
        if placements:
            check_placements(send, manifest, layout)
        if installation:
            check_geometry(send, installation, layout)
    print(f"MM-09 passed: shared example, six errors, recovery, "
          f"{len(cases)} extra previews and {len(rejections)} extra rejections")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("--placements", action="store_true", help="Check local poses and rejection codes")
    parser.add_argument("--installation", type=Path, help="MachineMaker directory for local OSD checks")
    parser.add_argument("--case", nargs=3, action="append", default=[],
                        metavar=("MANIFEST", "LAYOUT", "EXPECTED"))
    parser.add_argument("--reject", nargs=3, action="append", default=[],
                        metavar=("MANIFEST", "LAYOUT", "ERROR_CODE"))
    args = parser.parse_args()
    verify(args.server.resolve(strict=True), args.case, args.reject,
           args.installation.resolve(strict=True) if args.installation else None, args.placements)
