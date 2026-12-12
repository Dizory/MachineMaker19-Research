"""Verify the alternate return paths of OSDMaker 00950db0 against the installed instructions."""
import hashlib
import itertools
import json
import math
import struct
import sys

from decompile_install import CACHE, DEST, ROOT

sys.path.insert(0, str(CACHE / "tools/geometry-python"))
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64
from unicorn.x86_const import UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSP, UC_X86_REG_XMM0


def reconstructed(mode, values, field_320):
    if mode == 1:
        return values[-1] if values else 0.0
    return math.tau if field_320 == 0.0 else 4.0


def verify(module, digest, address):
    data = (ROOT / "OSDMaker/bin" / module).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"Image changed: {module}")
    pe = pefile.PE(data=data, fast_load=True)
    cpu = Uc(UC_ARCH_X86, UC_MODE_64)
    cpu.mem_map(pe.OPTIONAL_HEADER.ImageBase, pe.OPTIONAL_HEADER.SizeOfImage)
    cpu.mem_write(pe.OPTIONAL_HEADER.ImageBase, pe.get_memory_mapped_image())
    cpu.mem_map(0x2000000, 0x20000)
    stack, obj, array, stop = 0x200fff8, 0x2011000, 0x2012008, 0x2014000
    count = 0
    for mode, values, field, flag in itertools.product(
            (0, 1, 2, -1), (None, (), (3.5,), (1.25, -2.0, 9.5)), (0., -0., 1., -4., math.nan), (0, 1)):
        cpu.mem_write(stack, struct.pack("<Q", stop))
        cpu.mem_write(obj + 0x380, struct.pack("<Q", array if values is not None else 0))
        if values is not None:
            cpu.mem_write(array - 8, struct.pack("<Q" + "d" * len(values), len(values), *values))
        cpu.mem_write(obj + 0x320, struct.pack("<d", field))
        cpu.mem_write(obj + 0x300, bytes([flag]))
        cpu.reg_write(UC_X86_REG_RSP, stack)
        cpu.reg_write(UC_X86_REG_RCX, obj)
        cpu.reg_write(UC_X86_REG_RDX, mode)
        cpu.emu_start(address, stop, count=100)
        if cpu.reg_read(UC_X86_REG_RIP) != stop:
            raise RuntimeError("The emulation did not return")
        observed, = struct.unpack("<d", cpu.reg_read(UC_X86_REG_XMM0).to_bytes(16, "little")[:8])
        if observed != reconstructed(mode, values, field):
            raise AssertionError((mode, values, field, flag, observed))
        count += 1
    result = dict(sha256=digest, address=f"{address:08x}", verified=count)
    (DEST / f"branch-{address:08x}.json").write_text(json.dumps(result))
    print(f"{module} {address:08x}: {count} cases verified")


if __name__ == "__main__":
    verify("OSDMaker.dll", "e08f4e42c557abc2c617a7528f4bf90f1253f0b0491643ff55a94725a7750464", 0x950db0)
    verify("GeomModelUI.dll", "5e5145229a065c729d71b12fed2a489d614ce2155d05ed2b7f544b9e3e673458", 0xdb1f00)
