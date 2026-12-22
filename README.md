# Carnet de voyage

A Python travel journal with desktop and console interfaces, a local interactive map, location-aware entries, multimedia storage, and optional local AI and peer-to-peer features.

## Project Contents

| Path | Purpose |
| --- | --- |
| `JournalGUIlinux.py` | Linux desktop application. Uses PySide6, a local WebEngine map, and the ModemManager-backed location service. |
| `JournalGUI.py` | Windows-oriented desktop application with Windows Runtime integrations. |
| `Journal.py` | Console journal for creating, searching, and exporting entries. |
| `fetch_nmea_to_json.py` | Linux location producer. Polls ModemManager and writes the latest fix and diagnostic details as JSON. |
| `ia_worker.py` | Child process used by the desktop GUI for local GGUF model operations. |
| `map.html` | Main interactive map used by the desktop application. |
| `geojson10m/`, `geojson50m/`, `geojson110m/` | Map pages and Natural Earth datasets at different resolutions. |
| `download_natural_earth_geojson.py` | Downloads missing map layers and generates simplified roads. Uses the network and writes files. |
| `generate_roads_from_10m.py` | Generates lower-resolution road layers from 10m source data. |
| `diagnostic.py` | Local Qt multimedia and Windows geolocation diagnostic script. |
| `leaflet.js`, `leaflet.css`, `suncalc.js`, `astronomy.browser.js` | Local map and astronomy assets. |

## Requirements

The project does not currently include a `requirements.txt` or `pyproject.toml`; dependencies are optional or platform-specific.

- Python 3 and the standard library are enough for the console journal's basic functionality and the map server.
- The desktop GUI requires PySide6, including Qt WebEngine and multimedia support. The source suggests installing `PySide6` and `PySide6-QtWebEngine` with pip.
- Optional integrations may use `cryptography`, `suncalc`, and `zeroconf`.
- Local AI requires `llama-cpp-python` and a compatible GGUF model file. Model installation and acceleration support depend on the machine.
- The Linux location service requires the `mmcli` command, a running ModemManager service, and a modem that exposes a GNSS fix. ModemManager is an operating-system service and may need to be installed and enabled separately.
- Windows-only location, Bluetooth, Wi-Fi Direct, and media APIs are not available in the Linux application. Optional platform packages do not make those Windows Runtime APIs available on Linux.

The workspace is configured to use Linux's default `/usr/bin/python3` interpreter. From the project root, check it with:

```sh
python3 --version
```

Install only the optional dependencies for the features you intend to use. There is no project dependency lock file, so package versions are not pinned here.

## Launching the Applications

Run commands from the project root so relative resources and local data resolve as expected.

### Linux desktop GUI

```sh
python3 JournalGUIlinux.py
```

The Linux GUI starts the location producer as a child process and reads the JSON fix for its location display, map, and journal workflow. Do not start a second producer targeting the same `journal-data/coords.json` while the GUI is running.

### Windows desktop GUI

```powershell
py JournalGUI.py
```

This is the Windows-oriented application. Some features rely on Windows Runtime APIs and Windows device capabilities.

### Console journal

```sh
python3 Journal.py
```

The console application can be used without opening the desktop GUI. Its optional interactive prompt uses `prompt_toolkit`; location access through WinRT is Windows-specific.

## Linux Location Service

The Linux GUI supervises `fetch_nmea_to_json.py`: it starts the service, reads its JSON output, monitors process exit, and records service lifecycle events in `journal-data/service_lifecycle.log`. The Settings tab has a control to restart the location reader/service and the active AI worker. An active AI model is reloaded when possible; a restart is refused while generation or model loading is underway.

The producer can also be run manually, for example:

```sh
python3 fetch_nmea_to_json.py --output /tmp/coords-test.json
```

Useful options:

| Option | Default | Description |
| --- | --- | --- |
| `--output PATH` | `journal-data/coords.json` beside the script | JSON output path. |
| `--modem auto` | `auto` (or `NMEA_MODEM`) | Probe modem IDs for a working GNSS fix. A numeric ID selects only that modem. |
| `--scan-start N` | `1` | First modem ID to probe in automatic mode. |
| `--scan-end N` | `1000` | Last modem ID to probe in automatic mode. |
| `--interval SECONDS` | `2` | Delay between polls. |
| `--command-timeout SECONDS` | `0.5` | Maximum time allowed for an individual `mmcli` request. |
| `--fix-timeout SECONDS` | `20` | Time without a valid fix before a timeout is reported. |

Automatic detection probes `mmcli -m N --location-get` in order and selects the first modem returning valid coordinates. A full unsuccessful scan can take time because each candidate may consume up to the per-command timeout. If the modem ID is known, `--modem N` avoids scanning.

The JSON record includes latitude, longitude, altitude and other available fix fields, the modem ID and fix status, the raw ModemManager response, any raw NMEA sentences returned, and conversion analysis. When no valid fix is available, location/provider fields are `null` and the record includes an error. Some modems return structured GPS fields rather than raw NMEA sentences; in that case, the JSON records the structured input and indicates that raw NMEA was unavailable.

**Location data is sensitive.** The JSON contains precise coordinates. The raw ModemManager response and conversion analysis can also contain coordinates. The producer writes this information in plaintext, so protect `journal-data/coords.json`, service logs, backups, and any manually selected output path accordingly.

Stop a manually started service with `Ctrl+C`. The service also handles `SIGTERM`, which is used by the GUI during shutdown and restart.

## Maps and Geographic Data

The top-level `map.html` is the desktop application's main map. The resolution-specific folders contain their own `map.html`, local Leaflet files, Natural Earth GeoJSON layers, and map-serving scripts. The available resolutions are 10m, 50m, and 110m; lower-resolution datasets are smaller and less detailed.

To serve a map folder locally:

```sh
python3 geojson10m/serve_map.py 8000
```

Then open `http://127.0.0.1:8000/map.html`. For the other resolutions, run the matching `serve_map.py` under `geojson50m/` or `geojson110m/`. The server binds to `0.0.0.0`, making it reachable from other devices on the network; use it only on a trusted network and stop it with `Ctrl+C`.

The Linux GUI's Python reverse-geocoding paths point to the 10m country and province layers under `geojson10m/`. The Windows GUI and console application still define root-level paths for those layers, while this workspace stores the files under `geojson10m/`; their Python place-name lookup may therefore be unavailable unless those paths are corrected or the expected data is placed at the root.

### Downloading or regenerating map data

```sh
python3 download_natural_earth_geojson.py
```

This script contacts GitHub, generates simplified road layers, downloads missing 50m/110m layers, and retries until its expected outputs validate. It can run for an extended time if remote files remain unavailable. Run it only when you intend to update map data and have a network connection.

```sh
python3 generate_roads_from_10m.py
```

This script generates simplified road files and may move root-level `ne_10m_*` files into `geojson10m/`. If a destination with the same name already exists, the script deletes the root-level duplicate. Review the data tree before running it if you have local source files at the project root.

## Application Data and Privacy

The desktop applications store user data under the root `journal-data/` directory, including the SQLite journal database, configuration, coordinate JSON, service logs, saved locations and itineraries, encryption material, and multimedia folders:

```text
journal-data/
  journal.db
  config.json
  coords.json
  service_lifecycle.log
  multimedia/
    photos/
    audios/
    videos/
```

The exact files are created as needed. Back up this directory before upgrades or data cleanup. Do not publish it: it can contain journal text, location history, media, keys, and precise coordinates. The resolution-specific map directories may also contain their own `journal-data/` folders for map-serving workflows; they are separate from the desktop application's root data directory.

The GUI includes security and cleanup controls, but not every runtime file is necessarily encrypted. In particular, the NMEA service's JSON output and service diagnostic log are plain text.

## Diagnostics and Validation

Compile project Python files without writing bytecode into the workspace:

```sh
PYTHONPYCACHEPREFIX=/tmp/carnet-pycache python3 -m compileall -q .
```

Check the location service syntax:

```sh
PYTHONPYCACHEPREFIX=/tmp/carnet-pycache python3 -m py_compile fetch_nmea_to_json.py
```

There is currently no checked-in automated unit-test suite. The VS Code task file contains road-generation tasks and duplicate road-simplification validation tasks; the simplification task commands include Windows-specific absolute paths and should not be expected to work unchanged on Linux.

`diagnostic.py` exercises Qt multimedia and Windows Runtime geolocation. It is not a general Linux health check and may fail if optional modules or Windows APIs are unavailable.

## Known Limitations

- Linux and Windows GUIs are separate implementations and do not have feature parity.
- Linux location depends on ModemManager, modem GNSS support, permissions/service state, and an available fix. A modem may return structured coordinates without raw NMEA sentences.
- The automatic modem scan checks IDs sequentially from 1 through 1000 by default; a large unsuccessful scan can be slow.
- Reverse geocoding in the Windows GUI and console diary currently expects some Natural Earth files at the project root, unlike the actual `geojson10m/` data layout.
- Standalone map servers listen on all network interfaces by default.
- The repository does not currently define pinned Python dependencies or automated tests.
