"""Extract the single-file .NET bundle in SendSupportMessage using its local SDK manifest offset."""
import csv
import hashlib
import io
import os
import struct
import subprocess
import zlib

from decompile_install import DEST, ROOT, process_nested


def read_string(reader):
    length = 0
    for shift in range(0, 35, 7):
        byte, = reader.read(1)
        length |= (byte & 127) << shift
        if byte < 128:
            data = reader.read(length)
            if len(data) != length:
                raise ValueError("Truncated bundle string")
            return data.decode("utf-8")
    raise ValueError("Invalid bundle string length")


def main():
    path = ROOT / "SendSupportMessage/SendSupportMessage.exe"
    bundle = path.read_bytes()
    sdk_probe = """
$sdk=Get-ChildItem "$env:ProgramFiles/dotnet/sdk" -Directory | Sort-Object LastWriteTime -Descending
$dll=$sdk | ForEach-Object {Join-Path $_.FullName 'Microsoft.NET.HostModel.dll'} | Where-Object {Test-Path $_} | Select-Object -First 1
[void][Reflection.Assembly]::LoadFrom($dll)
[long]$offset=0
if (![Microsoft.NET.HostModel.AppHost.HostWriter]::IsBundle($env:MM19_BUNDLE_HOST,[ref]$offset)) {throw 'Expected a .NET bundle'}
$offset
"""
    offset = int(subprocess.check_output(["pwsh", "-NoProfile", "-Command", sdk_probe],
        env=dict(os.environ, MM19_BUNDLE_HOST=str(path))))
    reader = io.BytesIO(bundle)
    reader.seek(offset)
    major, minor, count = struct.unpack("<IIi", reader.read(12))
    bundle_id = read_string(reader)
    if major not in (2, 6) or minor != 0:
        raise ValueError(f"Unexpected manifest version {major}.{minor}")
    reader.read(40)  # deps.json and runtimeconfig.json ranges, flags
    folder = DEST / "support-bundle"
    files = folder / "files"
    files.mkdir(parents=True, exist_ok=True)
    rows = []
    seen = set()
    for _ in range(count):
        start, length = struct.unpack("<qq", reader.read(16))
        compressed = struct.unpack("<q", reader.read(8))[0] if major >= 6 else 0
        kind, = reader.read(1)
        name = read_string(reader)
        target = (files / name).resolve()
        if not target.is_relative_to(files.resolve()) or target in seen:
            raise ValueError(f"Invalid manifest entry {name}")
        seen.add(target)
        size = compressed or length
        if min(start, length, compressed) < 0 or start + size > offset:
            raise ValueError(f"Invalid byte range for {name}")
        data = bundle[start:start + size]
        if compressed:
            data = zlib.decompress(data, -15)
        if len(data) != length:
            raise ValueError(f"Length mismatch in {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        rows.append(dict(name=name, file_type=kind, offset=start, bytes=length,
                         compressed=compressed, sha256=hashlib.sha256(data).hexdigest()))
    with (folder / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"Bundle {major}.{minor}, ID {bundle_id}, {count} entries", flush=True)
    process_nested("support-bundle")


if __name__ == "__main__":
    main()
