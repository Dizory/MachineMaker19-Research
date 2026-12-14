"""Cross-check a placed SolidCraft box, a duplicate transform and an empty axis via MCP."""

import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

from solidcraft_osd import arguments, call, cmd, compare, convert, execute, read, sha, TOOL
from osd_exchange_fixture import FACES, PLACED, POINTS, fixture, triangles


def require(condition, label):
    if not condition:
        raise ValueError(label)


def verify(bridge, send):
    tools = send("tools/list", {})["tools"]
    entry, = [tool for tool in tools if tool["name"] == TOOL]
    require(entry["annotations"]["readOnlyHint"] and set(entry["inputSchema"]["required"]) ==
            {"beforePath", "beforeSha256", "afterPath", "afterSha256"}, "MCP contract")
    bridge.prepare()
    raw = bridge.root / "box.osd"
    moved = bridge.root / "moved.osd"
    bridge.run(cmd("solid.box", body_name="Plate", corner=[1, 2, 3], length=5, width=7, height=11),
               cmd("file.export", path=str(raw), format="solidcraft-osd.write",
                   options={"signature": "The CAM"}))
    bridge.skill("translate", raw, moved, "--delta", "20", "-30", "50")
    require(bridge.skill("compare", raw, moved)["same_payload"], "translation changed payload")
    # Include a Snap record outside the box. It must not change the surface bounds.
    placed = read(moved) + struct.pack("<B6d", 8, 999, 300, 400, 0, 0, 1)
    data, report = bridge.exchange(send, placed, False)
    first, second = report["comparison"]["before"], report["comparison"]["after"]
    for side in (first, second):
        require(side["min"] == [21, -28, 53] and side["max"] == [26, -21, 64], "placed box")
    require(first["snapCount"] == 1 and second["snapCount"] == 0 and
            report["comparison"]["snapCountChanged"], "loss of Snap")
    require(not report["comparison"]["sameMatrix"] and not report["comparison"]["samePayload"],
            "baked placement")
    require(read(bridge.root / "component.sc"), "missing SolidCraft document")
    doubled = bridge.root / "double.osd"
    doubled.write_bytes(data[:171] + placed[171:299] + data[299:])
    double = compare(send, bridge.root / "source.osd", doubled)
    require(not double["boundsMatch"] and double["maxBoundsDelta"] == 50, "double placement")
    bad = dict(beforePath=str(raw), beforeSha256=sha(read(raw)), afterPath=str(moved), afterSha256="0"*64)
    call(send, TOOL, bad, "OSD_DIGEST_MISMATCH")
    print(f"{len(tools)} tools, {first['surfaceVertices']} -> {second['surfaceVertices']} surface vertices, "
          f"bounds {first['min']} .. {first['max']}, Snap 1 -> 0, double placement detected")
    return placed


def check_rotation(bridge, send):
    source = fixture()
    require(sha(source) == "17184c06def304ae57bf65e7c88dfc8070157448e8fa8e22a859aa9301df0733", "input pin")
    require(triangles(source) == [POINTS[i] for face in FACES for i in face], "input vertices")
    data, report = bridge.exchange(send, source, False)
    require(triangles(data) == [PLACED[i] for face in FACES for i in face], "output vertices")
    require(report["comparison"]["snapCountChanged"], "tetrahedron Snap")
    print("All 12 placed vertices match, exported SHA-256", sha(data))


def check(args):
    execute(args, check_rotation)
    placed = execute(args, verify)
    args.edited_sc = None
    with TemporaryDirectory(prefix="mm-osd-verify-") as tmp:
        folder = Path(tmp)
        args.source = folder / "module.osd"
        args.output = folder / "out"
        args.allow_empty_axis = False
        source = b"+SprutCAM" + placed[9:]
        args.source.write_bytes(source)
        args.sha256 = sha(source)
        reply = convert(args)
        require(reply["signatureAdaptedForSkill"] and reply["comparison"]["boundsMatch"], "second signature")
        require(json.loads(read(args.output / "report.json")) == reply, "saved comparison")
        require(read(args.source) == source and read(args.output / "component.sc"), "source or document")
        args.edited_sc = [str(args.output / "component.sc"), reply["documentSha256"]]
        args.output = folder / "reopened"
        reopened = convert(args)
        require(reopened["route"] == "EDITED" and reopened["comparison"]["boundsMatch"], "reopened SC")
        def resize(bridge, send):
            target = folder / "edited.sc"
            bridge.run(cmd("solid.box", body_name="Plate", corner=[21, -28, 53],
                           length=4, width=7, height=11), save=target)
            return [str(target), sha(read(target))]
        args.edited_sc = execute(args, resize)
        args.output = folder / "edited"
        edited = convert(args)
        require(edited["requiresReview"] and not edited["comparison"]["boundsMatch"] and
                edited["comparison"]["maxBoundsDelta"] == 1, "intentional one-unit change")
        args.edited_sc = None
        args.source = folder / "empty.osd"
        empty = placed[:299] + bytes([5, 0])
        args.source.write_bytes(empty)
        args.sha256 = sha(empty)
        args.output = folder / "axis"
        args.packages = folder / "no-plugin-archives"
        try:
            convert(args)
        except ValueError as exc:
            if "--allow-empty-axis" not in str(exc):
                raise
        else:
            raise ValueError("Implicit empty axis")
        require(not args.output.exists(), "unexpected output on rejection")
        args.allow_empty_axis = True
        reply = convert(args)
        require(not reply["cadRun"] and reply["comparison"]["emptyPreserved"] and
                read(args.output / "empty.osd") == empty and not (args.output / "component.sc").exists(),
                "empty axis bypass")
        try:
            convert(args)
        except FileExistsError:
            pass
        else:
            raise ValueError("Existing output was not refused")
    print("Both signatures, re-opened SC, resized part, explicit empty axis and overwrite refusal verified")


if __name__ == "__main__":
    check(arguments(__doc__).parse_args())
