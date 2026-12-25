"""Minimal client for the Schellenberg / Smart Friends Box local API.

Protocol (reverse engineered, see README.md):
  * TLS 1.2 on TCP port 4300, self-signed certificate
  * one JSON object per line, "\n" terminated; answers end with "\r\n"
  * login: helo -> salt + sessionSalt -> digest -> login -> sessionID
"""
from __future__ import annotations

import base64
import hashlib
import json
import socket
import ssl
import time
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name("config.json")
DEFAULT_PORT = 4300

# Values the original app sent at login. The box only checks that they look sane.
CSYMBOL = "D19033i"
SHC_VERSION = "3.6.4"
# API version per "majorApiVersion" of the box - the same table the original app uses.
# A box with newer firmware may want a higher minor version (e.g. "3.4"), otherwise it shows an
# "update your app" notice. "sf.py setup" finds the right value and stores it as "sh_api_version".
API_VERSION_BY_MAJOR = {"2": "2.20", "3": "3.3"}


class SmartFriendsError(Exception):
    pass


def password_hash(password: str, salt_b64: str) -> str:
    """Stage 1 of the digest: base64(SHA256(password + salt)). Safe to store instead of the password."""
    raw = password.encode("utf-8") + base64.b64decode(salt_b64)
    return base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii")


def session_digest(pw_hash_b64: str, session_salt_b64: str) -> str:
    """Stage 2: base64(SHA1(stage1 + sessionSalt))."""
    raw = pw_hash_b64.encode("utf-8") + base64.b64decode(session_salt_b64)
    return base64.b64encode(hashlib.sha1(raw).digest()).decode("ascii")


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        raise SmartFriendsError(f"{CONFIG_PATH.name} fehlt - zuerst 'python sf.py setup' ausfuehren.")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


class Box:
    def __init__(self, host: str, port: int = DEFAULT_PORT, cert_sha256: str | None = None, timeout: float = 8.0):
        self.host = host
        self.port = port
        self.cert_sha256 = cert_sha256
        self.timeout = timeout
        self.sock: ssl.SSLSocket | None = None
        self.session_id: str | None = None
        self.major_api: str = "3"
        self.login_info: dict = {}
        self._buf = b""
        self.backlog: list[dict] = []  # messages read while waiting for something else
        self.trace = None  # optional callable(direction, obj)

    # ---- transport -------------------------------------------------------
    def connect(self) -> str:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # self-signed; we pin the fingerprint instead
        ctx.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        try:
            ctx.set_ciphers("ALL:@SECLEVEL=0")
        except ssl.SSLError:
            pass
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        self.sock = ctx.wrap_socket(raw)
        der = self.sock.getpeercert(binary_form=True) or b""
        fp = hashlib.sha256(der).hexdigest()
        if self.cert_sha256 and fp != self.cert_sha256:
            self.close()
            raise SmartFriendsError("Zertifikat der Box hat sich geaendert - Verbindung abgebrochen.")
        return fp

    def close(self) -> None:
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        try:
            if self.session_id and self.sock:
                self.send({"command": "logout"})
        except Exception:
            pass
        self.close()

    def send(self, obj: dict) -> None:
        if self.session_id and "sessionID" not in obj:
            obj = {**obj, "sessionID": self.session_id}
        if self.trace:
            self.trace(">>", obj)
        assert self.sock is not None
        self.sock.sendall((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))

    def read(self, timeout: float | None = None) -> dict | None:
        """Return the next message, or None on timeout."""
        assert self.sock is not None
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while b"\n" not in self._buf:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                chunk = self.sock.recv(65536)
            except (socket.timeout, TimeoutError, ssl.SSLWantReadError):
                return None
            if not chunk:
                raise SmartFriendsError("Box hat die Verbindung geschlossen.")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        line = line.strip()
        if not line:
            return self.read(max(0.0, deadline - time.monotonic()))
        try:
            msg = json.loads(line.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            msg = {"_raw": line.decode("utf-8", "replace")}
        if self.trace:
            self.trace("<<", msg)
        return msg

    def request(self, obj: dict, match=None, timeout: float | None = None) -> dict:
        """Send and wait for the first message accepted by match (default: any non-push message)."""
        self.send(obj)
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            msg = self.read(max(0.0, deadline - time.monotonic()))
            if msg is None:
                raise SmartFriendsError(f"Keine Antwort auf {obj.get('command')}")
            if match is None:
                if not is_push(msg):
                    return msg
            elif match(msg):
                return msg
            elif msg.get("responseCode") == -1:
                return msg
            self.backlog.append(msg)

    # ---- session ---------------------------------------------------------
    def helo(self, username: str) -> dict:
        msg = self.request({"command": "helo", "username": username})
        resp = msg.get("response") or {}
        if "salt" not in resp:
            raise SmartFriendsError(f"helo abgelehnt: {json.dumps(msg)[:300]}")
        self.major_api = str(resp.get("majorApiVersion") or "3")
        return resp

    def login(self, username: str, pw_hash: str, session_salt: str, api_version: str | None = None) -> dict:
        msg = self.request({
            "command": "login",
            "username": username,
            "digest": session_digest(pw_hash, session_salt),
            "cSymbol": CSYMBOL,
            "shcVersion": SHC_VERSION,
            "shApiVersion": api_version or API_VERSION_BY_MAJOR.get(self.major_api, "3.3"),
        })
        resp = msg.get("response") or {}
        if not resp.get("sessionID"):
            raise SmartFriendsError(f"Login fehlgeschlagen: {json.dumps(msg)[:300]}")
        self.session_id = resp["sessionID"]
        self.login_info = resp
        return resp

    def get_all_new_infos(self, timestamp: int = 0, timeout: float = 30.0) -> dict:
        msg = self.request(
            {"command": "getAllNewInfos", "timestamp": timestamp,
             "compatibilityConfigurationVersion": "0", "languageTranslationVersion": "0"},
            match=lambda m: isinstance(m.get("response"), dict) and "currentTimestamp" in m["response"],
            timeout=timeout,
        )
        return msg

    def set_device_value(self, device_id: int, value) -> None:
        self.send({"command": "setDeviceValue", "deviceID": device_id, "value": value})


def is_push(msg: dict) -> bool:
    return msg.get("responseMessage") in {
        "newDeviceValue", "newDeviceInfo", "newSwitchingSequenceInfo", "newSwitchingSequenceStatus",
    }


def open_session(trace=None) -> Box:
    cfg = load_config()
    box = Box(cfg["host"], cfg.get("port", DEFAULT_PORT), cfg.get("cert_sha256"))
    box.trace = trace
    box.connect()
    salts = box.helo(cfg["username"])
    box.login(cfg["username"], cfg["pw_hash"], salts["sessionSalt"], cfg.get("sh_api_version"))
    return box
