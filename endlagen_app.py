"""Kleine Bedien-App fuer die Assistenten der Smart Friends Box (z. B. "Drehrichtung und Endlagen justieren").

  python endlagen_app.py            nur auf diesem PC erreichbar (http://127.0.0.1:8765/...)
  python endlagen_app.py --lan      auch vom Handy im Heimnetz erreichbar

Die App haelt eine Sitzung zur Box offen, zeigt deren Dialoge im Browser an und schickt den
gedrueckten Knopf zurueck. Zugangsdaten kommen aus config.json (python sf.py setup).
"""
from __future__ import annotations

import json
import queue
import re
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import smartfriends as sf

PORT = 8765
MOTOR_TYPES = {"${SchellenbergRadioMotor_V2}"}
# Aktionen, die die App anbietet. "FactoryResetDeviceSchellenberg" (Zuruecksetzen und Loeschen) bleibt bewusst aussen vor.
OFFERED_ACTIONS = ("ConfigureRotationAndPositioningDeviceSchellenberg", "AddRemoteControlDeviceSchellenberg")
# Dialog-Elemente, deren Inhalt die Original-App immer mit zurueckschickt
INPUT_ITEMS = ("imageMultiButton", "textField", "securityKeyPad", "qrCode", "listBox", "multiSelect", "location")
# Abbruch-Knoepfe, bei denen die Original-App nichts an die Box sendet
SILENT_REQUESTS = (-2, -4, -6)
# Abbruch-Knoepfe, bei denen die Original-App ohne "target" antwortet
NO_TARGET_REQUESTS = (-1, -3)


def item_request_id(item: dict):
    for v in item.values():
        if isinstance(v, dict) and "requestID" in v:
            return v["requestID"]
    return None


def build_reply(pp: dict, request_id: int, values: dict | None = None) -> dict | None:
    """Antwort auf einen Dialog, so wie die Original-App sie baut. None = nichts senden."""
    if pp.get("nextCommand") == "success" or request_id in SILENT_REQUESTS:
        return None
    values = values or {}
    items = []
    for idx, item in enumerate(pp.get("items", [])):
        item = json.loads(json.dumps(item))
        if str(idx) in values:
            apply_value(item, values[str(idx)])
        if any(t in item for t in INPUT_ITEMS) or item_request_id(item) == request_id:
            items.append(item)
    msg = {pp["nextCommand"]: {"items": items}}
    if pp.get("target") and request_id not in NO_TARGET_REQUESTS:
        msg["target"] = pp["target"]
    return msg


def apply_value(item: dict, value) -> None:
    if "textField" in item:
        val = item["textField"].setdefault("value", {})
        kind = "integerValue" if "integerValue" in val else "doubleValue" if "doubleValue" in val else "stringValue"
        val.setdefault(kind, {})["content"] = value
    elif "listBox" in item:
        item["listBox"]["value"] = value
    elif "multiSelect" in item:
        item["multiSelect"]["values"] = value
    elif "imageMultiButton" in item:
        item["imageMultiButton"]["value"] = value


class Controller(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.outbox: queue.Queue = queue.Queue()
        self.connected = False
        self.error = None
        self.translations: dict = {}
        self.devices: dict = {}      # master id -> info
        self.sub_to_master: dict = {}
        self.dialog = None           # current programmingProcess
        self.dialog_seq = 0
        self.notice = None           # current responseCode-5 dialog
        self.notice_seq = 0
        self.sent_at = 0.0
        self.log: list = []

    # ---- helpers ---------------------------------------------------------
    def tr(self, text, depth: int = 0):
        if not isinstance(text, str) or depth > 5:
            return text
        def rep(m):
            v = self.translations.get(m.group(1))
            return self.tr(v, depth + 1) if isinstance(v, str) else m.group(0)
        return re.sub(r"\$\{([^}]+)\}", rep, text)

    def note(self, line: str) -> None:
        with self.lock:
            self.log.append(time.strftime("%H:%M:%S ") + line)
            del self.log[:-80]

    def enqueue(self, obj: dict, label: str) -> None:
        self.outbox.put(obj)
        self.note(">> " + label)
        self.sent_at = time.monotonic()

    # ---- box session -----------------------------------------------------
    def run(self) -> None:
        while True:
            try:
                self._session()
            except (sf.SmartFriendsError, OSError) as e:
                self.connected = False
                self.error = str(e)
                self.note("Verbindung verloren: " + str(e))
            except Exception as e:  # ein Programmfehler darf die Verbindung nicht dauerhaft beenden
                self.connected = False
                self.error = f"{type(e).__name__}: {e}"
                self.note("Interner Fehler: " + self.error)
            time.sleep(3)

    def _session(self) -> None:
        box = sf.open_session()
        try:
            msg = box.get_all_new_infos(0)
            self._load(msg["response"])
            for m in box.backlog:
                self._on_message(m)
            self.connected, self.error = True, None
            self.note("Mit der Box verbunden")
            last_keepalive = time.monotonic()
            while True:
                m = box.read(0.2)
                if m is not None:
                    self._on_message(m)
                while True:
                    try:
                        box.send(self.outbox.get_nowait())
                    except queue.Empty:
                        break
                if time.monotonic() - last_keepalive > 20:
                    box.send({"command": "keepalive"})
                    last_keepalive = time.monotonic()
        finally:
            self.connected = False
            box.close()

    def _load(self, r: dict) -> None:
        self.translations = {x["key"]: x["value"] for x in (r.get("newLanguageTranslation") or {}).get("newTranslatedStrings", [])}
        defs = {}
        for rs in (r.get("newCompatibilityConfiguration") or {}).get("compatibleRadioStandards", []):
            for d in rs.get("compatibleDevices", []):
                defs[d.get("deviceDesignation")] = d
        rooms = {x["roomID"]: self.tr(x.get("roomName")) for x in r.get("newRoomInfos", [])}
        devices, sub = {}, {}
        for d in r.get("newDeviceInfos", []):
            master = d.get("masterDeviceID") or d["deviceID"]
            entry = devices.setdefault(master, {"master": master, "name": "", "room": "", "subs": {}, "actions": [], "motor": None})
            des = d.get("deviceDesignation")
            role = ("motor" if des in MOTOR_TYPES else "position" if "Position" in str(des) else
                    "failure" if "Failure" in str(des) else "signal" if "Rssi" in str(des) else None)
            if d.get("masterDeviceName"):
                entry["name"] = d["masterDeviceName"]
            if role:
                options = {o.get("value"): self.tr(o.get("name")) for o in ((defs.get(des) or {}).get("deviceType") or {}).get("textOptions", [])}
                entry["subs"][role] = {"id": d["deviceID"], "value": d.get("value"), "options": options}
                sub[d["deviceID"]] = (master, role)
            if role == "motor":
                entry["motor"] = d["deviceID"]
                entry["room"] = rooms.get(d.get("roomID"), "")
                for b in ((defs.get(des) or {}).get("actionCommands") or {}).get("buttons", []):
                    if b.get("command") in OFFERED_ACTIONS:
                        entry["actions"].append({"command": b["command"], "text": self.tr(b.get("text"))})
        for v in r.get("newDeviceValues", []):
            if v.get("deviceID") in sub:
                m, role = sub[v["deviceID"]]
                devices[m]["subs"][role]["value"] = v.get("value")
        with self.lock:
            self.devices = {m: e for m, e in devices.items() if e["motor"]}
            self.sub_to_master = sub

    def _on_message(self, m: dict) -> None:
        code = m.get("responseCode")
        if "programmingProcess" in m:
            pp = m["programmingProcess"]
            with self.lock:
                self.dialog_seq += 1
                self.dialog = pp
            self.sent_at = 0.0
            self.note("Dialog: " + (self.tr(pp.get("text")) or self.tr(pp.get("title")) or "").replace("\n", " ")[:120])
        elif code == 2 and m.get("responseMessage") == "newDeviceValue":
            r = m.get("response") or {}
            hit = self.sub_to_master.get(r.get("deviceID"))
            if hit:
                with self.lock:
                    self.devices[hit[0]]["subs"][hit[1]]["value"] = r.get("value")
        elif code == 5:
            with self.lock:
                self.notice_seq += 1
                self.notice = {"text": m.get("responseMessage"), **(m.get("response") or {})}
            self.note("Hinweis der Box: " + str(m.get("responseMessage")))
        elif code == -1:
            self.note("Fehler der Box: " + str(m.get("responseMessage")))
        elif code == 1:
            self.sent_at = 0.0

    # ---- actions from the browser -----------------------------------------
    def start_action(self, master: int, command: str) -> None:
        dev = self.devices[master]
        if command not in [a["command"] for a in dev["actions"]]:
            raise ValueError("Aktion nicht erlaubt")
        with self.lock:
            self.dialog = None
        self.enqueue({"command": "executeDeviceCommand", "deviceID": dev["motor"], "deviceCommand": command},
                     f"Aktion starten: {command} ({dev['name']})")

    def reply(self, seq: int, request_id: int, values: dict | None) -> None:
        with self.lock:
            pp = self.dialog
            if pp is None or seq != self.dialog_seq:
                raise ValueError("Dialog ist nicht mehr aktuell")
        msg = build_reply(pp, request_id, values)
        final = pp.get("nextCommand") == "success" or request_id < 0
        if msg is not None:
            self.enqueue(msg, f"Knopf {request_id} -> {pp.get('nextCommand')}")
        if final or msg is None:
            with self.lock:
                self.dialog = None
            self.note("Dialog geschlossen")

    def notice_reply(self, seq: int, button_id: int) -> None:
        with self.lock:
            n = self.notice
            if n is None or seq != self.notice_seq:
                return
            self.notice = None
        if n.get("nextCommand") and n["nextCommand"] != "success":
            self.enqueue({"command": n["nextCommand"], "buttonRequestID": button_id}, f"Hinweis beantwortet ({button_id})")

    def drive(self, master: int, value: int) -> None:
        if value not in (0, 1, 2):
            raise ValueError("Nur 0, 1, 2 erlaubt")
        dev = self.devices[master]
        self.enqueue({"command": "setDeviceValue", "deviceID": dev["motor"], "value": value},
                     f"{['Stopp', 'Auf', 'Ab'][value]} ({dev['name']})")

    def state(self) -> dict:
        with self.lock:
            devices = []
            for e in sorted(self.devices.values(), key=lambda e: (e["room"], e["name"])):
                subs = e["subs"]
                def val(role):
                    return subs.get(role, {}).get("value")
                def text(role):
                    s = subs.get(role, {})
                    return s.get("options", {}).get(s.get("value"))
                devices.append({"master": e["master"], "name": e["name"], "room": e["room"], "actions": e["actions"],
                                "motor": val("motor"), "position": val("position"), "failure": val("failure"),
                                "failureText": text("failure"), "signal": val("signal"), "signalText": text("signal")})
            dialog = None
            if self.dialog is not None:
                pp = self.dialog
                dialog = {"seq": self.dialog_seq, "title": self.tr(pp.get("title")), "text": self.tr(pp.get("text")),
                          "final": pp.get("nextCommand") == "success",
                          "items": json.loads(self.tr(json.dumps(pp.get("items", []), ensure_ascii=False))),
                          "raw": pp}
            notice = None
            if self.notice is not None:
                n = self.notice
                notice = {"seq": self.notice_seq, "text": self.tr(n.get("text")),
                          "buttons": [{"id": b.get("buttonRequestID"), "text": self.tr(b.get("buttonText"))} for b in n.get("buttons", [])]}
            return {"connected": self.connected, "error": self.error, "devices": devices, "dialog": dialog, "notice": notice,
                    "waiting": bool(self.sent_at and time.monotonic() - self.sent_at < 4), "log": self.log[-30:]}


PAGE = (Path(__file__).with_name("endlagen_app.html"))


def make_handler(ctl: Controller, token: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            return secrets.compare_digest(self.headers.get("X-Token", ""), token)

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                if not secrets.compare_digest(parse_qs(url.query).get("t", [""])[0], token):
                    return self._send(403, "Zugriff nur mit dem Link aus dem Startfenster.".encode("utf-8"), "text/plain; charset=utf-8")
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/state":
                if not self._authorized():
                    return self._send(403, b"{}")
                return self._send(200, json.dumps(ctl.state(), ensure_ascii=False).encode("utf-8"))
            self._send(404, b"{}")

        def do_POST(self):
            if not self._authorized():
                return self._send(403, b"{}")
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0") or 0)) or b"{}")
                path = urlparse(self.path).path
                if path == "/api/start":
                    ctl.start_action(int(body["master"]), str(body["command"]))
                elif path == "/api/reply":
                    ctl.reply(int(body["seq"]), int(body["requestID"]), body.get("values"))
                elif path == "/api/notice":
                    ctl.notice_reply(int(body["seq"]), int(body.get("id", 1)))
                elif path == "/api/drive":
                    ctl.drive(int(body["master"]), int(body["value"]))
                else:
                    return self._send(404, b"{}")
                self._send(200, b'{"ok":true}')
            except (KeyError, ValueError, TypeError) as e:
                self._send(400, json.dumps({"error": str(e)}, ensure_ascii=False).encode("utf-8"))
    return Handler


def lan_address() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((sf.load_config()["host"], 9))
        return s.getsockname()[0]
    finally:
        s.close()


def main() -> int:
    lan = "--lan" in sys.argv
    ctl = Controller()
    ctl.start()
    cfg = sf.load_config()
    token = cfg.get("app_token")
    if not token:                      # einmal erzeugen, damit der Link nach einem Neustart gleich bleibt
        token = cfg["app_token"] = secrets.token_urlsafe(9)
        sf.save_config(cfg)
    server = ThreadingHTTPServer(("0.0.0.0" if lan else "127.0.0.1", PORT), make_handler(ctl, token))
    print(f"Auf diesem PC:  http://127.0.0.1:{PORT}/?t={token}")
    if lan:
        print(f"Im Heimnetz:    http://{lan_address()}:{PORT}/?t={token}")
    print("Beenden mit Strg+C", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
