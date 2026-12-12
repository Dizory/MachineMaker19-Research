"""Recover managed dependencies embedded by Costura in SCFileUploader.exe."""
import zlib

from decompile_install import DEST, image_kind, process_nested


def main():
    project, = (DEST / "managed").glob("SCFileUploader.exe-*/project")
    files = DEST / "uploader-bundle/files"
    files.mkdir(parents=True, exist_ok=True)
    inputs = sorted(project.rglob("costura.*.compressed"))
    if not inputs:
        raise ValueError("Costura resources missing from the SCFileUploader project")
    for path in inputs:
        name = path.name.removeprefix("costura.").removesuffix(".compressed")
        data = zlib.decompress(path.read_bytes(), -15)
        if name.endswith(".dll") and image_kind(data) != "managed":
            raise ValueError(f"Unexpected payload in {path}")
        (files / name).write_bytes(data)
    process_nested("uploader-bundle")


if __name__ == "__main__":
    main()
