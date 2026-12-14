"""Verify the Swiss placements MCP preview using points expressed in X1."""
import argparse
import json
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from verify_exchange import stdio_session
from verify_swiss_manual_b_mcp import check_matrix, check_number, setup


TOOL = "preview_swiss_placements"
ROTATING = [0, 0, 1, -7, 1, 0, 0, 18, 0, 1, 0, -9, 0, 0, 0, 1]
FIXED = [0, -1, 0, 31, 0, 0, -1, -6, 1, 0, 0, 19, 0, 0, 0, 1]
LOCAL_POINTS = [(0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1), (-2, 4.5, 3)]


def fixture():
    return dict(frame="X1", units="mm", placements=[
        dict(nodeId="part1", branch="rotating", matrixRowMajor=ROTATING.copy()),
        dict(nodeId="Part1", branch="fixed", matrixRowMajor=FIXED.copy()),
    ])


def invoke(send, value, neutral):
    return send("tools/call", dict(name=TOOL, arguments=dict(setup=value, neutralPoses=neutral)))


def place(send, value, neutral):
    result = invoke(send, value, neutral)
    if result.get("isError", False):
        raise ValueError(f"{TOOL}: unexpected MCP error {result['content']}")
    return json.loads(result["content"][0]["text"])


def transform_point(matrix, point):
    return tuple(
        sum(matrix[row * 4 + col] * coordinate for col, coordinate in enumerate(point))
        + matrix[row * 4 + 3]
        for row in range(3)
    )


def check_point(actual, expected, label):
    for axis, coordinate, wanted in zip("xyz", actual, expected, strict=True):
        check_number(coordinate, wanted, f"{label}.{axis}")


def verify_placements(send, value, neutral, label):
    result = place(send, value, neutral)
    metadata = dict(schema="mm.swiss-placements/1", template="Type A (X2 - Y)",
                    frame="X1", units="mm")
    for field, expected in metadata.items():
        if result[field] != expected:
            raise ValueError(f"{label}.{field}: expected {expected!r}, received {result[field]!r}")
    for field in ("camVerified", "motionChecked", "chChecked"):
        if result[field] is not False:
            raise ValueError(f"{label}.{field}: expected false")

    angle = value["initialDeg"] - value["designDeg"]
    check_number(result["effectiveDeg"], angle, f"{label}.effectiveDeg")
    theta = math.radians(angle)
    cosine, sine = math.cos(theta), math.sin(theta)
    center_x, center_y, center_z = value["centerInX1Mm"]
    for original, received in zip(neutral["placements"], result["placements"], strict=True):
        name = f"{label}/{original['nodeId']}"
        for field in ("nodeId", "branch"):
            if received[field] != original[field]:
                raise ValueError(f"{name}.{field}: expected {original[field]!r}, received {received[field]!r}")
        source = original["matrixRowMajor"]
        target = received["matrixRowMajor"]
        if not isinstance(target, list) or len(target) != 16:
            raise ValueError(f"{name}: expected 16 row-major matrix entries")
        for index, entry in enumerate(target):
            if type(entry) not in (int, float) or not math.isfinite(entry):
                raise ValueError(f"{name}[{index}]: expected a finite number")
        for index, expected in enumerate((0, 0, 0, 1), start=12):
            check_number(target[index], expected, f"{name}[{index}]")
        rotating = original["branch"] == "rotating"
        if angle == 0 or not rotating:
            check_matrix(target, source, name)
        for point in LOCAL_POINTS:
            x, y, z = transform_point(source, point)
            actual = transform_point(target, point)
            dy, dz = y - center_y, z - center_z
            expected = (x, center_y + cosine * dy - sine * dz,
                        center_z + sine * dy + cosine * dz) if rotating else (x, y, z)
            point_label = f"{name} at {point}"
            check_point(actual, expected, point_label)
            actual_radius = math.hypot(actual[1] - center_y, actual[2] - center_z)
            check_number(actual_radius, math.hypot(dy, dz), f"{point_label} B axis radius")

        # Map the X1 center into this body's neutral local frame using R transpose.
        center = (center_x, center_y, center_z)
        center_delta = tuple(center[row] - source[row * 4 + 3] for row in range(3))
        local_center = tuple(
            sum(source[row * 4 + col] * delta for row, delta in enumerate(center_delta))
            for col in range(3)
        )
        check_point(transform_point(target, local_center), center, f"{name} B center")


def verify_errors(send):
    valid = fixture()
    rotating, fixed = valid["placements"]
    reflected = ROTATING.copy()
    reflected[4] = -1
    scaled = ROTATING.copy()
    scaled[4] = 2
    projective = ROTATING.copy()
    projective[14] = 0.1
    too_many = [dict(rotating, nodeId=f"part{index}") for index in range(257)]
    neutral_cases = [
        ("POSE_FORMAT", None),
        ("POSE_FORMAT", dict(valid, extra=True)),
        ("POSE_FORMAT", dict(valid, placements=[{"nodeId": "part1", "branch": "rotating"}])),
        ("POSE_FORMAT", dict(valid, placements=[])),
        ("POSE_FORMAT", dict(valid, placements=too_many)),
        ("POSE_FRAME", dict(valid, frame="x1")),
        ("POSE_UNITS", dict(valid, units="inch")),
        ("POSE_SOURCE", dict(valid, placements=[dict(rotating, nodeId="")])),
        ("POSE_DUPLICATE", dict(valid, placements=[rotating, dict(fixed, nodeId="part1")])),
        ("SWISS_B_BRANCH", dict(valid, placements=[dict(rotating, branch="Rotating")])),
    ]
    for matrix in (ROTATING[:-1], reflected, scaled, projective):
        neutral_cases.append(("POSE_MATRIX", dict(valid, placements=[dict(rotating, matrixRowMajor=matrix)])))
    cases = [(code, setup(45, 0), neutral) for code, neutral in neutral_cases]
    cases.extend([
        ("SWISS_B_FORMAT", dict(setup(45, 0), designDeg=True), valid),
        ("SWISS_B_RANGE", setup(91, 0), valid),
    ])
    for index, (code, value, neutral) in enumerate(cases, start=1):
        result = invoke(send, value, neutral)
        diagnostics = "\n".join(item.get("text", "") for item in result["content"])
        if result.get("isError") is not True or not re.search(rf"\b{code}\b", diagnostics):
            raise ValueError(f"Invalid case {index}: expected {code}, received {result!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path, help="Local MachineMakerMcp DLL")
    args = parser.parse_args()
    with TemporaryDirectory() as temp, stdio_session(args.server, Path(temp) / "absent") as send:
        tool, = [tool for tool in send("tools/list", {})["tools"] if tool["name"] == TOOL]
        schema = tool["inputSchema"]
        if set(schema["properties"]) != {"setup", "neutralPoses"} or set(schema["required"]) != {
            "setup", "neutralPoses"
        }:
            raise ValueError("Unexpected Swiss placements input schema")
        for initial, design in ((0, 0), (45, 0), (90, 0), (12.5, 73.75), (90, 90)):
            verify_placements(send, setup(initial, design), fixture(), f"{initial}/{design}")
        shifted = setup(68.25, 15, 23.75, [-8.75, 43.5, -11.125])
        verify_placements(send, shifted, fixture(), "shifted center")
        verify_errors(send)
        verify_placements(send, setup(45, 0), fixture(), "after errors")
    print("Swiss placements preview matches the X1 point reference and rejects invalid requests")


if __name__ == "__main__":
    main()
