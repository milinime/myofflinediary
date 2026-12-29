#!/usr/bin/env python3
"""Standalone map server + GNSS/NMEA worker + dedicated points storage.

Used as the entry point for both Linux AppImage bundles and Android
python-for-android (webview bootstrap) APKs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def _is_android() -> bool:
    return bool(
        os.environ.get("ANDROID_ARGUMENT")
        or os.environ.get("ANDROID_PRIVATE")
        or os.environ.get("P4A_BOOTSTRAP")
    )


def _nmea_coordinate(value: str, hemisphere: str, latitude: bool) -> float | None:
    allowed = {"N", "S"} if latitude else {"E", "W"}
    if not value or hemisphere not in allowed:
        return None
    try:
        numeric = float(value)
        degrees = int(numeric // 100)
        minutes = numeric - degrees * 100
        limit = 90 if latitude else 180
        if not 0 <= minutes < 60 or degrees > limit or (degrees == limit and minutes != 0):
            return None
        coord = degrees + minutes / 60.0
        return -coord if hemisphere in {"S", "W"} else coord
    except (TypeError, ValueError):
        return None


def parse_nmea(lines: list[str]) -> dict:
    data: dict = {
        "latitude": None,
        "longitude": None,
        "altitude": None,
        "hdop": None,
        "vdop": None,
        "pdop": None,
        "fixQuality": None,
        "nsats": None,
        "speed": None,
        "dir": None,
        "snr": None,
        "provider": "ModemManager",
        "source": "NMEA GNSS",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    snrs: list[float] = []

    for line in lines:
        match = re.search(r"\$[^\r\n]*", line)
        if not match:
            continue
        parts = match.group(0).split("*", 1)[0].split(",")
        sentence_type = parts[0][-3:]

        if sentence_type == "GGA" and len(parts) >= 10:
            try:
                data["fixQuality"] = int(parts[6]) if parts[6] else None
                data["nsats"] = int(parts[7]) if parts[7] else None
                data["hdop"] = float(parts[8]) if parts[8] else None
                data["altitude"] = float(parts[9]) if parts[9] else None
            except ValueError:
                pass
            if data["fixQuality"]:
                data["latitude"] = _nmea_coordinate(parts[2], parts[3], True)
                data["longitude"] = _nmea_coordinate(parts[4], parts[5], False)
        elif sentence_type == "GSA" and len(parts) >= 18:
            try:
                data["pdop"] = float(parts[15]) if parts[15] else None
                data["hdop"] = float(parts[16]) if parts[16] else None
                data["vdop"] = float(parts[17]) if parts[17] else None
            except ValueError:
                pass
        elif sentence_type == "RMC" and len(parts) >= 9:
            if parts[2] == "A":
                data["latitude"] = _nmea_coordinate(parts[3], parts[4], True)
                data["longitude"] = _nmea_coordinate(parts[5], parts[6], False)
            try:
                if parts[7]:
                    data["speed"] = float(parts[7]) * 1.852
                if parts[8]:
                    data["dir"] = float(parts[8])
            except ValueError:
                pass
        elif sentence_type == "VTG" and len(parts) >= 9:
            try:
                if parts[1]:
                    data["dir"] = float(parts[1])
                if parts[7]:
                    data["speed"] = float(parts[7])
            except ValueError:
                pass
        elif sentence_type == "GSV":
            for i in range(4, len(parts) - 3, 4):
                if parts[i + 3]:
                    try:
                        snrs.append(float(parts[i + 3]))
                    except ValueError:
                        pass

    if snrs:
        data["snr"] = round(sum(snrs) / len(snrs), 1)
    return data


def _parse_modem_coordinates(lines: list[str], gps_data: dict) -> None:
    for line in lines:
        match = re.search(
            r"\b(latitude|longitude|altitude)\s*:\s*([-+]?\d+(?:\.\d+)?)",
            line,
            re.IGNORECASE,
        )
        if match:
            gps_data[match.group(1).lower()] = float(match.group(2))
    if gps_data.get("latitude") is not None and gps_data.get("longitude") is not None:
        gps_data["provider"] = "ModemManager"
        gps_data["source"] = "DW5811e GNSS"
        gps_data["timestamp"] = datetime.now(timezone.utc).isoformat()


def _probe_mmcli(timeout_seconds: float = 0.8) -> dict | None:
    try:
        res = subprocess.run(
            ["mmcli", "-m", "any", "--location-get"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
        if res.returncode != 0:
            return None
        lines = res.stdout.splitlines()
        gps_data = parse_nmea(lines)
        _parse_modem_coordinates(lines, gps_data)
        if gps_data.get("latitude") is None or gps_data.get("longitude") is None:
            return None
        gps_data["location_status"] = "available"
        return gps_data
    except Exception:
        return None


def _atomic_write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _gnss_worker(coords_path: Path, stop_event: threading.Event, interval: float = 2.0) -> None:
    if not _is_android():
        try:
            subprocess.run(
                ["mmcli", "-m", "any", "--location-enable-gps-nmea"],
                capture_output=True,
                check=False,
                timeout=2.0,
            )
        except Exception:
            pass

    while not stop_event.is_set():
        record = None if _is_android() else _probe_mmcli()
        if record is not None:
            try:
                _atomic_write_json(coords_path, record)
            except Exception:
                pass
        elif not coords_path.exists():
            try:
                _atomic_write_json(
                    coords_path,
                    {
                        "latitude": None,
                        "longitude": None,
                        "altitude": None,
                        "dir": None,
                        "speed": None,
                        "source": "ANDROID_GNSS" if _is_android() else "NO_FIX",
                        "location_status": "none",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    },
                )
            except Exception:
                pass
        stop_event.wait(max(0.5, interval))


def resolve_paths(scale: str | None = None) -> tuple[str, Path, Path]:
    here = Path(__file__).resolve().parent
    bundle_root = Path(getattr(sys, "_MEIPASS", here))

    if not scale:
        scale_file = bundle_root / "scale.txt"
        if scale_file.exists():
            scale = scale_file.read_text(encoding="utf-8").strip()
        else:
            scale = os.environ.get("MAP_SCALE", "10m").strip()

    # Locate web assets directory
    candidates = [
        bundle_root / "web",
        bundle_root / f"geojson{scale}",
        here / "web",
        here.parent / f"geojson{scale}",
    ]
    web_dir = next((p for p in candidates if (p / "map.html").exists()), candidates[-1])

    # Dedicated writable folder for coords.json and saved points
    env_data = os.environ.get("MAP_DATA_DIR")
    if env_data:
        data_dir = Path(env_data).expanduser().resolve()
    elif _is_android():
        base = Path(os.environ.get("ANDROID_PRIVATE", str(here)))
        data_dir = base / f"map-{scale}-data"
    else:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
        data_dir = xdg_data / f"myofflinediary-map-{scale}"

    (data_dir / "journal-data").mkdir(parents=True, exist_ok=True)
    (data_dir / "points").mkdir(parents=True, exist_ok=True)
    return scale, web_dir, data_dir


def make_handler(web_dir: Path, data_dir: Path):
    coords_path = data_dir / "journal-data" / "coords.json"
    points_path = data_dir / "points" / "savedlocations.json"

    class MapHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(web_dir), **kwargs)

        def log_message(self, format: str, *args) -> None:  # noqa: A002
            pass

        def _send_json(self, status: int, payload: object) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            clean_path = self.path.split("?", 1)[0]
            if clean_path == "/journal-data/coords.json":
                if coords_path.exists():
                    try:
                        data = json.loads(coords_path.read_text(encoding="utf-8"))
                    except Exception:
                        data = {}
                else:
                    data = {}
                self._send_json(HTTPStatus.OK, data)
                return

            if clean_path == "/journal-data/savedlocations.json":
                if points_path.exists():
                    try:
                        data = json.loads(points_path.read_text(encoding="utf-8"))
                    except Exception:
                        data = []
                else:
                    data = []
                self._send_json(HTTPStatus.OK, data)
                return

            if clean_path == "/":
                self.path = "/map.html"
            super().do_GET()

        def do_POST(self) -> None:  # noqa: N802
            clean_path = self.path.split("?", 1)[0]
            if clean_path == "/api/savedlocations":
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    _atomic_write_json(points_path, data)
                    self._send_json(HTTPStatus.OK, {"ok": True, "path": str(points_path)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            if clean_path == "/api/coords":
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length)
                try:
                    data = json.loads(raw.decode("utf-8"))
                    _atomic_write_json(coords_path, data)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": str(exc)})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return MapHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve offline map with GNSS worker & points storage.")
    parser.add_argument("--scale", default=None, help="Map scale: 10m, 50m, or 110m")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("MAP_PORT", "5000" if _is_android() else "0")))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    scale, web_dir, data_dir = resolve_paths(args.scale)
    coords_path = data_dir / "journal-data" / "coords.json"

    stop_event = threading.Event()
    worker = threading.Thread(target=_gnss_worker, args=(coords_path, stop_event), daemon=True)
    worker.start()

    handler = make_handler(web_dir, data_dir)
    server = ThreadingHTTPServer((args.host, args.port), handler)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}/map.html"

    print(f"[map-{scale}] Serving {web_dir} at {url}", flush=True)
    print(f"[map-{scale}] Points & coords folder: {data_dir}", flush=True)

    def _shutdown(_sig, _frame):
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    if not _is_android() and not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
