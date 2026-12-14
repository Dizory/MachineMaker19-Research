"""Prepare independently verified Swiss facet images and X1 placements."""

from copy import deepcopy
import os
from pathlib import Path

from swiss_pair_images import CASES
from verify_step_facet_package_mcp import MANIFEST, call, digest, expected_package
from verify_step_import_mcp import VERSIONS, stdio_session
from verify_swiss_facet_images_mcp import TOOL as CREATE, verify_report
from verify_swiss_facet_mcp import FRAME, TOOL as PREVIEW, fixtures, verify_preview
from verify_swiss_manual_b_mcp import CENTER, setup


SOURCE = "006edad1a086443c8f3d8beaaafaa94179ff38bb3ccbf4635ecda5735ff142b5"
MANIFEST_SHA = "1daf384eaff8f59d50c911321c071ebcc410c8ac11bd1f9636f8665e00edb4aa"
PINS = {
    "AxisX1": "eb593b8ec54461a57a36383bbbc904cb568c3b16add7fa1ada1726dea375a5cf",
    "AxisB": "7fe5ea45b786725936e80e4488c3144d33eea91638712c7b94ceb11b711572ae",
}


# Center in X1, thickness, angles and AxisB digests before and after MachineCore.
DIMENSIONS = (
    ((-4.5, 6.25, -8.75), 23.75, (45.25, 12.5),
     "da7b49ec3b1e02eb0cf5c63fcd9663c10d53eac9177621f36c5bc737d36f8a08",
     "f70c0feb954c1d9905b90527e9a1cb80dcfaae54a3fedaa6eefa2f8a10d2b765"),
    ((0, 0, 0), 10, (0, 90),
     "9b3a5eb84a1cb837df16b7f6347c5e057011964b31e7157cd762aa2e76e17d99",
     "49242be48f0882c4290d3efd85d7e1b84e77edf6e6fd2f0fe612e6967d73c826"),
    ((-0.1, 0.2, 0.3), 0.1, (30, 0),
     "55ddd9186f666cfcb3f47c5bfc61d94f1fd56a22f11a0a809f6b1e236872a050",
     "3b795a929333c4a490a10311f67dbf82e317a57ceb981a04f94fe6146120bfdc"),
    ((8.5, -17.25, 32.75), 10, (90, 0),
     "b9cfacb6a7f03413cf88598c6ae00f36e1c489891c87f5b99af215ac10fe2ff1",
     "ff52080f9af1f310b7d3b60997e728ad88e389485ed419d58be38309006099ed"),
)


def prepare(server: Path, version: str, root: Path, cases=CASES, *, center=CENTER, thickness=10, pins=PINS):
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
                   setup=setup(0, 0, thickness, center), assemblyToX1=FRAME, bindings=bindings)
    inputs, previews = {}, {}
    with stdio_session(server, installation, work, scratch) as send:
        report = call(send, CREATE, request)
        directory, expected = verify_report(report, request, (files, nodes, images), scratch, CREATE)
        for parent, pin in pins.items():
            filename = f"{parent}.osd"
            actual = (directory / filename).read_bytes()
            if actual != expected[filename] or digest(actual) != pin:
                raise ValueError(f"{filename} differs from the byte oracle or published SHA-256")
            inputs[parent] = actual

        for initial, design in cases:
            pose_request = dict(request, setup=setup(initial, design, thickness, center))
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
