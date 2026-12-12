"""Write independent synthetic v1/v2 streams and compare the reader with MachineCore."""
import csv
import io
from pathlib import Path
import struct
import subprocess
import tempfile

from audit_osd import DEST, decode


def sample(version):
    head = bytearray(105 if version == 2 else 165)
    title = f"OpenGL stream file (version {version}.00)".encode("ascii")
    head[0] = len(title)
    head[1:1+len(title)] = title
    struct.pack_into("<i", head, 101, version)
    def record(code, fmt="", *values):
        head.extend(struct.pack("<B" + fmt, code, *values))
    record(6, "8d", 0, 0, 0, 5, 6, 7, 0, 0)
    record(7, "16d", 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1, 0, 17, -23, 12, 1)
    for mode in (4, 5, 6, 1, 2, 3):
        if version == 2:
            record(5, "B", int(mode >= 4))
        else:
            record(5)
        record(0, "i", mode)
        record(4, "3f", 0.1, mode / 8, 0.75)
        record(2, "3f", 0, 0, 1)
        for i, v in enumerate([(0,0,0), (5,0,0), (0,6,0), (1,2,7)]):
            if i == 3 and mode in (1,4):
                break
            if i == 1:
                record(4, "3f", 0.2, 0.9, 0.5)
            record(3, "3f", *v)
        record(1)
    for _ in range(2):
        record(8, "6d", 1, 2, 3, 0, 1, 0)
        record(9, "9d", 0, 0, 0, 1, 2, 3, 0, 1, 0)
        record(10, "13d", 0, 0, 0, 0, 0, 1, 2, 2, 0, 0, 0, 2, 0)
    return bytes(head)


def test_streams():
    with tempfile.TemporaryDirectory(dir=DEST) as temp:
        for version in (1, 2):
            path = Path(temp, f"sample{version}.osd")
            path.write_bytes(sample(version))
        probe = Path(__file__).with_name("Probe-OSDLibrary.ps1")
        command = "& $args[0] -Library $args[1] | ConvertTo-Csv"
        result = subprocess.run(["pwsh", "-NoProfile", "-CommandWithArgs", command, str(probe), temp],
                                check=True, stdout=subprocess.PIPE)
        rows = list(csv.DictReader(io.StringIO(result.stdout.decode("utf-8-sig"))))
        assert len(rows) == 2
        for row in rows:
            data = (Path(temp) / row["File"]).read_bytes()
            measured, modes, _ = decode(data)
            assert measured["Version"] == int(row["File"][6])
            assert measured["Snaps"] == 3 and measured["RawSnaps"] == 6 and len(modes) == 6
            for key, value in measured.items():
                if key != "RawSnaps":
                    assert str(value) == row[key], (key, value, row[key])
            print(row["File"], len(data), "bytes, all checks passed")


if __name__ == "__main__":
    test_streams()
