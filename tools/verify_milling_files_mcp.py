"""Cross-check a relocated synthetic draft over MCP without loading MachineCore or parsing its XML."""
import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from verify_layout import stdio_session
from verify_milling_files import FORMAT, UNSAFE, compare, materialize, pinned, verify as controls

TOOL = "check_milling_files"


def check(send, root, inventory, expected=None, error=None):
    reply = send("tools/call", dict(name=TOOL, arguments=dict(path=str(root), inventory=inventory)))
    text = reply["content"][0]["text"]
    if error and reply.get("isError") and text.rsplit(": ", 1)[-1] == error:
        return
    if error or reply.get("isError"):
        raise ValueError(f"Expected {error}, got {text[:160]}")
    report = json.loads(text)
    if (expected is None or report["schema"] != "mm.milling-files-check/1"
            or report["matches"] is not expected["matches"]
            or any(report[k] != expected[k] for k in ("missing", "changed", "extra"))
            or any(report[k] is not False for k in ("authenticityChecked", "camVerified", "motionChecked", "chChecked"))):
        raise ValueError(f"Unexpected result for {root.name}")


def verify(server, installation):
    with TemporaryDirectory() as temp, stdio_session(server, installation, timeout=90) as send:
        spec, = [t for t in send("tools/list", {})["tools"] if t["name"] == TOOL]
        schema = spec["inputSchema"]
        if (spec["annotations"]["readOnlyHint"] is not True or set(schema["required"]) != {"path", "inventory"}
                or set(schema["properties"]) != {"path", "inventory"}):
            raise ValueError("Unexpected tool declaration")
        controls(lambda root, inventory, expected: check(send, root, inventory, expected))

        folder = Path(temp).resolve()
        inventory, files = pinned()
        changed_case = files.copy()
        changed_case["Images/x.osd"] = changed_case.pop("Images/X.osd")
        root = folder / "Регистр"
        materialize(root, changed_case)
        check(send, root, inventory, dict(matches=False, missing=["Images/X.osd"], changed=[], extra=["Images/x.osd"]))
        root = folder / "Проверка"
        materialize(root, files)
        for override, error in ((dict(path="Images/../x.osd"), UNSAFE), (dict(size=True), FORMAT),
                                (dict(size=0), FORMAT), (dict(sha256="A"*64), FORMAT), (dict(extra=0), FORMAT)):
            bad = deepcopy(inventory)
            bad["files"][0].update(override)
            check(send, root, bad, error=error)
        check(send, root, dict(inventory, files=inventory["files"][::-1]), error=FORMAT)
        check(send, root, dict(inventory, files=inventory["files"]*2), error=FORMAT)
        check(send, folder / "absent", inventory, error="FILES_NOT_FOUND")
        linked = folder / "links"
        materialize(linked, files)
        os.link(linked / "Images/X.osd", folder / "alias.osd")
        check(send, linked, inventory, error=UNSAFE)
        unknown = folder / "nested"
        materialize(unknown, files)
        (unknown / "unplanned").mkdir()
        check(send, unknown, inventory, error=UNSAFE)
        check(send, root, inventory, dict(matches=True, missing=[], changed=[], extra=[]))
        if not compare(root, inventory)["matches"]:
            raise ValueError("Recovery changed the copy")
        print("12 copy comparisons, 10 rejections and successful recovery")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("server", type=Path)
    parser.add_argument("installation", type=Path, nargs="?")
    args = parser.parse_args()
    verify(args.server.resolve(strict=True), args.installation.resolve(strict=True) if args.installation else None)
