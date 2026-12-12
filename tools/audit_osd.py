"""Reproduce the unoptimized OSD surface stream and compare with MachineCore output."""
from array import array
from collections import Counter
import csv
import hashlib
import math
import struct
import sys

from decompile_install import ROOT, DEST

LIBRARY = ROOT.parent / "Machines/Schemas"
DEFAULT = (0.6, 0.6, 0.6)
IDENTITY = struct.pack("<16d", *(float(i % 5 == 0) for i in range(16)))


def f32(value):
    try:
        return struct.unpack("<f", struct.pack("<f", value))[0]
    except OverflowError:
        return math.copysign(math.inf, value)


def equal_snap(a, b):
    if a == b and all(map(math.isfinite, a)):
        return True
    for i in range(0, len(a), 3):
        x, y, z = [f32(a[j] - b[j]) for j in range(i, i + 3)]
        if not f32(f32(f32(x*x) + f32(y*y)) + f32(z*z)) < f32(9.9999994e-11):
            return False
    return True


def add_snap(op, data, pos, seen, digest):
    """Keep the original doubles for output and use float32 keys for Distinct."""
    n = {8: 6, 9: 9, 10: 13}[op]
    raw = list(struct.unpack_from(f"<{n}d", data, pos))
    if op == 9 and not all(map(math.isfinite, raw[:6])):
        return 0
    if op == 10 and not all(map(math.isfinite, raw[:6] + raw[7:])):
        return 0
    normal = 6 if op == 9 else 3
    for i in range(normal, normal+3):
        raw[i] = -raw[i]
    vectors = raw[:6] + raw[7:] if op == 10 else raw
    packed = struct.pack(f"<{len(vectors)}f", *(f32(x) if abs(x) > 3.4e38 else x or 0.0 for x in vectors))
    bits = struct.unpack(f"<{len(vectors)}i", packed)
    values = struct.unpack(f"<{len(vectors)}f", packed)
    h = 0
    for i in range(0, len(bits), 3):
        h ^= bits[i] ^ (bits[i+1] << 2) ^ (bits[i+2] >> 2)
    key = op, h & 0x7fffffff, f32(raw[6]) if op == 10 else None
    group = seen.setdefault(key, [])
    if any(equal_snap(values, previous) for previous in group):
        return 0
    group.append(values)
    digest.update(struct.pack(f"<B{n}d", op, *raw))
    return 1


def decode(data):
    if sys.byteorder != "little" or array("i").itemsize != 4:
        raise RuntimeError("Requires little endian and 32-bit array('i')")
    version = 2 if b"OpenGL stream file (version 2.00)" in data[:100] else 1
    sizes = (4, 0, 12, 12, 12, int(version == 2), 64, 128, 48, 72, 104)
    pos = 105 if version == 2 else 165
    if len(data) < pos:
        raise ValueError("Incomplete header")
    matrix = IDENTITY
    modes = Counter()
    vertices, normals = bytearray(), bytearray()
    colors = {}
    normal = bytes(12)
    default = color = struct.unpack("<3f", struct.pack("<3f", *DEFAULT))
    lines = snaps = count = normal_count = 0
    box = None
    distinct = 0
    seen = {}
    snap_digest = hashlib.sha256()
    line_digest = hashlib.sha256()
    color_digest = hashlib.sha256()
    rgb = struct.pack("<3f", *default)
    mode = None
    first_color = None
    while pos < len(data):
        op = data[pos]
        pos += 1
        if op >= len(sizes) or pos + sizes[op] > len(data):
            raise ValueError(f"Unknown or incomplete record at {pos-1}")
        end = pos + sizes[op]
        if op == 0:
            if mode is not None:
                raise ValueError("Nested Begin")
            mode, = struct.unpack_from("<i", data, pos)
            modes[mode] += 1
            start = len(vertices) // 12
            first_color = None
            count = normal_count = 0
            if mode in (1, 2, 3):
                lv, ln, lc = bytearray(), bytearray(), bytearray()
        elif op == 1:
            if mode in (1, 2, 3):
                lines += 1
                line_digest.update(struct.pack("<Bii", mode - 1, len(lv)//12, len(ln)//12))
                for buf in (lv, ln, lc):
                    line_digest.update(buf)
            elif mode is not None and 0 <= mode < 10:
                group = colors.setdefault(first_color or default, array("i"))
                indices = array("i")
                if mode == 4:
                    indices.extend(range(start, start + count))
                elif mode in (5, 6):
                    for j in range(start, start + count - 2):
                        indices.extend((start if mode == 6 else j, j + 1, j + 2))
                group.extend(indices)
                group.extend(indices[::-1])
            mode = None
        elif op in (2, 3) and mode is not None and 0 <= mode < 10:
            if op == 2:
                normal = data[pos:end]
            if mode in (1, 2, 3):
                if op == 2:
                    ln.extend(normal)
                else:
                    lv.extend(data[pos:end])
                    lc.extend(rgb)
                    if len(ln) < len(lv):
                        ln.extend(normal)
            else:
                if op == 2:
                    normals.extend(normal)
                    normal_count += 1
                else:
                    first_color = first_color or color
                    color_digest.update(rgb)
                    vertices.extend(data[pos:end])
                    count += 1
                    if normal_count < count:
                        normals.extend(normal)
                        normal_count += 1
        elif op == 4:
            color = struct.unpack_from("<3f", data, pos)
            rgb = data[pos:end]
        elif op == 6:
            box = struct.unpack_from("<6d", data, pos)
        elif op == 7:
            matrix = data[pos:end]
        elif op in (8, 9, 10):
            snaps += 1
            distinct += add_snap(op, data, pos, seen, snap_digest)
        pos = end
    if mode is not None:
        raise ValueError("Missing End")
    digest = hashlib.sha256()
    for shade, group in colors.items():
        color_digest.update(struct.pack("<3f", *shade))
        digest.update(struct.pack("<i", len(group)))
        digest.update(group)
    bounds = "absent"
    if box is not None:
        bounds = "other"
        if all(a <= b for a, b in zip(box[:3], box[3:])):
            bounds = "min-max"
        elif all(a >= b for a, b in zip(box[:3], box[3:])):
            bounds = "max-min"
        if vertices:
            xyz = memoryview(vertices).cast("f")
            lo = [min(xyz[i::3]) for i in range(3)]
            hi = [max(xyz[i::3]) for i in range(3)]
            for name, a, b in [("xyz", lo, hi), ("yz-x", [lo[1],lo[2],-hi[0]], [hi[1],hi[2],-lo[0]])]:
                goal = b + a if bounds == "max-min" else a + b
                if all(math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-4) for x, y in zip(box, goal)):
                    bounds += "/" + name
                    break
    return dict(Version=version, Vertices=len(vertices) // 12, Normals=len(normals) // 12,
                Groups=len(colors), Lines=lines, RawSnaps=snaps, Snaps=distinct,
                SnapHash=snap_digest.hexdigest().upper(),
                ColorHash=color_digest.hexdigest().upper(), LineHash=line_digest.hexdigest().upper(),
                VertexHash=hashlib.sha256(vertices).hexdigest().upper(),
                NormalHash=hashlib.sha256(normals).hexdigest().upper(),
                IndexHash=digest.hexdigest().upper(), MatrixHash=hashlib.sha256(matrix).hexdigest().upper()), modes, bounds


def main():
    modes, totals, mismatches = Counter(), Counter(), Counter()
    with (DEST / "osd-reference.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows or len(rows) != len({r["File"] for r in rows}) or {r["File"] for r in rows} != {
            str(p.relative_to(LIBRARY)) for p in LIBRARY.rglob("*.osd")}:
        raise ValueError("Reference set does not match the OSD library")
    with (DEST / "osd-comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["File", "RawSnaps", "ReaderSnaps", "Box", "Differences"])
        for expected in rows:
            source = LIBRARY / expected["File"]
            result, seen, bounds = decode(source.read_bytes())
            totals[bounds] += 1
            modes.update(seen)
            totals.update({k: v for k, v in result.items() if isinstance(v, int) and k != "Version"})
            totals["ReaderSnaps"] += int(expected["Snaps"])
            diff = [k for k in result if k != "RawSnaps" and str(result[k]) != expected[k]]
            mismatches.update(diff)
            out.writerow([expected["File"], result["RawSnaps"], expected["Snaps"], bounds, " ".join(diff)])
    print(len(rows), dict(totals), dict(modes), dict(mismatches))
    if mismatches:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
