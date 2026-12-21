"""One-time code for the first-PIN web wizard (rework T3).

The wizard on http://127.0.0.1 creates the first approval PIN only with a code that a human sees in their
own terminal: the installer and `agentloadout setup` print it, `agentloadout pin-code` makes a new one.
Header, origin and requester-process checks cannot tell a browser driven by an agent from the user's
(rework B4); this code is the main safeguard. It is not stronger than `set-pin` itself: a process of the
same user that hides its agent markers can run `pin-code` too, or write the data files directly.

<home>/setup_code.json (0600) holds only a scrypt hash of the 8 digits with its salt, the expiry and the
count of wrong tries. A code works once and for 30 minutes; 5 wrong tries lock it until a new code is
made. Checks and the PIN write share the PIN lock (pin.create_first). The code is never logged.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import time
from pathlib import Path

from . import filelock, paths, pin

DIGITS = 8
TTL = 30 * 60
MAX_FAILS = 5


class CodeError(Exception):
    reason = "code"


class CodeMissing(CodeError):
    reason = "code_missing"

    def __init__(self):
        super().__init__("Belum ada kode aktif. Jalankan di terminal Anda sendiri: agentloadout pin-code")


class CodeExpired(CodeError):
    reason = "code_expired"

    def __init__(self):
        super().__init__("Kode sudah kedaluwarsa (berlaku 30 menit). Buat kode baru di terminal: agentloadout pin-code")


class CodeLocked(CodeError):
    reason = "code_locked"

    def __init__(self):
        super().__init__("Terlalu banyak kode salah, jadi kode ini dikunci. Buat kode baru di terminal: "
                         "agentloadout pin-code")


class WrongCode(CodeError):
    reason = "code_wrong"

    def __init__(self, left: int):
        self.left = left
        super().__init__(f"Kode salah. Sisa {left} percobaan sebelum kode dikunci.")


def code_file() -> Path:
    return paths.home() / "setup_code.json"


def _hash(code: str, salt: bytes) -> str:
    return pin._derive(code, salt, **pin.SCRYPT).hex()


def normalize(code) -> str:
    """'1234 5678' and '1234-5678' as typed from the terminal; anything else stays invalid."""
    return re.sub(r"[\s-]", "", code) if isinstance(code, str) else ""


def new() -> str:
    """Make a new code (replacing an older one and its wrong-try count). Only while no PIN exists."""
    with pin._threads, filelock.exclusive(pin.lock_file()):
        if pin.pin_file().exists():
            raise pin.PinAlreadySet()
        code = f"{secrets.randbelow(10 ** DIGITS):0{DIGITS}d}"
        salt = secrets.token_bytes(16)
        rec = {"salt": salt.hex(), "hash": _hash(code, salt), "expires_at": time.time() + TTL, "fails": 0,
               "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        paths.write_private(code_file(), json.dumps(rec))
        return code


def _read() -> dict | None:
    f = code_file()
    if not f.exists():
        return None
    try:
        rec = json.loads(f.read_text())
        ok = (isinstance(rec, dict) and re.fullmatch(r"[0-9a-f]{32}", rec.get("salt", ""))
              and re.fullmatch(r"[0-9a-f]{64}", rec.get("hash", "")) and isinstance(rec.get("fails"), int)
              and isinstance(rec.get("expires_at"), (int, float)))
    except (OSError, ValueError, TypeError):
        ok = False
    if not ok:
        raise CodeLocked()  # unreadable: fail closed until a new code is made
    return rec


class CodeFormat(CodeError):
    reason = "code_format"

    def __init__(self):
        super().__init__("Kode terdiri dari 8 angka. Spasi boleh.")


def check_format(code) -> str:
    """The code without spaces or hyphens, or CodeFormat. A malformed code is not counted as a try."""
    given = normalize(code)
    if not re.fullmatch(rf"\d{{{DIGITS}}}", given):
        raise CodeFormat()
    return given


def consume(code) -> float:
    """Check `code` under the PIN lock while no PIN exists. Returns when the code would have expired (the
    end of the setup session it opens). Raises pin.PinAlreadySet, CodeFormat or another CodeError."""
    check_format(code)
    with pin._threads, filelock.exclusive(pin.lock_file()):
        if pin.pin_file().exists():
            raise pin.PinAlreadySet()
        return consume_locked(code)


def consume_locked(code) -> float:
    """Check `code`; the caller holds the PIN lock. A right code is deleted (single use) and its expiry
    returned; a wrong one is counted. Raises a CodeError unless the code is right."""
    rec = _read()
    if rec is None:
        raise CodeMissing()
    if rec["fails"] >= MAX_FAILS:
        raise CodeLocked()
    if time.time() > rec["expires_at"]:
        raise CodeExpired()
    given = normalize(code)
    good = bool(re.fullmatch(rf"\d{{{DIGITS}}}", given)) and hmac.compare_digest(
        _hash(given, bytes.fromhex(rec["salt"])), rec["hash"])
    if good:
        code_file().unlink(missing_ok=True)
        return float(rec["expires_at"])
    rec["fails"] += 1
    paths.write_private(code_file(), json.dumps(rec))
    if rec["fails"] >= MAX_FAILS:
        raise CodeLocked()
    raise WrongCode(MAX_FAILS - rec["fails"])


def state() -> str:
    """'none', 'active', 'expired' or 'locked' (shown to the wizard; never the code)."""
    try:
        rec = _read()
    except CodeLocked:
        return "locked"
    if rec is None:
        return "none"
    if rec["fails"] >= MAX_FAILS:
        return "locked"
    return "expired" if time.time() > rec["expires_at"] else "active"
