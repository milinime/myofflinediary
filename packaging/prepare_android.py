#!/usr/bin/env python3
"""Prepare a per-scale Buildozer (python-for-android webview) project."""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BUILDOZER_SPEC = """[app]
title = Offline Map {scale}
package.name = offlinemap{scale}
package.domain = org.myofflinediary
source.dir = .
source.include_exts = py,html,js,css,json,geojson,txt
version = 1.0.0
requirements = python3
orientation = landscape
fullscreen = 0
android.permissions = INTERNET,ACCESS_FINE_LOCATION,ACCESS_COARSE_LOCATION
android.api = 34
android.minapi = 24
android.ndk = 25b
android.archs = arm64-v8a
p4a.bootstrap = webview
android.allow_backup = True
android.accept_sdk_license = True
{sdk_lines}
[buildozer]
log_level = 2
warn_on_root = 0
"""

MAIN_PY = """import os
os.environ.setdefault("MAP_SCALE", "{scale}")
os.environ.setdefault("MAP_PORT", "5000")

from map_app import main

if __name__ == "__main__":
    main()
"""


def prepare(scale: str, out_dir: Path) -> None:
    src_geo = ROOT / f"geojson{scale}"
    if not (src_geo / "map.html").exists():
        raise FileNotFoundError(f"Missing {src_geo / 'map.html'}")

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(ROOT / "app" / "map_app.py", out_dir / "map_app.py")
    (out_dir / "scale.txt").write_text(scale, encoding="utf-8")
    (out_dir / "main.py").write_text(MAIN_PY.format(scale=scale), encoding="utf-8")
    sdk_lines = []
    android_home = os.environ.get("ANDROID_HOME", "")
    if android_home and Path(android_home).exists():
        sdk_lines.append(f"android.sdk_path = {android_home}")
        sdk_lines.append("android.skip_update = True")
    ndk_home = os.environ.get("ANDROID_NDK_HOME", "")
    if ndk_home and Path(ndk_home).exists():
        sdk_lines.append(f"android.ndk_path = {ndk_home}")

    (out_dir / "buildozer.spec").write_text(
        BUILDOZER_SPEC.format(scale=scale, sdk_lines="\n".join(sdk_lines)),
        encoding="utf-8",
    )

    web_dir = out_dir / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    for item in src_geo.iterdir():
        if item.name in {"journal-data", "serve_map.py"}:
            continue
        if item.is_file():
            shutil.copy2(item, web_dir / item.name)

    print(f"Prepared Android project for {scale} in {out_dir}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", required=True, choices=["10m", "50m", "110m"])
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.scale, args.out)


if __name__ == "__main__":
    main()
