"""Verify the isolated milling worker in a fresh temporary directory on Windows."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from unittest.mock import patch
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from verify_layout import EXAMPLE, load, stdio_session


def check_template(machine, targets):
    """Check the XML of the specific three-axis fixture independently of MachineCore."""
    def one(parent, path):
        found = parent.findall(path)
        if len(found) != 1:
            raise ValueError(f"Expected exactly one {path}, got {len(found)}")
        return found[0]

    def value(parent, path):
        return one(parent, path).attrib["DefaultValue"]

    schema = one(machine, "Schema")
    nodes = {"Base": schema}
    for axis, parent, direction in (("Y", "Base", (0, -1, 0)), ("X", "Y", (-1, 0, 0)),
                                    ("Z", "Base", (0, 0, 1))):
        node = one(nodes[parent], f"SCType[@ID='Axis{axis}'][@Type='TMachineAxis']")
        nodes[axis] = node
        param = f"Axis{axis}Pos"
        state = one(machine, f"MachineStateParameters/SCType[@ID='{param}']")
        if (value(node, "AxisType") != "Linear" or value(node, "ParameterName") != param
                or value(state, "Address") != axis
                or tuple(float(value(node, f"Direction/{c}")) for c in "XYZ") != direction):
            raise ValueError(f"Unexpected axis definition for {axis}")
    one(schema, "SCType[@ID='Enclosure'][@IsMachineEnclosure='True']")
    if (len(schema.findall(".//SCType[@Type='TMachineAxis']")) != 4
            or len(machine.findall("MachineStateParameters/SCType")) != 3):
        raise ValueError("Unexpected axis count")
    tool = one(nodes["Z"], "SCType[@ID='Tool'][@Type='TToolHolderNode']")
    wrapper = one(nodes["X"], "SCType[@ID='WorkpieceWorkpieceWrapper'][@Type='TMachineNode']")
    one(wrapper, "SCType[@ID='Workpiece'][@Type='TWorkpieceHolderNode']")
    if (value(tool, "SupportedToolTypes/MillTool") != "True"
            or len(schema.findall(".//SCType[@Type='TToolHolderNode']")) != 1
            or len(schema.findall(".//SCType[@Type='TWorkpieceHolderNode']")) != 1):
        raise ValueError("Unexpected holder configuration")
    if len(schema.findall(".//ImageFile")) != len(targets):
        raise ValueError("Unexpected image count")
    for target in targets:
        if value(nodes[target], "ImageFile").replace("\\", "/") != f"Images/{target}.osd":
            raise ValueError(f"Wrong image for {target}")


def verify(server, installation, cam_exe, stdio_draft=False):
    source = (installation.parent / "Machines/Schemas/Abstract/Images/LowerEDMHead.osd").read_bytes()
    with TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        env = dict(os.environ, MM19_HOME=str(installation), MM_CAM_EXE=str(cam_exe),
                   TEMP=str(root), TMP=str(root))
        doc = load(EXAMPLE / "example.mm.json")
        doc["diagnostics"] = []
        (root / "images").mkdir()
        for model in doc["models"]:
            (root / model["path"]).write_bytes(source)
            model["sha256"] = sha256(source).hexdigest()
        path = root / "case.mm.json"
        request = dict(path=str(path), layout=load(EXAMPLE / "layout.json"), poses=load(EXAMPLE / "poses.json"))

        def run(job, error=None):
            before = set(root.iterdir())
            if stdio_draft:
                reply = send("tools/call", dict(name="create_milling_draft", arguments=job))
                text = reply["content"][0]["text"]
                if error:
                    if (not reply.get("isError") or text.rsplit(": ", 1)[-1] != error
                            or set(root.iterdir()) != before):
                        raise ValueError(f"Expected clean rejection: {error}")
                    return
                if reply.get("isError"):
                    raise ValueError(text[:160])
                result = json.loads(text)
                if (result["schema"] != "mm.milling-draft/1" or result["temporary"] is not True
                        or any(result[k] is not False for k in ("camVerified", "motionChecked", "chChecked"))):
                    raise ValueError("Unexpected draft verification flags")
                return validate(result, before)
            proc = subprocess.run(["dotnet", server, "--milling-worker"], input=json.dumps(job),
                                  env=env, encoding="utf-8", capture_output=True, timeout=60)
            if error:
                if (proc.returncode != 1 or proc.stderr.strip() != error or proc.stdout
                        or set(root.iterdir()) != before):
                    raise ValueError(f"Expected clean rejection: {error}")
                return
            proc.check_returncode()
            return validate(json.loads(proc.stdout), before)

        def validate(result, before):
            xml = Path(result["xml"]).resolve(strict=True)
            job_dir = xml.parent.parent if stdio_draft else xml.parent
            if job_dir.parent != root or set(root.iterdir()) - before != {job_dir}:
                raise ValueError("Unexpected output directory")
            machine, = ET.parse(xml).getroot().findall("SCType[@Type='AbstractMachine']")
            if (result["readBack"] is not True or machine.get("ID") != result["id"]
                    or xml.stem != result["id"]
                    or machine.find("GUID").get("DefaultValue") != result["guid"]):
                raise ValueError("Machine identity mismatch")
            check_template(machine, {b["target"] for b in request["layout"]["bindings"]})
            return xml.parent

        path.write_text(json.dumps(doc), encoding="utf-8")
        reused = deepcopy(request)
        reused["layout"]["bindings"][1]["target"] = "X"
        with patch.dict(os.environ, env), stdio_session(server, installation, timeout=120) as send:
            if stdio_draft:
                tools = send("tools/list", {})["tools"]
                tool = next(t for t in tools if t["name"] == "create_milling_draft")
                if tool["annotations"]["readOnlyHint"] or tool["annotations"]["destructiveHint"]:
                    raise ValueError("Unexpected tool annotations")
                invalid = deepcopy(request)
                invalid["poses"]["placements"].pop()
                run(invalid, "MILLING_INPUT_REJECTED")
            else:
                run(dict(request, output="override"), "MILLING_INPUT_REJECTED")
            run(reused, "MILLING_INPUT_REJECTED")
            prior = {}
            for count in (3, 4):
                if count == 4:
                    doc["nodes"][0]["model"] = "images/head.osd"
                    request["layout"]["bindings"].append(dict(nodeId="", target="Base"))
                    request["poses"]["placements"].append(dict(
                        nodeId="", matrixRowMajor=[1, 0, 0, -10, 0, 0, -1, 50, 0, 1, 0, 60, 0, 0, 0, 1]))
                    path.write_text(json.dumps(doc), encoding="utf-8")
                output = run(request)
                if any(f.read_bytes() != content for f, content in prior.items()):
                    raise ValueError("Previous draft changed")
                prior = {f: f.read_bytes() for f in output.rglob("*") if f.is_file()}
                targets = {b["nodeId"]: b["target"] for b in request["layout"]["bindings"]}
                files = list((output / "Images").glob("*.osd"))
                if len(files) != count or len({sha256(f.read_bytes()).digest() for f in files}) != count:
                    raise ValueError("Unexpected number of distinct images")
                for pose in request["poses"]["placements"]:
                    image = output / "Images" / (targets[pose["nodeId"]] + ".osd")
                    reply = send("tools/call", dict(name="inspect_osd", arguments=dict(path=str(image))))
                    actual = json.loads(reply["content"][0]["text"])["matrixRowMajor"]
                    if not all(abs(x-y) <= 1e-8 for x, y in zip(actual, pose["matrixRowMajor"], strict=True)):
                        raise ValueError("Incorrect image transform")
                if any((root / m["path"]).read_bytes() != source for m in doc["models"]) or load(path) != doc:
                    raise ValueError("Changed source")
    mode = "stdio draft" if stdio_draft else "worker"
    print(f"MM-09 {mode} passed: two rejections, two machines, seven image transforms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("server", "installation", "cam_exe"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--stdio-draft", action="store_true", help="Call create_milling_draft through MCP")
    args = parser.parse_args()
    verify(*(path.resolve(strict=True) for path in (args.server, args.installation, args.cam_exe)),
           stdio_draft=args.stdio_draft)
