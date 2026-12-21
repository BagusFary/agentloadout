"""`agentloadout doctor` (rework T4): read-only, offline by default, never prints a token, exit 1 only on GAGAL."""
import datetime as dt
import json
import shutil
import socket
import sqlite3
import time

from conftest import ROOT, fake_token

GUIDE = ROOT / "src" / "agentloadout" / "skill" / "agentloadout"


def tree(root):
    """Every file and folder under the sandbox (except the PATH helper) with size and mtime."""
    out = {}
    for p in root.rglob("*"):
        if "pathbin" in p.parts or p.name.startswith("ui-"):  # ui-*.log: the test web server's own log
            continue
        st = p.lstat()
        out[str(p)] = (st.st_size, st.st_mtime_ns)
    return out


def doctor(sb, *args, extra_env=None):
    before = tree(sb.root)
    t = time.time()
    r = sb.cli("doctor", *args, extra_env=extra_env)
    took = time.time() - t
    assert tree(sb.root) == before, "doctor created or changed a file"
    out = r.stdout
    assert out.isascii() and "\033[" not in out and not r.stderr
    return r.returncode, out, took


def line(out, name):
    return next(ln for ln in out.splitlines() if ln[14:].startswith(name))


def healthy(sb):
    """Cursor registered with the current command, guide skill installed, fresh catalog."""
    exe = sb.root / "bin" / "agentloadout"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\n")
    (sb.home / ".cursor").mkdir()
    (sb.home / ".cursor" / "mcp.json").write_text(json.dumps(
        {"mcpServers": {"agentloadout": {"type": "stdio", "command": str(exe), "args": ["mcp"]}}}))
    dest = sb.home / ".agents" / "skills" / "agentloadout"
    shutil.copytree(GUIDE, dest)
    (dest / ".installed-by-agentloadout").write_text("test\n")
    sb.catalog()
    return {"AGENTLOADOUT_MCP_COMMAND": f"{exe} mcp"}


def test_fresh_home_creates_nothing_and_fails(sb):
    rc, out, took = doctor(sb)
    assert rc == 1 and took < 2
    assert not sb.al.exists()
    assert out.startswith("Agent Loadout ") and "pemeriksaan" in out.splitlines()[0]
    assert line(out, "uv").startswith("  OK  ")
    assert "GAGAL       Agen AI" in out and "tidak ada agen AI yang terdeteksi" in out
    assert "PERINGATAN  PIN             belum dibuat, rencana belum bisa disetujui" in out
    assert f"              Perbaiki: agentloadout pin-code, lalu buka http://127.0.0.1:{sb.port}" in out
    assert "OK          Token GitHub    tidak ada (opsional, katalog tetap lengkap)" in out
    assert "GAGAL       Katalog" in out and f"OK          Port web        {sb.port} bebas" in out
    assert out.rstrip().endswith("Setelah memperbaiki, jalankan lagi: agentloadout doctor")


def test_new_install_is_green_except_pin(sb):
    env = healthy(sb)
    rc, out, _ = doctor(sb, extra_env=env)
    assert rc == 0, out
    assert "OK          Cursor          server MCP terdaftar, path benar" in out
    assert "OK          Skill panduan   terpasang di ~/.agents/skills" in out
    assert line(out, "Katalog").startswith("  OK") and line(out, "Katalog").endswith(" item, umur 0 jam")
    assert "Hasil: 6 OK, 1 peringatan, 0 gagal." in out
    sb.set_pin("13572468")
    rc, out, _ = doctor(sb, extra_env=env)
    assert rc == 0 and "OK          PIN             sudah dibuat" in out
    assert out.rstrip().endswith("0 gagal.")  # nothing to fix: no "jalankan lagi" line


def test_harness_and_skill_problems(sb):
    env = healthy(sb)
    other = sb.root / "bin" / "old-agentloadout"
    other.write_text("#!/bin/sh\n")
    cfg = sb.home / ".cursor" / "mcp.json"
    cfg.write_text(json.dumps({"mcpServers": {"agentloadout": {"command": str(other), "args": ["mcp"]}}}))
    (sb.home / ".agents" / "skills" / "agentloadout" / "SKILL.md").write_text("old guide\n")
    rc, out, _ = doctor(sb, extra_env=env)
    assert rc == 0
    assert "PERINGATAN  Cursor          server MCP menunjuk path lama" in out
    assert "Perbaiki: agentloadout setup --to cursor" in out
    assert "PERINGATAN  Skill panduan   versi lama di ~/.agents/skills" in out

    cfg.write_text(json.dumps({"mcpServers": {"agentloadout": {"command": str(sb.root / "gone"), "args": ["mcp"]}}}))
    (sb.home / ".agents" / "skills" / "agentloadout" / ".installed-by-agentloadout").unlink()
    rc, out, _ = doctor(sb, extra_env=env)
    assert rc == 1
    assert "GAGAL       Cursor          server MCP menunjuk file yang tidak ada" in out
    assert "bukan dari Agent Loadout" in line(out, "Skill panduan")

    cfg.write_text("{}")
    rc, out, _ = doctor(sb, extra_env=env)
    assert rc == 1 and "GAGAL       Cursor          config terdeteksi, server MCP belum terdaftar" in out


def test_openbot_is_info_only(sb):
    env = healthy(sb)
    (sb.home / ".config" / "OpenBot").mkdir(parents=True)
    rc, out, _ = doctor(sb, extra_env={**env, "XDG_CONFIG_HOME": str(sb.home / ".config")})
    assert rc == 0
    assert line(out, "OpenBot").startswith("  INFO") and "openbot.list_mcp_servers" in out
    assert "Hasil: 6 OK, 1 peringatan, 0 gagal." in out  # INFO is not counted


def test_broken_pin_record_fails(sb):
    sb.al.mkdir()
    (sb.al / "approval_pin.json").write_text('{"algo": "scrypt", "salt": 5}')
    rc, out, _ = doctor(sb)
    assert rc == 1 and "GAGAL       PIN             catatan PIN rusak" in out
    assert "Perbaiki: agentloadout set-pin --reset" in out


def test_token_never_shown(sb):
    good, bad = fake_token("GOOD" + "x" * 30), fake_token("BAD" + "y" * 30)
    rc, out, _ = doctor(sb, extra_env={"GITHUB_TOKEN": good})
    assert good not in out and good[-4:] not in out
    assert "PERINGATAN  Token GitHub    ada (variabel GITHUB_TOKEN), tapi belum diuji" in out
    assert "Perbaiki: agentloadout set-token --test" in out

    sb.al.mkdir()
    (sb.al / "github_token").write_text(bad + "\n")
    rc, out, _ = doctor(sb, "--online")
    assert bad not in out and bad[-4:] not in out
    assert rc == 1 and "GAGAL       Token GitHub    ada (disimpan Agent Loadout), ditolak GitHub" in out
    assert "Perbaiki: agentloadout set-token --clear" in out

    rc, out, _ = doctor(sb, "--online", extra_env={"GITHUB_TOKEN": good})
    assert good not in out and "OK          Token GitHub    ada (variabel GITHUB_TOKEN), diterima GitHub" in out
    assert "OK          GitHub          terhubung, sisa kuota 4999/5000 per jam" in out


def test_uv_outside_path_is_a_new_terminal_away(tmp_path, monkeypatch):
    from agentloadout import doctor as D
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("HOME", str(tmp_path))
    r = D.check_uv()
    assert r["status"] == D.FAIL and "install lagi" not in str(r)
    uv = tmp_path / ".local" / "bin" / "uv"
    uv.parent.mkdir(parents=True)
    uv.write_text("#!/bin/sh\n")
    uv.chmod(0o755)
    r = D.check_uv()  # Q1: the official installer put it there; only this terminal does not know it yet
    assert r["status"] == D.WARN and "~/.local/bin/uv" in str(r) and "buka terminal baru" in str(r)


def test_offline_by_default(sb):
    rc, out, _ = doctor(sb, extra_env={"AGENTLOADOUT_GITHUB_API": "http://127.0.0.1:9"})
    assert "GitHub " not in out.replace("Token GitHub", "")
    rc, out, _ = doctor(sb, "--online", extra_env={"AGENTLOADOUT_GITHUB_API": "http://127.0.0.1:9"})
    assert "PERINGATAN  GitHub          tidak bisa dihubungi" in out


def test_quota_exhausted_is_not_offline():
    from agentloadout import doctor
    line_ = doctor.check_github({"ok": None, "status": 403, "error": "GitHub menjawab HTTP 403"})
    assert line_["status"] == doctor.WARN and "kuota habis" in line_["detail"] and "tidak bisa" not in line_["detail"]


def test_stale_and_broken_catalog(sb):
    db = sb.catalog()
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=10)).isoformat()
    con = sqlite3.connect(db)
    con.execute("UPDATE meta SET value=? WHERE key='last_run'", (json.dumps({"at": old}),))
    con.commit()
    con.close()
    rc, out, _ = doctor(sb)
    assert "umur 10 hari (lebih dari 7 hari)" in line(out, "Katalog") and line(out, "Katalog").startswith("  PERINGATAN")
    db.write_bytes(b"not a database")
    rc, out, _ = doctor(sb)
    assert "GAGAL       Katalog         rusak (tidak terbaca)" in out and "Perbaiki: agentloadout refresh" in out


def test_port_in_use(sb):
    with socket.socket() as s:
        s.bind(("127.0.0.1", sb.port))
        s.listen()
        rc, out, _ = doctor(sb)
    assert rc == 1 and f"GAGAL       Port web        {sb.port} dipakai program lain" in out
    assert "Perbaiki: agentloadout ui --port " in out


def test_port_used_by_our_web(sb):
    ui = sb.ui()
    rc, out, _ = doctor(sb)
    assert f"OK          Port web        {ui.port} dipakai Agent Loadout (web berjalan)" in out


def test_color_only_on_a_terminal_without_no_color(sb):
    from agentloadout import doctor as d
    lines = [d._line(d.WARN, "PIN", "belum dibuat", "x")]
    assert "\033[33m" in d.render(lines, True) and "\033[" not in d.render(lines, False)
    env = {**sb.env, "TERM": "xterm-256color"}
    assert "\033[" in sb.pty_run("doctor", env=env)["out"]
    assert "\033[" not in sb.pty_run("doctor", env={**env, "NO_COLOR": "1"})["out"]
