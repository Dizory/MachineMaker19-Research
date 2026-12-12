"""Index serialized Unity objects and recover embedded text and managed class names."""
import csv
import gc
import sys

from decompile_install import CACHE, DEST, ROOT

sys.path.insert(0, str(CACHE / "tools/unity-python"))
import UnityPy


def main():
    base = ROOT / "MachineMaker_Data"
    files = sorted({base / "globalgamemanagers", base / "level0",
                    *base.glob("*.assets"), *base.rglob("*.bundle"),
                    *[p for p in (base / "Resources").iterdir() if p.is_file()]})
    folder = DEST / "unity"
    folder.mkdir(exist_ok=True)
    with (folder / "objects.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        index = csv.writer(stream)
        index.writerow(["file", "serialized_file", "unity", "path_id", "class", "bytes",
                        "name", "assembly", "namespace", "managed_class", "text_file"])
        for path in files:
            relative = path.relative_to(ROOT).as_posix()
            env = UnityPy.load(str(path))
            if not env.assets:
                raise ValueError(f"No serialized assets in {relative}")
            for number, asset in enumerate(env.assets):
                for obj in asset.objects.values():
                    cls = obj.type.name
                    name = assembly = namespace = managed_class = text_file = ""
                    if cls == "MonoScript":
                        script = obj.read()
                        name, assembly = script.m_Name, script.m_AssemblyName
                        namespace, managed_class = script.m_Namespace, script.m_ClassName
                    elif cls == "TextAsset":
                        data = obj.read()
                        name = data.m_Name
                        target = folder / "text" / relative / str(number) / str(obj.path_id)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(data.m_Script.encode("utf-8", "surrogateescape"))
                        text_file = target.relative_to(folder).as_posix()
                    index.writerow([relative, asset.name, asset.unity_version, obj.path_id, cls,
                                    obj.byte_size, name, assembly, namespace, managed_class, text_file])
            del env
            gc.collect()


if __name__ == "__main__":
    main()
