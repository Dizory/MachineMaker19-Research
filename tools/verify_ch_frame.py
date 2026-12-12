"""Compare a manual reconstruction with CHMaker's original x64 instructions in an emulator."""
import hashlib
import json
import math
import random
import struct
import sys

from decompile_install import CACHE, DEST, ROOT

sys.path.insert(0, str(CACHE / "tools/geometry-python"))
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64
from unicorn.x86_const import UC_X86_REG_RSP, UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_RIP


def frame(origin, direction, orientation_only=False):
    """Reconstruction of 00596660 for finite inputs, in the order stored in memory."""
    z = direction
    axis = 0 if abs(z[0]) > abs(z[1]) else 1
    if abs(z[2]) - abs(z[axis]) > 1e-5:
        axis = 2
    first, second = (axis + 1) % 3, (axis + 2) % 3
    if z[axis] <= 0:
        first, second = second, first
    radius = math.sqrt(z[first] ** 2 + z[second] ** 2)
    x, y = [0.0] * 3, [0.0] * 3
    if radius <= 1e-12:
        x[first] = y[second] = 1.0
        if orientation_only:
            z = [0.0] * 3
            z[axis] = -1.0 if direction[axis] < 0 else 1.0
    else:
        x[first] = z[first] / radius * abs(z[axis])
        x[second] = z[second] / radius * abs(z[axis])
        x[axis] = -radius * ((z[axis] > 0) - (z[axis] < 0))
        for i in range(3):
            j, k = (i + 1) % 3, (i + 2) % 3
            y[i] = z[j] * x[k] - z[k] * x[j]
    if orientation_only:
        origin = (0., 0., 0.)
    return (*x, 0, *y, 0, *z, 0, *origin, 1)


def verify(module, digest, address, orientation_only=False):
    data = (ROOT / module).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Image changed: {module}")
    pe = pefile.PE(data=data, fast_load=True)
    cpu = Uc(UC_ARCH_X86, UC_MODE_64)
    base = pe.OPTIONAL_HEADER.ImageBase
    cpu.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage)
    cpu.mem_write(base, pe.get_memory_mapped_image())
    cpu.mem_map(0x3000000, 0x20000)
    stack, output, a, b, stop = 0x300fff8, 0x3011000, 0x3012000, 0x3013000, 0x3014000
    rng = random.Random(19)
    directions = [(0., 0., 0.), (1., 1., 1.), (1., 0., 1.00001), (1., 0., 1.00002)]
    for sign in (-1, 1):
        for offset in (0., 1e-13, 1e-12, 1e-11):
            for d in range(3):
                vector = [offset, 0., float(sign)]
                directions.append(tuple(vector[d:] + vector[:d]))
    directions.extend(tuple(rng.uniform(-2, 2) for _ in range(3)) for _ in range(256))
    for z in directions:
        origin = tuple(rng.uniform(-100, 100) for _ in range(3))
        cpu.mem_write(stack, struct.pack("<Q", stop))
        cpu.mem_write(output, bytes([0xcd]) * 128)
        cpu.mem_write(a, struct.pack("<3d", *origin))
        cpu.mem_write(b, struct.pack("<3d", *z))
        for register, value in [(UC_X86_REG_RSP, stack), (UC_X86_REG_RCX, output),
                                (UC_X86_REG_RDX, b if orientation_only else a), (UC_X86_REG_R8, b)]:
            cpu.reg_write(register, value)
        cpu.emu_start(address, stop, count=1000)
        if cpu.reg_read(UC_X86_REG_RIP) != stop:
            raise RuntimeError("The emulation did not return")
        observed = struct.unpack("<16d", cpu.mem_read(output, 128))
        expected = frame(origin, z, orientation_only)
        if not all(math.isclose(x, y, rel_tol=1e-13, abs_tol=1e-14) for x, y in zip(expected, observed)):
            raise AssertionError((z, expected, observed))
    report = dict(sha256=digest, address=f"{address:08x}",
                  verified=len(directions), components=16, rel_tol=1e-13, abs_tol=1e-14)
    (DEST / f"frame-{address:08x}.json").write_text(json.dumps(report, indent=2))
    print(f"{module} {address:08x}: {len(directions)} matrices verified, 16 components each")


if __name__ == "__main__":
    verify("CHMaker/CHMaker.dll", "24ae439b4bdc290c3fc64792f50ac69ff8883e980fa255fb568412dde187bb55", 0x596660)
    geometry = "5e5145229a065c729d71b12fed2a489d614ce2155d05ed2b7f544b9e3e673458"
    verify("OSDMaker/bin/GeomModelUI.dll", geometry, 0x802b70)
    verify("OSDMaker/bin/GeomModelUI.dll", geometry, 0x802900, orientation_only=True)
