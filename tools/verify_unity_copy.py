"""Reproduce the reachable paths of UnityPlayer 18176b9e0 on bounded buffers."""
import hashlib
import itertools
import json
import struct
import sys

from decompile_install import CACHE, DEST, ROOT

sys.path.insert(0, str(CACHE / "tools/geometry-python"))
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64
from unicorn.x86_const import UC_X86_REG_RSP, UC_X86_REG_RCX, UC_X86_REG_RAX, UC_X86_REG_RIP


def expected(mode, count, offset, present, src, dest):
    if mode not in (1, 2, 3, 4, 5) or not present or not offset:
        return dest, offset
    size = ((4, 8, 12, 16, 16)[mode - 1] * count) & 0xffffffff
    if offset + size > len(dest) or size > len(src):
        raise ValueError("Check fixture size")
    return dest[:offset] + src[:size] + dest[offset + size:], 0


def main():
    data = (ROOT / "UnityPlayer.dll").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != "dc005461655b67912029eea6bcc303fe244c3a336e2046107f934b901ab9ce2b":
        raise ValueError("Unexpected UnityPlayer build")
    with pefile.PE(data=data, fast_load=True) as image:
        cpu = Uc(UC_ARCH_X86, UC_MODE_64)
        base = image.OPTIONAL_HEADER.ImageBase
        cpu.mem_map(base, image.OPTIONAL_HEADER.SizeOfImage)
        cpu.mem_write(base, image.get_memory_mapped_image())
    cpu.mem_map(0x3000000, 0x20000)
    stack, obj, src, dest, stop = 0x300fff8, 0x3011000, 0x3012000, 0x3013000, 0x3014000
    source = bytes(range(128))
    empty = bytes([0xcd]) * 256
    n = 0
    for mode, count, offset, present in itertools.product(
            [-1, *range(17)], [0, 1, 2, 3, 8], [0, 1, 23], [False, True]):
        cpu.mem_write(src, source)
        cpu.mem_write(dest, empty)
        cpu.mem_write(stack, struct.pack("<Q", stop))
        cpu.mem_write(obj + 0x28, struct.pack("<i", mode))
        cpu.mem_write(obj + 0x60, struct.pack("<I", count))
        cpu.mem_write(obj + 0x230, struct.pack("<Q", dest))
        cpu.mem_write(obj + 0x240, struct.pack("<Q", src if present else 0))
        cpu.mem_write(obj + 0x250, struct.pack("<I", offset))
        cpu.reg_write(UC_X86_REG_RSP, stack)
        cpu.reg_write(UC_X86_REG_RCX, obj)
        cpu.emu_start(0x18176b9e0, stop, count=1000)
        actual = cpu.mem_read(dest, 256), struct.unpack("<I", cpu.mem_read(obj + 0x250, 4))[0]
        if (cpu.reg_read(UC_X86_REG_RIP) != stop or cpu.reg_read(UC_X86_REG_RAX) != 0
                or actual != expected(mode, count, offset, present, source, empty)):
            raise AssertionError((mode, count, offset, present))
        n += 1
    result = dict(sha256=digest, address="18176b9e0", verified=n)
    (DEST / "unity-copy.json").write_text(json.dumps(result, indent=2))
    print(result)


if __name__ == "__main__":
    main()
