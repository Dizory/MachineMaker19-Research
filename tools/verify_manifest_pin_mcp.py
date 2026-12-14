"""Exercise the proposed pin cases over stdio and recheck the same inputs inside the worker."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from verify_layout import compare, load, stdio_session
from verify_manifest_pin import FOLDER, FORMAT, KEY, MISMATCH, cases, images, samples
from verify_manifest_swap import LOCAL, check_plan, read_draft, request


def verify(server, installation, cam_exe):
    inputs = samples()
    expected = load(FOLDER / "expected.json")
    with TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        source = root / "input"
        (source / "images").mkdir(parents=True)
        path = source / "pair.mm.json"
        files = [source / f"images/{i}.osd" for i in range(2)]
        env = dict(MM19_HOME=str(installation), MM_CAM_EXE=str(cam_exe), TEMP=temp, TMP=temp, TMPDIR=temp)
        with patch.dict(os.environ, env), stdio_session(server, installation, timeout=120) as send:
            def call(tool, args, expected_error=None):
                result = send("tools/call", dict(name=tool, arguments=args))
                text = result["content"][0]["text"]
                if expected_error and result.get("isError") and text.rsplit(": ", 1)[-1] == expected_error:
                    return
                if expected_error or result.get("isError"):
                    raise ValueError(f"{tool}, expected {expected_error}, got {text[:170]}")
                return json.loads(text)

            for case, name, layout in cases(inputs):
                path.write_bytes(inputs[name])
                code = expected["results"][case]
                if case == "duplicate":
                    # Preserve both keys over the raw worker pipe. Python dicts drop duplicate names.
                    job = b'{"path":' + json.dumps(str(path)).encode() + b',"layout":' + layout + b',"poses":{}}'
                    proc = subprocess.run(["dotnet", str(server), "--milling-worker"], input=job,
                                          capture_output=True, timeout=30, cwd=root)
                    if proc.returncode != 1 or proc.stderr.strip().decode() != code or proc.stdout:
                        raise ValueError(f"Duplicate key response {proc.stderr[:100]}")
                    wire = layout.decode().replace("\r", "").replace("\n", "")
                    dumps = json.dumps
                    with patch("verify_exchange.json.dumps",
                               side_effect=lambda obj: dumps(obj).replace('"DUPLICATE_LAYOUT"', wire)):
                        args = dict(path=str(path), layout="DUPLICATE_LAYOUT")
                        call("preview_machine_layout", args, FORMAT)
                        call("create_milling_draft", dict(args, poses={}), FORMAT)
                    continue
                args = dict(path=str(path), layout=json.loads(layout))
                report = call("preview_machine_layout", args, None if code == "ok" else code)
                if code == "ok":
                    compare(expected["assignments"], report["assignments"])
            print("23 preview cases, duplicate via worker and draft verified")

            args = request(path)
            args["layout"] = load(FOLDER / "layout.json")
            preview = dict(path=str(path), layout=args["layout"])
            base = [dict(p, matrixRowMajor=p["matrixRowMajor"].copy()) for p in args["poses"]["placements"]]
            base[0]["matrixRowMajor"][11] += 400  # Z is the first binding in layout.json.
            world = dict(frame="Base", units="mm", placements=base)
            path.write_bytes(inputs["b"])
            for name in ("preview_machine_layout", "inspect_machine_layout", "preview_machine_placements",
                         "localize_milling_poses", "check_milling_export", "create_milling_draft"):
                extra = ({"poses": {}} if name in ("preview_machine_placements", "check_milling_export",
                                                    "create_milling_draft") else
                         {"basePoses": {}} if name == "localize_milling_poses" else {})
                for pin, code in ((expected["sha256"]["a"], MISMATCH), (None, FORMAT)):
                    invalid = dict(args["layout"], manifestSha256=pin, bindings=[])
                    call(name, dict(path=str(path), layout=invalid, **extra), code)
            if list(root.rglob("MM_*.xml")):
                raise ValueError("Invalid input produced a draft")
            print("All six tools reject stale and null pins before missing OSD, assignments or poses")

            path.write_bytes(inputs["a"])
            for p, data in zip(files, images("a"), strict=True):
                p.write_bytes(data)
            call("preview_machine_layout", preview)
            inspection = call("inspect_machine_layout", preview)
            if not inspection["geometryChecked"] or not inspection["assemblyComplete"]:
                raise ValueError("Unexpected inspection")
            poses = call("localize_milling_poses", dict(preview, basePoses=world))["poses"]
            if poses["placements"] != args["poses"]["placements"][::-1]:
                raise ValueError("Unexpected localization")
            placed = call("preview_machine_placements", args)
            if [r["matrixRowMajor"] for r in placed["assignments"]] != [LOCAL["X"], LOCAL["Z"]]:
                raise ValueError("Unexpected placement")
            check_plan(call("check_milling_export", args), json.loads(inputs["a"]), "XZ")
            first, digest = read_draft(root, call("create_milling_draft", args), False)
            for p, data in zip(files, images("b"), strict=True):
                p.write_bytes(data)
            check_plan(call("check_milling_export", args), json.loads(inputs["a"]), "XZ", invalid=True)
            call("create_milling_draft", args, "MILLING_INPUT_REJECTED")
            path.write_bytes(inputs["b"])
            call("check_milling_export", args, MISMATCH)
            call("create_milling_draft", args, MISMATCH)
            if list(root.rglob("MM_*.xml")) != [first]:
                raise ValueError("Unexpected output on rejected replacement")

            # The known B fixture has the opposite assignment and corresponding local poses.
            revised = request(path, revised=True)
            revised["layout"][KEY] = expected["sha256"]["b"]
            check_plan(call("check_milling_export", revised), json.loads(inputs["b"]), "ZX")
            last, other = read_draft(root, call("create_milling_draft", revised), False)
            if first == last or digest != other or sha256(path.read_bytes()).hexdigest() != expected["sha256"]["b"]:
                raise ValueError("Review did not restore the original images")
            print("Both replacements rejected, reviewed B reproduced both output images")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("server", "installation", "cam_exe"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    verify(*(p.resolve(strict=True) for p in (args.server, args.installation, args.cam_exe)))
