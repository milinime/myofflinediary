from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
MODULE_PATH = BASE_DIR / "download_natural_earth_geojson.py"
SOURCE_DIR = BASE_DIR / "geojson10m"


def load_module():
    spec = importlib.util.spec_from_file_location("download_natural_earth_geojson", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {MODULE_PATH}")

    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def move_remaining_sources() -> list[Path]:
    SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    moved = []
    for path in BASE_DIR.glob("ne_10m_*"):
        if path.is_dir():
            continue
        destination = SOURCE_DIR / path.name
        if destination.exists():
            path.unlink()
            continue
        shutil.move(str(path), str(destination))
        moved.append(destination)
    return moved


def main() -> int:
    module = load_module()
    moved = move_remaining_sources()
    generated = module.generate_simplified_roads()

    for path in moved:
        print(f"[moved] {path.name}")
    for path in generated:
        print(f"[generated] {path.name}")

    if not generated:
        print("No road files generated.")
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
