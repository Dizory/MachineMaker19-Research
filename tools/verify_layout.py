"""Verify MM-09 layout previews, rejection codes and recovery over one MCP session."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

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


def verify(server, cases=(), rejections=()):
    manifest = EXAMPLE / "example.mm.json"
    layout = load(EXAMPLE / "layout.json")
    expected = load(EXAMPLE / "expected.json")
    with stdio_session(server, timeout=60) as send:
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
    print(f"MM-09 passed: shared example, six errors, recovery, "
          f"{len(cases)} extra previews and {len(rejections)} extra rejections")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("--case", nargs=3, action="append", default=[],
                        metavar=("MANIFEST", "LAYOUT", "EXPECTED"))
    parser.add_argument("--reject", nargs=3, action="append", default=[],
                        metavar=("MANIFEST", "LAYOUT", "ERROR_CODE"))
    args = parser.parse_args()
    verify(args.server.resolve(strict=True), args.case, args.reject)
