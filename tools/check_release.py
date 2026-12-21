"""Check that a locally built wheel matches this checkout, without installing it."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = set("as bn brx doi en gu hi kn kok ks mai ml mni mr ne or pa sa sat sd ta te ur".split())


def verify(wheel: Path):
    source = ROOT / "src"
    required = {p.relative_to(source).as_posix(): p for p in (source / "flitli").rglob("*")
                if p.is_file() and p.suffix in (".py", ".json", ".png")}
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        if len(names) != len(archive.namelist()) or archive.testzip():
            raise ValueError("Duplicate or corrupt wheel entries")
        missing = set(required) - names
        if missing:
            raise ValueError(f"Missing package files {sorted(missing)}")
        for name in names:
            path = Path(name)
            if (".." in path.parts or path.is_absolute() or "\\" in name or
                    any(part.startswith(".env") or part.startswith("NoteGPT") for part in path.parts)):
                raise ValueError(f"Unexpected file {name}")
            if name not in required:
                if not name.split("/")[0].endswith(".dist-info"):
                    raise ValueError(f"Unexpected file {name}")
                continue
            data = archive.read(name)
            if data != required[name].read_bytes():
                raise ValueError(f"Stale package file {name}")
            if name.endswith(".py"):
                compile(data, name, "exec")
        prefix = "flitli/screen/reflex_phrases/"
        packs = {name for name in names if name.startswith(prefix) and name.endswith(".json")}
        if packs != {prefix + iso + ".json" for iso in LANGUAGES}:
            raise ValueError("Expected 22 scheduled languages plus English")
        for name in packs:
            pack = json.loads(archive.read(name))
            if pack["language"] != Path(name).stem or not pack["actions"]:
                raise ValueError(f"Invalid shortcut pack {name}")
        print(f"Verified {len(required)} source and data files, including {len(packs)} shortcut packs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    verify(parser.parse_args().wheel)
