"""Kommandozeilen-Werkzeug fuer die Smart Friends Box.

  python sf.py setup [host]        Zugangsdaten abfragen und pruefen (Passwort wird nicht gespeichert, nur ein Hash)
  python sf.py dump                komplette Konfiguration der Box nach dump.json schreiben
  python sf.py list [filter]       Geraete auflisten
  python sf.py set <deviceID> <wert>
  python sf.py raw '<json>' [sek]  beliebiges Kommando senden, Antworten <sek> Sekunden lang anzeigen
  python sf.py watch [sek]         Push-Meldungen der Box mitlesen
"""
from __future__ import annotations

import getpass
import json
import sys
import time
from pathlib import Path

import smartfriends as sf

HERE = Path(__file__).parent
DUMP_PATH = HERE / "dump.json"


def pathlib_name(e: FileNotFoundError) -> str:
    return Path(e.filename).name if e.filename else "Datei"


def out(obj) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def cmd_setup(args: list[str]) -> int:
    host = args[0] if args else input("IP-Adresse der Box: ").strip()
    username = input("Benutzername (Gross-/Kleinschreibung beachten): ").strip()
    password = getpass.getpass("Passwort (Eingabe bleibt unsichtbar): ")
    box = sf.Box(host)
    fp = box.connect()
    try:
        salts = box.helo(username)
        pw_hash = sf.password_hash(password, salts["salt"])
        info = box.login(username, pw_hash, salts["sessionSalt"])
    finally:
        box.__exit__(None, None, None)
    cfg = {"host": host, "port": sf.DEFAULT_PORT, "username": username, "pw_hash": pw_hash, "cert_sha256": fp}
    sf.save_config(cfg)
    api = detect_api_version(cfg, box.major_api)
    cfg["sh_api_version"] = api
    sf.save_config(cfg)
    print("API-Version der Box:", api)
    shown = {k: v for k, v in info.items() if k != "sessionID"}
    print("Anmeldung OK. Box meldet:", json.dumps(shown, ensure_ascii=False))
    print(f"Gespeichert in {sf.CONFIG_PATH.name} (nur Hash, kein Klartext-Passwort).")
    return 0


def detect_api_version(cfg: dict, major: str) -> str:
    """Find the shApiVersion the box is happy with.

    Too low: the box sends an "update your app" dialog (responseCode 5) after getAllNewInfos.
    Too high: it offers a firmware update instead (programmingProcess with context "system-update").
    """
    start = sf.API_VERSION_BY_MAJOR.get(major, "3.3")
    head, minor = start.split(".")
    best = start
    for step in range(0, 6):
        candidate = f"{head}.{int(minor) + step}"
        box = sf.Box(cfg["host"], cfg.get("port", sf.DEFAULT_PORT), cfg.get("cert_sha256"))
        box.connect()
        try:
            salts = box.helo(cfg["username"])
            box.login(cfg["username"], cfg["pw_hash"], salts["sessionSalt"], candidate)
            box.get_all_new_infos(int(time.strftime("%Y%m%d%H%M%S")))
            msgs = list(box.backlog)
            end = time.monotonic() + 3
            while time.monotonic() < end:
                m = box.read(0.4)
                if m:
                    msgs.append(m)
        finally:
            box.__exit__(None, None, None)
        too_high = any((m.get("programmingProcess") or {}).get("context") == "system-update" for m in msgs)
        too_low = any(m.get("responseCode") == 5 for m in msgs)
        if too_high:
            break
        best = candidate
        if not too_low:
            break
    return best


def cmd_dump(args: list[str]) -> int:
    with sf.open_session() as box:
        msg = box.get_all_new_infos(0)
        DUMP_PATH.write_text(json.dumps(msg, ensure_ascii=False, indent=1), encoding="utf-8")
        resp = msg.get("response", {})
        print("Login-Info:", json.dumps({k: v for k, v in box.login_info.items() if k != "sessionID"}, ensure_ascii=False))
        print(f"{DUMP_PATH.name} geschrieben, {DUMP_PATH.stat().st_size} Bytes")
        for k, v in resp.items():
            print(f"  {k}: {len(v) if isinstance(v, (list, dict)) else v}")
    return 0


def cmd_list(args: list[str]) -> int:
    needle = " ".join(args).lower()
    resp = json.loads(DUMP_PATH.read_text(encoding="utf-8"))["response"]
    rooms = {r.get("roomID"): r.get("roomName") for r in resp.get("newRoomInfos", [])}
    values = {v.get("deviceID"): v.get("value") for v in resp.get("newDeviceValues", [])}
    for d in sorted(resp.get("newDeviceInfos", []), key=lambda d: (d.get("masterDeviceID") or d.get("deviceID"), d.get("deviceID"))):
        line = (f"{d.get('deviceID'):>6} master={d.get('masterDeviceID'):>6} "
                f"{str(rooms.get(d.get('roomID'))):<18} {str(d.get('masterDeviceName') or d.get('deviceName')):<40} "
                f"{str(d.get('deviceDesignation')):<34} val={values.get(d.get('deviceID'))}")
        if needle in line.lower():
            print(line)
    return 0


def cmd_set(args: list[str]) -> int:
    device_id = int(args[0])
    try:
        value = json.loads(args[1])
    except json.JSONDecodeError:
        value = args[1]
    with sf.open_session() as box:
        box.trace = lambda d, o: out({d: o})
        box.set_device_value(device_id, value)
        end = time.monotonic() + 4
        while time.monotonic() < end:
            box.read(0.5)
    return 0


def cmd_raw(args: list[str]) -> int:
    obj = json.loads(args[0])
    secs = float(args[1]) if len(args) > 1 else 4.0
    with sf.open_session() as box:
        box.trace = lambda d, o: out({d: o})
        box.send(obj)
        end = time.monotonic() + secs
        while time.monotonic() < end:
            box.read(0.5)
    return 0


def cmd_watch(args: list[str]) -> int:
    secs = float(args[0]) if args else 60.0
    with sf.open_session() as box:
        box.trace = lambda d, o: out({d: o})
        end = time.monotonic() + secs
        last_keepalive = time.monotonic()
        while time.monotonic() < end:
            box.read(1.0)
            if time.monotonic() - last_keepalive > 20:
                box.send({"command": "keepalive"})
                last_keepalive = time.monotonic()
    return 0


COMMANDS = {"setup": cmd_setup, "dump": cmd_dump, "list": cmd_list, "set": cmd_set, "raw": cmd_raw, "watch": cmd_watch}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(__doc__)
        return 2
    try:
        return COMMANDS[sys.argv[1]](sys.argv[2:])
    except sf.SmartFriendsError as e:
        print("FEHLER:", e)
        return 1
    except FileNotFoundError as e:
        print(f"FEHLER: {pathlib_name(e)} fehlt - zuerst 'python sf.py dump' ausfuehren.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
