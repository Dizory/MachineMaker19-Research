"""Local, non-destructive OSD exchange using external SolidCraft plugins and the OSD skill."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from verify_step_import_mcp import stdio_session
from verify_step_facet_package_mcp import call

# Original distributions stay external. Release v0.4.1 and Dizory/sprutcam-osd-skill 1eedf88.
PACKAGES = {
    "solidcraft-osd-0.4.0.zip": ("9f246d3281dda330413009c1a07c22cf1fd2c7f182c922163f1e96eb6f404475",
                                 "solidcraft-osd", {"component.list", "model.mesh"}, {"formats@0.2"}),
    "solidcraft-osd-import-0.4.1.zip": ("728dedd7e4e2e7d6a388b4afb3866ab3cc9de91d45e97e34ef3ce4b6a6c3b6a9",
                                        "solidcraft-osd-import", set(), {"formats@0.2", "evaluate@0.2"}),
}
SKILL = "95f58b898ad6b456d9e1ca89976363b0683721cc79ef13c9c72232f687ec97e0"
TOOL = "compare_osd_placement"
LIMIT = 32 * 1024 * 1024
IDENTITY = [int(i % 5 == 0) for i in range(16)]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path, limit=LIMIT):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError("Empty file or size limit exceeded")
    return raw


def cmd(name, **params):
    return {"command": name, "params": params}


class Exchange:
    """One private CLI profile per job. Never connects to an open desktop document."""

    def __init__(self, root, cli, packages, skill):
        self.root, self.cli, self.packages = root, cli, packages
        self.env = os.environ.copy()
        for key in ("LOCALAPPDATA", "APPDATA", "SOLIDCRAFT_SETTINGS_DIR", "TEMP", "TMP", "TMPDIR"):
            folder = root / key
            folder.mkdir()
            self.env[key] = str(folder)
        self.ready = False
        self.script = root / "osd.py"
        data = read(skill / "skills/sprutcam-osd/scripts/osd.py", 65536)
        if sha(data) != SKILL:
            raise ValueError("Unexpected OSD skill version")
        self.script.write_bytes(data)

    def invoke(self, args, data=None):
        p = subprocess.run(args, cwd=self.root, env=self.env, input=data, capture_output=True,
                           encoding="utf-8", timeout=90, check=False)
        if p.returncode:
            raise RuntimeError(p.stderr[-1000:] or "External command failed")
        return json.loads(p.stdout)

    def skill(self, action, *args):
        return self.invoke([sys.executable, "-I", "-B", self.script, action, *args])

    def run(self, *commands, save=None, source=None):
        args = [self.cli, "run", "-", "--results", "--plugins-dir", self.root / "plugins",
                "--param-check", "strict"]
        if save is not None:
            args.extend(["--save", save])
        if source is not None:
            args.extend(["--in", source])
        return self.invoke(args, json.dumps({"commands": commands}))

    def prepare(self):
        if self.ready:
            return
        for name, (pin, plugin, commands, capabilities) in PACKAGES.items():
            raw = read(self.packages / name, 1024 * 1024)
            if sha(raw) != pin:
                raise ValueError(f"Unexpected plugin archive: {name}")
            archive = self.root / name
            archive.write_bytes(raw)
            dry, = self.run(cmd("plugin.install", path=str(archive), dry_run=True))
            if (dry["archive"] != pin or dry["id"] != plugin or any(dry["permissions"].values())
                    or set(dry["commands"]) != commands or set(dry["capabilities"]) != capabilities):
                raise ValueError("Unexpected plugin permissions or identity")
            self.run(cmd("plugin.install", path=str(archive), archive=pin, approval=dry["approval"]))
        self.ready = True

    def exchange(self, send, raw, allow_empty, edited=None):
        source, result = self.root / "source.osd", self.root / "result.osd"
        source.write_bytes(raw)
        baseline = compare(send, source, source)["before"]
        if baseline["metadataOnly"]:
            if edited is not None:
                raise ValueError("An empty axis cannot be replaced by a CAD document")
            if not allow_empty:
                raise ValueError("Explicit --allow-empty-axis required for a metadata-only OSD")
            result.write_bytes(raw)
            report = compare(send, source, result)
            if not report["emptyPreserved"]:
                raise ValueError("Empty axis was changed")
            return raw, dict(route="EMPTY_AXIS", cadRun=False, comparison=report)
        if not baseline["surfaceVertices"]:
            raise ValueError("No surface vertices. Keep line-only OSD outside SolidCraft.")
        if not raw.startswith((b"+SprutCAM:", b"+ The CAM:")) or raw[105] != 6:
            raise ValueError("SolidCraft exchange requires a supported signature and initial Box")
        self.prepare()
        # The skill accepts only The CAM. Normalize the signature of a diagnostic copy, never the source.
        diagnostic = self.root / "diagnostic.osd"
        diagnostic.write_bytes(b"+ The CAM" + raw[9:])
        export = cmd("file.export", path=str(result), format="solidcraft-osd.write",
                     options={"signature": "The CAM"})
        component = self.root / "component.sc"
        if edited is None:
            opened, _ = self.run(cmd("file.import", path=str(source), options={"solid": False}),
                                 export, save=component)
            if opened.get("errors", 0) or opened["loss_report"]["details"]["solid"]:
                raise ValueError("Mesh-only import failed")
        else:
            component.write_bytes(edited)
            self.run(export, source=component)
        comparison = compare(send, source, result)
        detail = self.skill("compare", diagnostic, result)
        if (detail["same_payload"] != comparison["samePayload"] or
                detail["first"]["payload_sha256"] != baseline["payloadSha256"] or
                detail["second"]["sha256"] != comparison["after"]["sha256"] or
                read(source) != raw):
            raise ValueError("Skill and MCP disagree or input changed")
        if comparison["after"]["matrixRowMajor"] != IDENTITY or not comparison["after"]["surfaceVertices"]:
            raise ValueError("Unexpected placement after export")
        if edited is None and not comparison["boundsMatch"]:
            raise ValueError("Unedited mesh changed bounds")
        return read(result), dict(route="MESH" if edited is None else "EDITED", cadRun=True,
                                  documentSha256=sha(read(component, 96 * 1024 * 1024)),
                                  requiresReview=True, comparison=comparison,
                                  skillSamePayload=detail["same_payload"],
                                  signatureAdaptedForSkill=raw != read(diagnostic))


def compare(send, before, after):
    return call(send, TOOL, dict(beforePath=str(before), afterPath=str(after),
                                 beforeSha256=sha(read(before)), afterSha256=sha(read(after))))


def arguments(description):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("server", type=Path, help="MachineMakerMcp.dll")
    parser.add_argument("packages", type=Path, help="Folder containing both original v0.4.1 ZIP files")
    parser.add_argument("skill", type=Path, help="Root of sprutcam-osd-skill")
    parser.add_argument("--cli", type=Path, default=shutil.which("solidcraft-cli"))
    return parser


def execute(args, job):
    if not args.cli:
        raise ValueError("SolidCraft CLI was not found")
    with TemporaryDirectory(prefix="mm-osd-") as temp:
        root = Path(temp).resolve()
        bridge = Exchange(root, args.cli.resolve(strict=True), args.packages, args.skill)
        with stdio_session(args.server.resolve(strict=True), root / "absent", root, root / "TEMP") as send:
            return job(bridge, send)


def convert(args):
    if args.source.suffix.lower() != ".osd":
        raise ValueError("Expected a single .osd file")
    raw = read(args.source)
    if sha(raw) != args.sha256:
        raise ValueError("Source digest mismatch")
    edited = None
    if args.edited_sc is not None:
        document, expected = args.edited_sc
        if Path(document).suffix.lower() != ".sc":
            raise ValueError("Expected a single SolidCraft document")
        edited = read(Path(document), 96 * 1024 * 1024)
        if sha(edited) != expected:
            raise ValueError("Document digest mismatch")

    def job(bridge, send):
        data, report = bridge.exchange(send, raw, args.allow_empty_axis, edited)
        if read(args.source) != raw or sha(data) != report["comparison"]["after"]["sha256"]:
            raise ValueError("Source or output changed during exchange")
        files = {args.source.name: data, "report.json": json.dumps(report, indent=2).encode()}
        if report["cadRun"]:
            files["component.sc"] = read(bridge.root / "component.sc", 96 * 1024 * 1024)
            if sha(files["component.sc"]) != report["documentSha256"]:
                raise ValueError("SolidCraft document changed during exchange")
        args.output.mkdir(exist_ok=False)
        for name, content in files.items():
            with (args.output / name).open("xb") as target:
                target.write(content)
        return report

    return execute(args, job)


if __name__ == "__main__":
    parser = arguments(__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("sha256")
    parser.add_argument("output", type=Path, help="New directory for the candidate and report")
    parser.add_argument("--allow-empty-axis", action="store_true")
    parser.add_argument("--edited-sc", nargs=2, metavar=("DOCUMENT", "SHA256"),
                        help="Export a trusted edited single-component .sc and report changed bounds")
    print(json.dumps(convert(parser.parse_args()), indent=2))
