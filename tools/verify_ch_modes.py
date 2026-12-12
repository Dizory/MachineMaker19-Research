"""Verify the five CHMaker parameter records against the installed x64 method."""
import hashlib
import json
import struct
import sys

from decompile_install import CACHE, DEST, ROOT

sys.path.insert(0, str(CACHE / "tools/geometry-python"))
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64
from unicorn.x86_const import UC_X86_REG_RSP, UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_RIP


def main():
    data = (ROOT / "CHMaker/CHMaker.dll").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != "24ae439b4bdc290c3fc64792f50ac69ff8883e980fa255fb568412dde187bb55":
        raise ValueError("Unexpected CHMaker build")
    with pefile.PE(data=data, fast_load=True) as pe:
        cpu = Uc(UC_ARCH_X86, UC_MODE_64)
        base = pe.OPTIONAL_HEADER.ImageBase
        cpu.mem_map(base, pe.OPTIONAL_HEADER.SizeOfImage)
        cpu.mem_write(base, pe.get_memory_mapped_image())
    cpu.mem_map(0x3000000, 0x20000)
    stack, output, stop = 0x300fff8, 0x3011000, 0x3014000
    expected = [(64, 100000, 1., 5, 1, 0, 64, 2, 0),
                (64, 400000, 1., 10, 1, 0, 64, 2, 0),
                (128, 5000000, .1, 10, 1, 0, 1000, 2, 1),
                (128, 10000000, .01, 15, 1, 0, 1000, 2, 1),
                (256, 10000000, .01, 32, 1, 0, 1000, 2, 1)]
    for mode, reference in enumerate(expected):
        cpu.mem_write(output, b"\xcc" * 40)
        cpu.mem_write(stack, struct.pack("<Q", stop))
        cpu.reg_write(UC_X86_REG_RSP, stack)
        cpu.reg_write(UC_X86_REG_RCX, output)
        cpu.reg_write(UC_X86_REG_RDX, mode)
        cpu.emu_start(0x6b9f50, stop, count=256)
        observed = struct.unpack("<IIdIB3xIIIB3x", cpu.mem_read(output, 40))
        if cpu.reg_read(UC_X86_REG_RIP) != stop or observed != reference:
            raise AssertionError((mode, observed))
        print(mode, observed)
    result = dict(sha256=digest, address="006b9f50", offsets=[0,4,8,16,20,24,28,32,36], modes=expected)
    (DEST / "ch-modes.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
