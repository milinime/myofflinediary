# AGENTS.md

## Project Map
- Main desktop app: [JournalGUI.py](JournalGUI.py)
- Console journal: [Journal.py](Journal.py)
- GeoJSON downloader and validator: [download_natural_earth_geojson.py](download_natural_earth_geojson.py)
- Road generation from Natural Earth 10m data: [generate_roads_from_10m.py](generate_roads_from_10m.py)
- Local diagnostics: [diagnostic.py](diagnostic.py)

## Working Rules
- Prefer small, local edits in the owning script instead of broad refactors.
- Verify path assumptions against the actual workspace tree before changing code or docs.
- Treat the Natural Earth data layout as a real dependency; `geojson10m/` is the primary source folder, but some scripts still reference root-level `ne_10m_*` files.
- Keep changes Windows-friendly; this repo is used on Windows and several scripts depend on optional GUI or system packages.
- Do not duplicate existing documentation when a file can be linked instead.

## Validation
- Use the repo task [validate-road-simplification](.vscode/tasks.json) for the focused geometry check in `download_natural_earth_geojson.py`.
- Use [py-compile-final](.vscode/tasks.json) for a quick syntax check on the road/GeoJSON scripts.
- Use [generate-roads-from-10m](.vscode/tasks.json) when validating the road-generation workflow end to end.

## Dependencies and Pitfalls
- GUI and chat paths depend on PySide6, PySide6-QtWebEngine, and sometimes PySide6 multimedia modules.
- AI/chat features may require `llama-cpp-python` and `zeroconf`.
- The downloader can hit the network and writes files, so it should only be run when that side effect is intended.

## Good Starting Points
- If the change touches map or data loading, inspect [map.html](map.html) and the Natural Earth scripts together.
- If the change touches the desktop UI, start from [JournalGUI.py](JournalGUI.py) and follow the task list in [.vscode/tasks.json](.vscode/tasks.json).