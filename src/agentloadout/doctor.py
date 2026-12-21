"""`agentloadout doctor`: check an installation and print one fix per problem.

Rules (rework T4):
- Read-only. Nothing is created or changed: paths come from paths.home_dir() (never paths.home(), which
  creates the data folder), the catalog is opened with SQLite mode=ro (never db.connect()), and
  config.load(), token_store and instance_id() are not used because they create files.
- Agents run this too: a token or PIN is never printed, only whether it exists and where it comes from.
- Offline and fast by default (under 2 seconds). GitHub is contacted only with --online.
- Plain ASCII (Windows code pages); color only on a color-capable terminal and never with NO_COLOR.
- Levels: OK, PERINGATAN (warning), GAGAL (failure), INFO (not counted). Exit 1 only when a check failed;
  a new install without a PIN is a warning, so an installer can still exit 0.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

from . import __version__, paths

OK, WARN, FAIL, INFO = "OK", "PERINGATAN", "GAGAL", "INFO"
COLORS = {OK: "32", WARN: "33", FAIL: "31", INFO: "36"}
STALE_DAYS = 7
DEFAULT_PORT = 8787
TOKEN_LABELS = {"env": "variabel GITHUB_TOKEN", "env_file": "variabel GITHUB_TOKEN_FILE",
                "managed": "disimpan Agent Loadout", "config": "token_file di config.toml"}


def _line(status, name, detail, fix=None) -> dict:
    return {"status": status, "name": name, "detail": detail, "fix": fix}


def _tilde(p: Path) -> str:
    try:
        return "~/" + Path(p).relative_to(Path.home()).as_posix()
    except ValueError:
        return str(p)


def _config() -> dict:
    try:
        with open(paths.home_dir() / "config.toml", "rb") as fh:
            return tomllib.load(fh)
    except (OSError, ValueError):
        return {}


def _port(cfg: dict) -> int:
    for v in (os.environ.get("AGENTLOADOUT_PORT"), (cfg.get("web") or {}).get("port")):
        try:
            if v not in (None, ""):
                return int(v)
        except (TypeError, ValueError):
            pass
    return DEFAULT_PORT


# --------------------------------------------------------------------------- checks
def check_uv() -> dict:
    uv = shutil.which("uv")
    if not uv:
        # the official installer puts uv in ~/.local/bin, which a shell opened before it does not know yet
        local = Path.home() / ".local" / "bin" / ("uv.exe" if os.name == "nt" else "uv")
        if local.is_file():
            return _line(WARN, "uv", f"uv ada di {_tilde(local)}, tapi terminal ini belum mengenalnya",
                         "buka terminal baru")
        return _line(FAIL, "uv", "uv tidak ditemukan di PATH",
                     "pasang uv dengan perintah install Agent Loadout, lalu buka terminal baru")
    try:
        out = subprocess.run([uv, "--version"], capture_output=True, text=True, timeout=5).stdout.split()
        ver = out[1] if len(out) > 1 else "?"
    except (OSError, subprocess.SubprocessError):
        ver = "?"
    return _line(OK, "uv", f"uv {ver} ditemukan")


def _entry_cmd(entry) -> tuple[str | None, list]:
    """(command, args) of a registered MCP entry in any harness format (OpenCode keeps one list)."""
    if not isinstance(entry, dict):
        return None, []
    cmd, args = entry.get("command"), entry.get("args") or []
    if isinstance(cmd, list):
        cmd, args = (cmd[0] if cmd else None), cmd[1:]
    return (cmd if isinstance(cmd, str) else None), (list(args) if isinstance(args, list) else [])


def check_harnesses() -> tuple[list[dict], list]:
    from . import cli, harness
    try:
        spec = cli.mcp_spec()
    except cli.SetupError:
        spec = None  # running from a throwaway uv env: only check that the registered file exists
    lines, found = [], []
    for a in harness.ADAPTERS.values():
        try:
            if not a.detect():
                continue
        except OSError:
            continue
        found.append(a)
        if a.id == "openbot":
            lines.append(_line(INFO, a.name, "server MCP disimpan di aplikasi OpenBot; agen OpenBot bisa cek "
                                             "dengan openbot.list_mcp_servers"))
            continue
        fix = f"agentloadout setup --to {a.id}"
        entry = a.list_mcp().get(cli.MCP_NAME)
        if entry is None:
            lines.append(_line(FAIL, a.name, "config terdeteksi, server MCP belum terdaftar", fix))
            continue
        cmd, args = _entry_cmd(entry)
        if not cmd or not os.path.isfile(cmd if os.path.isabs(cmd) else (shutil.which(cmd) or "")):
            lines.append(_line(FAIL, a.name, "server MCP menunjuk file yang tidak ada", fix))
        elif spec is not None and (cmd, args) != (spec.get("command"), spec.get("args", [])):
            lines.append(_line(WARN, a.name, "server MCP menunjuk path lama", fix))
        else:
            lines.append(_line(OK, a.name, "server MCP terdaftar, path benar"))
    if not found:
        lines.append(_line(FAIL, "Agen AI", "tidak ada agen AI yang terdeteksi",
                           "pasang Claude Code, Codex, Cursor, Gemini CLI atau OpenCode, lalu: agentloadout setup --yes"))
    return lines, found


def check_guide(found) -> dict | None:
    from . import cli, harness
    locs = harness.skill_locations_for([a.id for a in found])
    if not locs:
        return None
    try:
        want = (cli._guide_src() / "SKILL.md").read_bytes()
    except OSError:
        want = None
    state = {}
    for loc in locs:
        root = harness.SKILL_LOCATIONS[loc]["dir"]
        dest = root / "agentloadout"
        if not (dest / "SKILL.md").is_file():
            state[root] = "missing"
        elif not cli._is_our_guide(dest):
            state[root] = "foreign"
        else:
            try:
                state[root] = "ok" if want is None or (dest / "SKILL.md").read_bytes() == want else "old"
            except OSError:
                state[root] = "missing"
    dirs = lambda kind: " dan ".join(_tilde(r) for r, s in state.items() if s == kind)  # noqa: E731
    if "missing" in state.values():
        return _line(FAIL, "Skill panduan", f"belum terpasang di {dirs('missing')}", "agentloadout setup --yes")
    if "foreign" in state.values():
        return _line(WARN, "Skill panduan", f"{dirs('foreign')}/agentloadout berisi skill lain (bukan dari Agent Loadout)",
                     "ganti nama folder itu, lalu: agentloadout setup --yes")
    if "old" in state.values():
        return _line(WARN, "Skill panduan", f"versi lama di {dirs('old')}", "agentloadout setup --yes")
    return _line(OK, "Skill panduan", f"terpasang di {dirs('ok')}")


def check_pin(port: int) -> dict:
    from . import pin
    f = paths.home_dir() / "approval_pin.json"
    if not f.exists():
        fix = (f"buka http://127.0.0.1:{port} di browser komputer ini, masukkan kode dari `agentloadout pin-code`"
               if sys.platform.startswith("linux") else "jalankan di terminal Anda sendiri: agentloadout set-pin")
        return _line(WARN, "PIN", "belum dibuat, rencana belum bisa disetujui", fix)
    try:
        rec = json.loads(f.read_text())
        ok = pin.record_ok(rec)
    except (OSError, ValueError):
        ok = False
    if not ok:
        return _line(FAIL, "PIN", "catatan PIN rusak", "agentloadout set-pin --reset")
    return _line(OK, "PIN", "sudah dibuat lewat wizard web" if rec.get("set_by") == "web-wizard" else "sudah dibuat")


def _token(cfg: dict) -> tuple[str | None, str]:
    """(source id, token) of the active GitHub token, same order as config.github_token(). Never printed."""
    from .config import read_secret
    cands = (("env", (os.environ.get("GITHUB_TOKEN") or "").strip()),
             ("env_file", read_secret(os.environ.get("GITHUB_TOKEN_FILE", ""))),
             ("managed", read_secret(str(paths.home_dir() / "github_token"))),
             ("config", read_secret((cfg.get("github") or {}).get("token_file") or "")))
    return next(((s, t) for s, t in cands if t), (None, ""))


def check_token(cfg: dict, online: dict | None) -> dict:
    src, tok = _token(cfg)
    if not src:
        return _line(OK, "Token GitHub", "tidak ada (opsional, katalog tetap lengkap)")
    label = TOKEN_LABELS[src]
    clear = ("agentloadout set-token --clear" if src == "managed"
             else f"hapus atau ganti token di {label}")
    if online is not None and online.get("ok") is not None:
        if online["ok"]:
            return _line(OK, "Token GitHub", f"ada ({label}), diterima GitHub")
        return _line(FAIL, "Token GitHub", f"ada ({label}), ditolak GitHub", clear)
    try:
        check = json.loads((paths.home_dir() / "github_token.check.json").read_text())
    except (OSError, ValueError):
        check = None
    if isinstance(check, dict) and len(tok) >= 12 and check.get("last4") == tok[-4:]:
        if check.get("ok") is False:
            return _line(FAIL, "Token GitHub", f"ada ({label}), ditolak GitHub", clear)
        if check.get("ok"):
            return _line(OK, "Token GitHub", f"ada ({label}), diuji {str(check.get('at') or '')[:10]}")
    return _line(WARN, "Token GitHub", f"ada ({label}), tapi belum diuji", "agentloadout set-token --test")


def check_github(online: dict) -> dict:
    if online.get("status") in (403, 429):  # reached, but the hourly quota (often the anonymous one) is used up
        return _line(WARN, "GitHub", f"terhubung, tapi kuota habis (HTTP {online['status']})",
                     "tunggu sekitar 1 jam, atau pasang token: agentloadout set-token")
    if online.get("ok") is None:
        return _line(WARN, "GitHub", "tidak bisa dihubungi", "periksa koneksi internet, lalu: agentloadout doctor --online")
    core = online.get("core") or {}
    left = f", sisa kuota {core.get('remaining')}/{core.get('limit')} per jam" if core.get("limit") else ""
    return _line(OK, "GitHub", f"terhubung{left}")


def check_catalog() -> dict:
    fix = "agentloadout refresh"
    env = os.environ.get("AGENTLOADOUT_DB")
    f = Path(env).expanduser() if env else paths.home_dir() / "catalog.db"
    if not f.is_file():
        return _line(FAIL, "Katalog", "kosong (belum diunduh)", fix)
    # mode=ro alone still creates catalog.db-wal/-shm next to a WAL database. Without a -wal file every
    # change is already in the main file, so immutable=1 reads it exactly and creates nothing. With a -wal
    # file (a writer is or was active) the WAL must be read: mode=ro, and its -shm normally exists already.
    wal = Path(str(f) + "-wal").exists()
    try:
        con = sqlite3.connect(f.resolve().as_uri() + ("?mode=ro" if wal else "?immutable=1"), uri=True, timeout=2)
        try:
            n = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
            row = con.execute("SELECT value FROM meta WHERE key='last_run'").fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return _line(FAIL, "Katalog", "rusak (tidak terbaca)", fix)
    if not n:
        return _line(FAIL, "Katalog", "kosong (0 item)", fix)
    try:
        at = dt.datetime.fromisoformat(json.loads(row[0])["at"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=dt.timezone.utc)
        hours = max((dt.datetime.now(dt.timezone.utc) - at).total_seconds() / 3600, 0)
    except (TypeError, ValueError, KeyError, IndexError):
        return _line(WARN, "Katalog", f"{n} item, umur tidak diketahui", fix)
    age = f"umur {int(hours)} jam" if hours < 48 else f"umur {int(hours // 24)} hari"
    if hours > STALE_DAYS * 24:
        return _line(WARN, "Katalog", f"{n} item, {age} (lebih dari {STALE_DAYS} hari)", fix)
    return _line(OK, "Katalog", f"{n} item, {age}")


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


def _is_agentloadout(port: int) -> bool:
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # loopback: never via a proxy
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=1) as r:
            return "instance" in json.loads(r.read(4096) or b"{}")
    except (OSError, ValueError, AttributeError):
        return False


def check_port(port: int) -> dict:
    if not _listening(port):
        return _line(OK, "Port web", f"{port} bebas")
    if _is_agentloadout(port):
        return _line(OK, "Port web", f"{port} dipakai Agent Loadout (web berjalan)")
    other = next((p for p in range(port + 1, port + 50) if p < 65536 and not _listening(p)), port + 1)
    return _line(FAIL, "Port web", f"{port} dipakai program lain", f"agentloadout ui --port {other}")


# --------------------------------------------------------------------------- run
def run_checks(online: bool = False) -> list[dict]:
    cfg = _config()
    port = _port(cfg)
    gh = None
    if online:
        from . import github_check
        gh = github_check.test(_token(cfg)[1] or None)
    lines = [check_uv()]
    harness_lines, found = check_harnesses()
    lines += harness_lines
    guide = check_guide(found)
    if guide:
        lines.append(guide)
    lines += [check_pin(port), check_token(cfg, gh)]
    if gh is not None:
        lines.append(check_github(gh))
    lines += [check_catalog(), check_port(port)]
    return lines


def render(lines: list[dict], color: bool) -> str:
    c = (lambda code, s: f"\033[{code}m{s}\033[0m") if color else (lambda code, s: s)
    out = [c("1", f"Agent Loadout {__version__} - pemeriksaan"), ""]
    for ln in lines:
        status = c(COLORS[ln["status"]], f"{ln['status']:<10}")
        out.append(f"  {status}  {ln['name']:<14}  {ln['detail']}")
        if ln["fix"]:
            out.append(" " * 14 + c("2", f"Perbaiki: {ln['fix']}"))
    n = {s: sum(1 for ln in lines if ln["status"] == s) for s in (OK, WARN, FAIL)}
    out += ["", f"Hasil: {c(COLORS[OK], str(n[OK]) + ' OK')}, {c(COLORS[WARN], str(n[WARN]) + ' peringatan')}, "
                f"{c(COLORS[FAIL], str(n[FAIL]) + ' gagal')}."]
    if n[WARN] + n[FAIL]:
        out.append("Setelah memperbaiki, jalankan lagi: agentloadout doctor")
    return "\n".join(out)


def main(online: bool = False) -> int:
    from .menu import color_ok
    lines = run_checks(online)
    try:
        sys.stdout.reconfigure(errors="replace")  # a non-ASCII folder name must not crash a cp1252 console
    except (AttributeError, ValueError):
        pass
    print(render(lines, color_ok()))
    return 1 if any(ln["status"] == FAIL for ln in lines) else 0
