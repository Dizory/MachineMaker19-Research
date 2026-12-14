"""Verify the isolated milling worker in a fresh temporary directory on Windows."""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET

from verify_layout import EXAMPLE, load, stdio_session


def verify(server, installation, cam_exe):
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
            proc = subprocess.run(["dotnet", server, "--milling-worker"], input=json.dumps(job),
                                  env=env, encoding="utf-8", capture_output=True, timeout=60)
            if error:
                if (proc.returncode != 1 or proc.stderr.strip() != error or proc.stdout
                        or set(root.iterdir()) != before):
                    raise ValueError(f"Expected clean rejection: {error}")
                return
            proc.check_returncode()
            result = json.loads(proc.stdout)
            xml = Path(result["xml"]).resolve(strict=True)
            if xml.parent.parent != root or set(root.iterdir()) - before != {xml.parent}:
                raise ValueError("Unexpected output directory")
            machine = ET.parse(xml).getroot().find("SCType[@Type='AbstractMachine']")
            if (not result["readBack"] or machine.get("ID") != result["id"]
                    or machine.find("GUID").get("DefaultValue") != result["guid"]):
                raise ValueError("Machine identity mismatch")
            return xml.parent

        path.write_text(json.dumps(doc), encoding="utf-8")
        run(dict(request, output="override"), "MILLING_INPUT_REJECTED")
        reused = deepcopy(request)
        reused["layout"]["bindings"][1]["target"] = "X"
        run(reused, "MILLING_INPUT_REJECTED")
        with stdio_session(server, installation, timeout=90) as send:
            for count in (3, 4):
                if count == 4:
                    doc["nodes"][0]["model"] = "images/head.osd"
                    request["layout"]["bindings"].append(dict(nodeId="", target="Base"))
                    request["poses"]["placements"].append(dict(
                        nodeId="", matrixRowMajor=[1, 0, 0, -10, 0, 0, -1, 50, 0, 1, 0, 60, 0, 0, 0, 1]))
                    path.write_text(json.dumps(doc), encoding="utf-8")
                output = run(request)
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
    print("MM-09 worker passed: two rejections, two machines, seven image transforms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("server", "installation", "cam_exe"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    verify(*(path.resolve(strict=True) for path in (args.server, args.installation, args.cam_exe)))
