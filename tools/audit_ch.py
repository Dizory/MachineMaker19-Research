"""Exercise CHMaker on private OSD copies and cross-check CH records with MachineCore."""
import csv
import argparse
import ctypes
import io
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from decompile_install import ROOT, DEST
from probe_native import bind

SOURCE = ROOT.parent / "Machines/Schemas/Abstract/Images/LowerEDMHead.osd"
FORMATS = ["", "16d", "", "3d", "8d", "3i", "d", "3d", "i", "i"]


def decode(data):
    if b"CH stream file (version 1.00)" not in data[1:1+data[0]]:
        raise ValueError("Expected CH v1")
    version, = struct.unpack_from("<i", data, 101)
    mode, pos = 2, 105
    hull = None
    hulls = []
    while pos < len(data):
        code = data[pos]
        fmt = "<" + FORMATS[code]
        values = struct.unpack_from(fmt, data, pos + 1)
        pos += 1 + struct.calcsize(fmt)
        if code == 0:
            if hull is not None:
                raise ValueError("Nested hull")
            hull = {"vertices": [], "indices": []}
        elif code == 2:
            if not hull or not hull["vertices"] or not hull["indices"]:
                raise ValueError("Incomplete hull")
            if min(hull["indices"]) < 0 or max(hull["indices"]) >= len(hull["vertices"]):
                raise ValueError("Triangle index outside the hull")
            hulls.append(hull)
            hull = None
        elif code == 3:
            hull["vertices"].append(values)
        elif code == 5:
            hull["indices"].extend(values)
        elif code == 9:
            mode = values[0]
        elif code != 1:
            hull[code] = values
    if hull is not None or not hulls:
        raise ValueError("No complete geometry")
    return dict(Version=version, Mode=mode, Hulls=len(hulls),
                Vertices=sum(len(h["vertices"]) for h in hulls),
                Triangles=sum(len(h["indices"]) // 3 for h in hulls))


def cube():
    data = bytearray(105)
    title = b"OpenGL stream file (version 2.00)"
    data[0] = len(title)
    data[1:1+len(title)] = title
    struct.pack_into("<i", data, 101, 2)
    data.extend(struct.pack("<B8d", 6, 0,0,0, 10,10,10, 0,0))
    data.extend(struct.pack("<BBBi", 5, 1, 0, 4))
    for axis in range(3):
        for side in (0, 1):
            normal = [0,0,0]
            normal[axis] = 2*side-1
            data.extend(struct.pack("<B3f", 2, *normal))
            for a, b in ((0,0),(1,0),(1,1),(0,0),(1,1),(0,1)):
                p = [0,0,0]
                p[axis] = side * 10
                p[(axis+1)%3], p[(axis+2)%3] = (10*a,10*b) if side else (10*b,10*a)
                data.extend(struct.pack("<B3f", 3, *p))
    data.append(1)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cube", action="store_true")
    parser.add_argument("--modes", type=int, choices=range(5), nargs="+")
    parser.add_argument("--read", type=Path, help="Verify existing output without recomputing")
    args = parser.parse_args()
    work = args.read.resolve(strict=True) if args.read else Path(tempfile.mkdtemp(prefix="ch-presets-", dir=DEST))
    print(work, flush=True)
    modes = sorted(set(args.modes or (range(5) if args.cube else range(4))))
    folder = ROOT / "CHMaker"
    os.chdir(ROOT)
    os.environ["PATH"] += os.pathsep + str(folder)
    result = []
    with os.add_dll_directory(str(folder)):
        dll = ctypes.WinDLL(str(folder / "CHMaker.dll"))
        build = bind(dll, "ConvexDecomposeMeshFromOSDFile", ctypes.c_uint8, ctypes.c_wchar_p,
                     ctypes.c_int, ctypes.POINTER(ctypes.c_wchar), ctypes.c_int)
        for mode in modes:
            path = work / f"part{mode}.ch"
            if not args.read:
                part = work / f"part{mode}.osd"
                if args.cube:
                    part.write_bytes(cube())
                else:
                    shutil.copyfile(SOURCE, part)
                out = ctypes.create_unicode_buffer(32767)
                if not build(str(part), mode, out, len(out)):
                    raise RuntimeError(f"Failed CH preset {mode}")
                path = Path(out.value).resolve()
            if path.parent != work:
                raise ValueError("Unexpected output directory")
            record = decode(path.read_bytes())
            print(mode, record, flush=True)
            if record["Mode"] != mode:
                raise ValueError("Unexpected preset")
            result.append(dict(File=str(path), Bytes=path.stat().st_size, **record))
    command = """
    $ErrorActionPreference = 'Stop'
    [void][Reflection.Assembly]::LoadFrom($args[0])
    Get-ChildItem -LiteralPath $args[1] -Filter '*.ch' | Sort-Object Name | ForEach-Object {
        $mesh = [MachineCore.Helpers.Readers.CHFileReader]::LoadCHFile($_.FullName)
        $v = 0
        $t = 0
        foreach ($h in $mesh.ConvexHulls) {
            $v += $h.Vertices.Count
            $t += $h.Triangles.Count / 3
        }
        [pscustomobject]@{File=$_.FullName; Bytes=$_.Length; Version=$mesh.CHFileVersion;
            Mode=[int]$mesh.PresetMode; Hulls=$mesh.ConvexHulls.Count; Vertices=$v; Triangles=$t}
    } | ConvertTo-Csv
    """
    data = subprocess.check_output(["pwsh", "-NoProfile", "-CommandWithArgs", command,
                                   ROOT / "MachineMaker_Data/Managed/MachineCore.dll", work])
    reference = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    if reference != [{k: str(v) for k, v in row.items()} for row in result]:
        raise ValueError(f"MachineCore mismatch {reference}")
    with (work / "ch-presets.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=result[0].keys())
        writer.writeheader()
        writer.writerows(result)


if __name__ == "__main__":
    main()
