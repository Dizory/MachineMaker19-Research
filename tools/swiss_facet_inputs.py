"""Prepare independently verified Swiss facet images and X1 placements."""

from copy import deepcopy
import os
from pathlib import Path

from swiss_pair_images import CASES
from verify_step_facet_package_mcp import MANIFEST, call, digest, expected_package
from verify_step_import_mcp import VERSIONS, stdio_session
from verify_swiss_facet_images_mcp import TOOL as CREATE, verify_report
from verify_swiss_facet_mcp import FRAME, TOOL as PREVIEW, fixtures, verify_preview
from verify_swiss_manual_b_mcp import setup


SOURCE = "006edad1a086443c8f3d8beaaafaa94179ff38bb3ccbf4635ecda5735ff142b5"
MANIFEST_SHA = "1daf384eaff8f59d50c911321c071ebcc410c8ac11bd1f9636f8665e00edb4aa"
PINS = {
    "AxisX1": "eb593b8ec54461a57a36383bbbc904cb568c3b16add7fa1ada1726dea375a5cf",
    "AxisB": "7fe5ea45b786725936e80e4488c3144d33eea91638712c7b94ceb11b711572ae",
}


def prepare(server: Path, version: str, root: Path, cases=CASES):
    """Stage two verified OSDs and return their bytes, occurrences, and placements by angle."""
    if version not in VERSIONS:
        raise ValueError(f"Unsupported fixture version: {version!r}")
    if not root.is_dir() or root.resolve(strict=True) != root.absolute() or any(root.iterdir()):
        raise ValueError(f"Expected an empty private temporary directory: {root}")
    root = root.resolve(strict=True)
    server = server.resolve(strict=True)
    installation = Path(os.environ["ProgramData"]) / f"Sprut Technology/SprutCAM/Version {version}/MachineMaker"

    fixture, = [entry for entry in fixtures("mm", 1) if entry[0] == "pair-distinct"]
    _, raw, definition, occurrence_ids, parts = fixture
    if digest(raw) != SOURCE:
        raise ValueError("pair-distinct STEP SHA-256 differs from the published value")
    files, nodes, images = expected_package(SOURCE, definition, occurrence_ids, parts)
    if digest(files[MANIFEST]) != MANIFEST_SHA:
        raise ValueError("pair-distinct manifest SHA-256 differs from the published value")
    leaves = [node for node in nodes if node["model"] is not None]
    if [node["path"] for node in leaves] != [[68], [73], [186]]:
        raise ValueError("Unexpected pair-distinct occurrence paths or order")
    bindings = [dict(nodeId=node["nodeId"], branch=branch) for node, branch in
                zip(leaves, ("fixed", "rotating", "rotating"), strict=True)]

    work, scratch = root / "STEP inputs", root / "server temp"
    work.mkdir()
    scratch.mkdir()
    source = work / "pair-distinct.step"
    source.write_bytes(raw)
    request = dict(path=str(source), sourceSha256=SOURCE, manifestSha256=MANIFEST_SHA,
                   setup=setup(0, 0), assemblyToX1=FRAME, bindings=bindings)
    inputs, previews = {}, {}
    with stdio_session(server, installation, work, scratch) as send:
        report = call(send, CREATE, request)
        directory, expected = verify_report(report, request, (files, nodes, images), scratch, CREATE)
        for parent, pin in PINS.items():
            filename = f"{parent}.osd"
            actual = (directory / filename).read_bytes()
            if actual != expected[filename] or digest(actual) != pin:
                raise ValueError(f"{filename} differs from the byte oracle or published SHA-256")
            inputs[parent] = actual

        for initial, design in cases:
            pose_request = dict(request, setup=setup(initial, design))
            preview = call(send, PREVIEW, pose_request)
            verify_preview(deepcopy(preview), pose_request, nodes, images, files,
                           f"{PREVIEW} at {initial}/{design}")
            previews[initial, design] = preview["placements"]

    if any(scratch.iterdir()):
        raise ValueError("Temporary MCP artifacts survived EOF")
    if source.read_bytes() != raw:
        raise ValueError("MCP changed the pair-distinct STEP source")
    inputs_dir = root / "inputs"
    inputs_dir.mkdir()
    for parent, data in inputs.items():
        with (inputs_dir / f"{parent}.osd").open("xb") as file:
            file.write(data)
    return inputs, report["occurrences"], previews
