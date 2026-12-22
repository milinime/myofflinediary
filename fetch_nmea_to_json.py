#!/usr/bin/env python3
import argparse
import json
import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path
from datetime import datetime, timezone


def _nmea_coordinate(value, hemisphere, latitude):
    allowed_hemispheres = {"N", "S"} if latitude else {"E", "W"}
    if not value or hemisphere not in allowed_hemispheres:
        return None
    try:
        numeric = float(value)
        degrees = int(numeric // 100)
        minutes = numeric - degrees * 100
        limit = 90 if latitude else 180
        if not 0 <= minutes < 60 or degrees > limit or (degrees == limit and minutes != 0):
            return None
        coordinate = degrees + minutes / 60
        return -coordinate if hemisphere in {"S", "W"} else coordinate
    except (TypeError, ValueError):
        return None


def parse_nmea(lines):
    data = {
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
    
    snrs = []
    
    for line in lines:
        sentence_match = re.search(r"\$[^\r\n]*", line)
        if not sentence_match:
            continue

        parts = sentence_match.group(0).split('*', 1)[0].split(',')
        sentence_type = parts[0][-3:]
        
        if sentence_type == 'GGA':
            if len(parts) >= 10:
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
                
        elif sentence_type == 'GSA':
            if len(parts) >= 18:
                try:
                    data["pdop"] = float(parts[15]) if parts[15] else None
                    data["hdop"] = float(parts[16]) if parts[16] else None
                    data["vdop"] = float(parts[17]) if parts[17] else None
                except ValueError:
                    pass
                
        elif sentence_type in {'RMC', 'VTG'}:
            if sentence_type == 'RMC' and len(parts) >= 9:
                # GPRMC,Time,Stat,Lat,N/S,Lon,E/W,Speed,Dir
                if parts[2] == 'A':
                    data["latitude"] = _nmea_coordinate(parts[3], parts[4], True)
                    data["longitude"] = _nmea_coordinate(parts[5], parts[6], False)
                try:
                    if parts[7]: data["speed"] = float(parts[7]) * 1.852  # Knots to km/h
                    if parts[8]: data["dir"] = float(parts[8])
                except ValueError:
                    pass
            elif sentence_type == 'VTG' and len(parts) >= 9:
                # GPVTG,Dir,T,MagDir,M,SpeedKnots,N,SpeedKm,K
                try:
                    if parts[1]: data["dir"] = float(parts[1])
                    if parts[7]: data["speed"] = float(parts[7])
                except ValueError:
                    pass
                
        elif sentence_type == 'GSV':
            # GPGSV,TotalMsgs,MsgNum,TotalSats,SatID,Elev,Azim,SNR
            # Satellites start at index 4, every 4 fields
            for i in range(4, len(parts) - 3, 4):
                if parts[i+3]:
                    try:
                        snrs.append(float(parts[i+3]))
                    except ValueError:
                        pass
    
    if snrs:
        data["snr"] = round(sum(snrs) / len(snrs), 1)
        
    return data


def _parse_modem_coordinates(lines, gps_data):
    converted_fields = []
    for line in lines:
        match = re.search(r"\b(latitude|longitude|altitude)\s*:\s*([-+]?\d+(?:\.\d+)?)", line, re.IGNORECASE)
        if match:
            key = match.group(1).lower()
            converted_value = float(match.group(2))
            gps_data[key] = converted_value
            converted_fields.append({
                "field": key,
                "source_text": line.strip(),
                "conversion": "decimal numeric value parsed from ModemManager GPS output",
                "value": converted_value,
            })
    if gps_data["latitude"] is not None and gps_data["longitude"] is not None:
        gps_data["provider"] = "ModemManager"
        gps_data["source"] = "DW5811e GNSS"
        gps_data["timestamp"] = datetime.now(timezone.utc).isoformat()
    return converted_fields


def _coordinate_fix(lines):
    gps_data = parse_nmea(lines)
    _parse_modem_coordinates(lines, gps_data)
    latitude = gps_data.get("latitude")
    longitude = gps_data.get("longitude")
    if latitude is None or longitude is None:
        return None
    if abs(latitude) > 90 or abs(longitude) > 180:
        return None
    return gps_data


def _conversion_analysis(lines, gps_data, modem_fields=None):
    parsed_sentences = []
    nmea_sentences = []
    for line in lines:
        match = re.search(r"\$[^\r\n]*", line)
        if not match:
            continue
        sentence = match.group(0)
        sentence_fields = parse_nmea([sentence])
        nmea_sentences.append(sentence)
        parsed_sentences.append({
            "sentence_type": sentence.split(",", 1)[0][-3:],
            "raw": sentence,
            "converted": sentence_fields,
        })

    return nmea_sentences, {
        "coordinate_format": "NMEA degrees and decimal minutes converted to decimal degrees when raw sentences are present",
        "speed_conversion": "RMC knots converted to km/h; VTG km/h retained",
        "input_kind": "NMEA sentences and/or structured ModemManager fields",
        "raw_nmea_available": bool(nmea_sentences),
        "modemmanager_fields": modem_fields or [],
        "sentences": parsed_sentences,
        "final_fields": {
            key: gps_data.get(key)
            for key in (
                "latitude", "longitude", "altitude", "hdop", "vdop", "pdop",
                "fixQuality", "nsats", "speed", "dir", "snr",
            )
        },
    }


def enable_nmea_tracing():
    try:
        subprocess.run(["sudo", "mmcli", "-m", "any", "--location-enable-gps-nmea"], check=True, capture_output=True)
        print("NMEA tracing enabled successfully.")
    except Exception as e:
        print(f"Unable to activate nmea tracing: {e}. Falling back to default coordinates.")


def _run_modem_probe(modem_id, timeout_seconds):
    try:
        result = subprocess.run(
            ["mmcli", "-m", str(modem_id), "--location-get"],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
        lines = result.stdout.splitlines()
        gps_data = _coordinate_fix(lines) if result.returncode == 0 else None
        return gps_data, result.stdout, result.stderr.strip(), result.returncode
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or ""
        stderr = exc.stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", errors="replace")
        return None, stdout, stderr or "mmcli command timed out", None
    except FileNotFoundError:
        return None, "", "mmcli executable not found", None
    except Exception as exc:
        return None, "", str(exc), None


def probe_modem(timeout_seconds):
    """Probe for the modem and return its coordinates."""
    gps_data, raw_output, error, return_code = _run_modem_probe("any", timeout_seconds)
    if gps_data is not None:
        return "any", gps_data, raw_output, ""
    last_error = error if error else "No modem returned valid GNSS coordinates"
    if return_code == 0 and raw_output:
        last_error = f"Modem responded without a valid GNSS fix"
    return None, None, raw_output, last_error


def _empty_record(modem_id=None, raw_output="", error="No modem with a valid GNSS fix found"):
    timestamp = datetime.now(timezone.utc).isoformat()
    fields = {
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
        "provider": None,
        "source": None,
        "modem_id": modem_id,
        "location_status": "none",
        "timestamp": timestamp,
        "raw_mmcli_output": raw_output,
        "nmea_trace": [],
        "conversion_analysis": {
            "coordinate_format": "NMEA degrees and decimal minutes converted to decimal degrees when raw sentences are present",
            "input_kind": "No valid modem coordinates returned",
            "raw_nmea_available": False,
            "modemmanager_fields": [],
            "sentences": [],
            "final_fields": {},
        },
        "error": error,
    }
    fields["conversion_analysis"]["final_fields"] = {
        key: None for key in (
            "latitude", "longitude", "altitude", "hdop", "vdop", "pdop",
            "fixQuality", "nsats", "speed", "dir", "snr",
        )
    }
    return fields


def main():
    parser = argparse.ArgumentParser(description="Publish the latest ModemManager GNSS fix as JSON.")
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "journal-data" / "coords.json")
    parser.add_argument("--modem", default=os.environ.get("NMEA_MODEM", "auto"), help="Modem ID or 'auto'")
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--command-timeout", type=float, default=0.5)
    parser.add_argument("--fix-timeout", type=float, default=20.0)
    args = parser.parse_args()
    target_path = args.output.expanduser().resolve()
    command_timeout = max(0.1, args.command_timeout)
    stop_event = threading.Event()

    def request_stop(_sig, _frame):
        stop_event.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    enable_nmea_tracing()
    print(f"Location service started; output: {target_path}; modem: {args.modem}", flush=True)
    modem_id = None if args.modem.lower() == "auto" else int(args.modem)
    last_fix_at = time.monotonic()
    timeout_reported = False

    while not stop_event.is_set():
        if modem_id is None:
            found_id, gps_data, raw_output, error = probe_modem(command_timeout)
        else:
            gps_data, raw_output, error, _return_code = _run_modem_probe(modem_id, command_timeout)
            found_id = modem_id if gps_data is not None else None

        if gps_data is not None:
            modem_fields = _parse_modem_coordinates(raw_output.splitlines(), gps_data)
            nmea_trace, analysis = _conversion_analysis(raw_output.splitlines(), gps_data, modem_fields)
            gps_data.update({
                "modem_id": found_id,
                "location_status": "available",
                "raw_mmcli_output": raw_output,
                "nmea_trace": nmea_trace,
                "conversion_analysis": analysis,
                "error": None,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            })
            record = gps_data
            modem_id = found_id
            print(f"Location fix received from modem {found_id}; trace captured", flush=True)
            last_fix_at = time.monotonic()
            timeout_reported = False
        else:
            modem_id = None if args.modem.lower() == "auto" else int(args.modem)
            record = _empty_record(found_id, raw_output, error)
            if time.monotonic() - last_fix_at >= max(0.1, args.fix_timeout) and not timeout_reported:
                record["error"] = f"TIMEOUT: no valid GNSS fix for {args.fix_timeout:g} seconds. {error}"
                print(record["error"], flush=True)
                timeout_reported = True

        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            temp_path = target_path.with_name(target_path.name + ".tmp")
            temp_path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
            temp_path.replace(target_path)
        except Exception as exc:
            print(f"Unable to write location JSON: {exc}", flush=True)
        stop_event.wait(max(0.1, args.interval))

if __name__ == "__main__":
    main()
