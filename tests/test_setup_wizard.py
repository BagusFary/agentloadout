"""First-PIN web wizard (rework T3): pin.create_first, the one-time terminal code, the requester-process
check and /api/setup/*. Every gate is refused when it is broken; the PIN and the code never leak."""
import json
import os
import socket
import subprocess
import sys
import threading
import time

import pytest

PIN = "24681357"
OK_BOOT = "import agentloadout.peerproc as p\np.verdict = lambda *a: 'ok'"


# ------------------------------------------------------------------ helpers
def new_code(sb) -> str:
    """Test stand-in for the human reading the code in their own terminal."""
    return sb.py("from agentloadout import setup_code; print(setup_code.new())").stdout.strip()


def page(ui) -> dict:
    return {"Origin": f"http://127.0.0.1:{ui.port}", "Sec-Fetch-Site": "same-origin", "X-Agentloadout": "1"}


def state(ui, headers=None, host=None):
    return ui.request("GET", "/api/setup/state", headers=page(ui) if headers is None else headers, host=host)


def token(ui) -> str:
    r = state(ui)
    assert r["status"] == 200 and r["json"]["available"], r["json"]
    return r["json"]["page_token"]


def send(ui, path, body, headers=None, host=None, tok=None):
    body = {"page_token": tok if tok is not None else token(ui), **body}
    return ui.request("POST", path, headers=page(ui) if headers is None else headers, body=body, host=host)


def code_step(ui, code, **kw):
    return send(ui, "/api/setup/code", {"code": code}, **kw)


def pin_step(ui, session, pin_value=PIN, confirm=None, **kw):
    return send(ui, "/api/setup/pin", {"session": session, "pin": pin_value,
                                       "confirm": pin_value if confirm is None else confirm}, **kw)


def open_session(sb, ui) -> str:
    r = code_step(ui, new_code(sb))
    assert r["status"] == 200 and r["json"]["session"] and r["json"]["page_token"], r["json"]
    return r["json"]["session"]


@pytest.fixture
def wiz(sb):
    sb.catalog()
    return sb.ui(boot=OK_BOOT)


def pin_file(sb):
    return sb.al / "approval_pin.json"


def code_file(sb):
    return sb.al / "setup_code.json"


# ------------------------------------------------------------------ pin.create_first
def test_create_first_sets_once_and_never_counts(sb):
    sb.py("from agentloadout import pin\nassert pin.create_first('24681357') >= 1")
    rec = json.loads(pin_file(sb).read_text())
    assert rec["set_by"] == "web-wizard" and PIN not in pin_file(sb).read_text()
    assert pin_file(sb).stat().st_mode & 0o777 == 0o600
    sb.py("from agentloadout import pin\n"
          "try:\n    pin.create_first('99999999')\nexcept pin.PinAlreadySet: pass\nelse: raise SystemExit(1)\n"
          "assert pin.verify('24681357')")
    assert json.loads(pin_file(sb).read_text()).get("fails", 0) == rec.get("fails", 0)


def test_create_first_bad_format_writes_nothing(sb):
    sb.py("from agentloadout import pin\n"
          "for bad in ('1234567', 'abcdefgh', '1' * 33):\n"
          "    try:\n        pin.create_first(bad)\n    except pin.PinError: pass\n    else: raise SystemExit(bad)")
    assert not pin_file(sb).exists()


# ------------------------------------------------------------------ setup_code
def test_code_is_hashed_private_single_use(sb):
    code = new_code(sb)
    assert len(code) == 8 and code.isdigit()
    text = code_file(sb).read_text()
    assert code not in text and code_file(sb).stat().st_mode & 0o777 == 0o600
    spaced = f"{code[:4]} {code[4:]}"
    sb.py("from agentloadout import pin, setup_code\n"
          f"with pin._threads: setup_code.consume_locked({spaced!r})\n"
          "assert setup_code.state() == 'none'\n"
          "try:\n"
          f"    setup_code.consume_locked({code!r})\n"
          "except setup_code.CodeMissing: pass\nelse: raise SystemExit('reused')")


def test_code_locks_after_five_wrong_even_for_the_right_code(sb):
    code = new_code(sb)
    wrong = "00000000" if code != "00000000" else "11111111"
    sb.py("from agentloadout import setup_code\n"
          "for left in (4, 3, 2, 1):\n"
          "    try:\n"
          f"        setup_code.consume_locked({wrong!r})\n"
          "    except setup_code.WrongCode as e: assert e.left == left\n"
          "try:\n"
          f"    setup_code.consume_locked({wrong!r})\n"
          "except setup_code.CodeLocked: pass\nelse: raise SystemExit(1)\n"
          "try:\n"
          f"    setup_code.consume_locked({code!r})\n"
          "except setup_code.CodeLocked: pass\nelse: raise SystemExit(2)\n"
          "assert setup_code.state() == 'locked'")


def test_code_expires_and_is_refused_once_a_pin_exists(sb):
    code = new_code(sb)
    rec = json.loads(code_file(sb).read_text())
    rec["expires_at"] = time.time() - 1
    code_file(sb).write_text(json.dumps(rec))
    sb.py("from agentloadout import setup_code\nassert setup_code.state() == 'expired'\n"
          f"try:\n    setup_code.consume_locked({code!r})\n"
          "except setup_code.CodeExpired: pass\nelse: raise SystemExit(1)")
    sb.set_pin(PIN)
    sb.py("from agentloadout import pin, setup_code\n"
          "try:\n    setup_code.new()\nexcept pin.PinAlreadySet: pass\nelse: raise SystemExit(1)")


# ------------------------------------------------------------------ peerproc
def test_peerproc_finds_the_requesting_process_and_its_markers(tmp_path):
    from agentloadout import peerproc
    if not peerproc.supported():
        pytest.skip("Linux /proc only")
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    child = subprocess.Popen([sys.executable, "-c",
                              "import socket, sys, time\n"
                              f"s = socket.create_connection(('127.0.0.1', {port}))\n"
                              "print(s.getsockname()[1], flush=True)\ntime.sleep(30)"],
                             env={**os.environ, "AI_AGENT": "1"}, stdout=subprocess.PIPE, text=True)
    try:
        conn, _ = srv.accept()
        cport = int(child.stdout.readline())
        inode = peerproc.socket_inode(cport, port)
        assert inode and child.pid in peerproc.pids_with_socket(inode)
        assert peerproc.verdict(cport, port) == "agent"
        assert peerproc.verdict(1, port) == "unknown"  # no such connection: fail closed
        conn.close()
    finally:
        child.kill()
        child.wait()
        srv.close()


def test_peerproc_chain_verdict():
    from agentloadout import peerproc
    envs = {10: {}, 9: {}, 8: {"CLAUDECODE": "1"}}
    parents = {10: 9, 9: 8, 8: 1}
    assert peerproc.chain_verdict(10, envs.get, parents.get) == "agent"  # a marker on an ancestor
    envs[8] = {}
    assert peerproc.chain_verdict(10, envs.get, parents.get) == "ok"
    assert peerproc.chain_verdict(10, lambda pid: None, parents.get) == "unknown"  # requester unreadable


# ------------------------------------------------------------------ web wizard: happy path
def test_wizard_creates_the_pin_once_and_leaks_nothing(sb, wiz):
    st = state(wiz)["json"]
    assert st["available"] and st["code"] == "none" and st["pin_min"] == 8 and st["pin_max"] == 32
    code = new_code(sb)
    assert state(wiz)["json"]["code"] == "active"
    r = code_step(wiz, f"{code[:4]} {code[4:]}")
    assert r["status"] == 200 and code not in r["text"] and not code_file(sb).exists()
    session = r["json"]["session"]
    r = pin_step(wiz, session)
    assert r["status"] == 201 and r["json"]["ok"] and r["json"]["set_by"] == "web-wizard", r["json"]
    assert PIN not in r["text"]
    sb.py(f"from agentloadout import pin\nassert pin.verify({PIN!r})")
    after = state(wiz)["json"]
    assert not after["available"] and after["reason"] == "pin_set" and "page_token" not in after
    again = pin_step(wiz, session, tok="x")
    assert again["status"] == 409 and again["json"]["reason"] == "pin_set"
    log = wiz.output()
    assert PIN not in log and code not in log and session not in log
    assert "sudah dibuat lewat wizard web" in sb.cli("doctor").stdout


# ------------------------------------------------------------------ web wizard: every gate refuses
@pytest.mark.parametrize("name,host,headers", [
    ("localhost host", "localhost:{port}", None),
    ("x-forwarded-for", None, {"X-Forwarded-For": "1.2.3.4"}),
    ("forwarded", None, {"Forwarded": "for=1.2.3.4"}),
    ("tailscale funnel", None, {"Tailscale-Funnel-Request": "?1"}),
    ("tailscale user", None, {"Tailscale-User-Login": "x@example.com"}),
])
def test_wizard_refuses_anything_not_pure_local(sb, wiz, name, host, headers):
    session = open_session(sb, wiz)
    code = new_code(sb)
    h = {**page(wiz), **(headers or {})}
    hst = host.format(port=wiz.port) if host else None
    st = state(wiz, headers=h, host=hst)
    # the general gate (login for non-local requests) may refuse first; either way no wizard, no token
    assert "page_token" not in st["text"], name
    assert st["status"] != 200 or (not st["json"]["available"] and st["json"]["reason"] == "not_local"), name
    for r in (code_step(wiz, code, headers=h, host=hst, tok="x"), pin_step(wiz, session, headers=h, host=hst, tok="x")):
        assert r["status"] in (401, 403), name
        assert r["status"] != 403 or (r["json"] or {}).get("reason", "not_local") == "not_local", name
    assert not pin_file(sb).exists() and json.loads(code_file(sb).read_text())["fails"] == 0


@pytest.mark.parametrize("drop,change", [
    ("Origin", None), ("Sec-Fetch-Site", None), ("X-Agentloadout", None),
    (None, {"Origin": "http://localhost:{port}"}), (None, {"Origin": "http://evil.example"}),
    (None, {"Sec-Fetch-Site": "cross-site"}), (None, {"Sec-Fetch-Site": "none"}),
])
def test_wizard_refuses_requests_not_from_its_own_page(sb, wiz, drop, change):
    session = open_session(sb, wiz)
    code = new_code(sb)
    h = page(wiz)
    if drop:
        h.pop(drop)
    for k, v in (change or {}).items():
        h[k] = v.format(port=wiz.port)
    for path, extra in (("/api/setup/code", {"code": code}), ("/api/setup/pin", {"session": session, "pin": PIN})):
        body = {"page_token": token(wiz), **extra}
        if drop == "X-Agentloadout":  # UI.request adds it to every body: send the bytes ourselves
            import http.client
            c = http.client.HTTPConnection("127.0.0.1", wiz.port, timeout=30)
            c.request("POST", path, body=json.dumps(body), headers={**h, "Content-Type": "application/json"})
            resp = c.getresponse()
            status, reason = resp.status, json.loads(resp.read())["reason"]
            c.close()
        else:
            r = wiz.request("POST", path, headers=h, body=body)
            status, reason = r["status"], r["json"]["reason"]
        assert (status, reason) == (403, "expired"), path
    assert not pin_file(sb).exists() and json.loads(code_file(sb).read_text())["fails"] == 0


def test_wizard_needs_a_fresh_page_token(sb, wiz):
    code = new_code(sb)
    for tok in ("", "made-up", 0):
        r = code_step(wiz, code, tok=tok)
        assert r["status"] == 403 and r["json"]["reason"] == "expired"
    tok = token(wiz)
    r = code_step(wiz, "00000000" if code != "00000000" else "11111111", tok=tok)
    assert r["json"]["reason"] == "code_wrong"
    r = code_step(wiz, code, tok=tok)  # the same page token twice
    assert r["status"] == 403 and r["json"]["reason"] == "expired"
    assert json.loads(code_file(sb).read_text())["fails"] == 1


def test_wizard_code_step_refuses_missing_wrong_expired_and_locked_codes(sb, wiz):
    r = code_step(wiz, "12345678")
    assert r["status"] == 403 and r["json"]["reason"] == "code_gone"
    code = new_code(sb)
    wrong = "00000000" if code != "00000000" else "11111111"
    for bad in ("", "abcd-efgh"):  # format errors are not tries (N11); 10 POSTs a minute are allowed
        r = code_step(wiz, bad)
        assert r["status"] == 400 and r["json"]["reason"] == "code_format" and "page_token" in r["json"]
    assert json.loads(code_file(sb).read_text())["fails"] == 0
    r = code_step(wiz, wrong)
    assert r["status"] == 403 and r["json"]["reason"] == "code_wrong" and r["json"]["left"] == 4
    assert "page_token" in r["json"]  # still allowed: the next try gets a fresh token
    for _ in range(3):
        assert code_step(wiz, wrong)["json"]["reason"] == "code_wrong"
    r = code_step(wiz, wrong)
    assert r["status"] == 429 and r["json"]["reason"] == "code_locked"
    r = code_step(wiz, code)
    assert r["status"] == 429 and r["json"]["reason"] == "code_locked"
    assert state(wiz)["json"]["code"] == "locked" and not pin_file(sb).exists()


def test_wizard_expired_or_used_codes_get_one_answer(sb):
    sb.catalog()
    wiz = sb.ui(boot=OK_BOOT)
    code = new_code(sb)
    rec = json.loads(code_file(sb).read_text())
    rec["expires_at"] = time.time() - 1
    code_file(sb).write_text(json.dumps(rec))
    expired = code_step(wiz, code)
    code = new_code(sb)
    assert code_step(wiz, code)["status"] == 200
    used = code_step(wiz, code)
    for r in (expired, used):
        assert r["status"] == 403 and r["json"]["reason"] == "code_gone"
    assert expired["json"]["error"] == used["json"]["error"]


def test_wizard_pin_step_needs_a_live_session_and_bad_pins_keep_it(sb, wiz):
    for bad in ("", "made-up", None):
        r = pin_step(wiz, bad)
        assert r["status"] == 403 and r["json"]["reason"] == "session_expired"
    session = open_session(sb, wiz)
    r = pin_step(wiz, session, pin_value="1234")
    assert r["status"] == 400 and r["json"]["reason"] == "pin_format"
    r = pin_step(wiz, session, confirm="13572468")
    assert r["status"] == 400 and r["json"]["reason"] == "pin_mismatch"
    assert pin_step(wiz, session)["status"] == 201  # the session survived both mistakes


def test_wizard_session_ends_with_the_code(sb):
    """A session lives only until its code would have expired."""
    sb.catalog()
    wiz = sb.ui(boot=OK_BOOT)
    code = new_code(sb)
    rec = json.loads(code_file(sb).read_text())
    rec["expires_at"] = time.time() + 2
    code_file(sb).write_text(json.dumps(rec))
    r = code_step(wiz, code)
    assert r["status"] == 200
    time.sleep(2.5)
    r = pin_step(wiz, r["json"]["session"])
    assert r["status"] == 403 and r["json"]["reason"] == "session_expired" and not pin_file(sb).exists()


def test_wizard_refuses_when_a_pin_exists(sb, wiz):
    session = open_session(sb, wiz)
    code = new_code(sb)
    sb.set_pin("13572468")
    st = state(wiz)["json"]
    assert not st["available"] and st["reason"] == "pin_set"
    for r in (code_step(wiz, code, tok="x"), pin_step(wiz, session, tok="x")):
        assert r["status"] == 409 and r["json"]["reason"] == "pin_set"
    sb.py("from agentloadout import pin\nassert pin.verify('13572468')")


def _at_once(*calls):
    out = [None] * len(calls)

    def go(i):
        out[i] = calls[i]()
    ts = [threading.Thread(target=go, args=(i,)) for i in range(len(calls))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    return out


def test_two_posts_at_once_only_one_wins(sb, wiz):
    code = new_code(sb)
    toks = [token(wiz), token(wiz)]
    out = _at_once(lambda: code_step(wiz, code, tok=toks[0]), lambda: code_step(wiz, code, tok=toks[1]))
    assert sorted(r["status"] for r in out) == [200, 403], [r["json"] for r in out]
    session = next(r for r in out if r["status"] == 200)["json"]["session"]
    pins = ["11112222", "33334444"]
    toks = [token(wiz), token(wiz)]
    out = _at_once(lambda: pin_step(wiz, session, pin_value=pins[0], tok=toks[0]),
                   lambda: pin_step(wiz, session, pin_value=pins[1], tok=toks[1]))
    statuses = [r["status"] for r in out]
    assert statuses.count(201) == 1, [r["json"] for r in out]
    loser = next(r for r in out if r["status"] != 201)
    assert loser["json"]["reason"] in ("pin_set", "session_expired")
    sb.py(f"from agentloadout import pin\nassert pin.verify({pins[statuses.index(201)]!r})")


def test_wizard_rate_limit(sb, wiz):
    new_code(sb)
    seen = [code_step(wiz, "123")["status"] for _ in range(11)]
    assert seen[:10] == [400] * 10 and seen[10] == 429


@pytest.mark.parametrize("boot,reason", [
    ("import agentloadout.peerproc as p\np.verdict = lambda *a: 'agent'", "agent"),
    ("import agentloadout.peerproc as p\np.verdict = lambda *a: 'unknown'", "agent"),
    ("import agentloadout.peerproc as p\np.supported = lambda: False", "unsupported"),
])
def test_wizard_refuses_agents_unknown_requesters_and_other_systems(sb, boot, reason):
    sb.catalog()
    ui = sb.ui(boot=boot)
    code = new_code(sb) if reason != "unsupported" else "12345678"
    st = state(ui)["json"]
    assert not st["available"] and st["reason"] == reason and "page_token" not in st
    for r in (code_step(ui, code, tok="x"), pin_step(ui, "x", tok="x")):
        assert r["status"] == 403 and r["json"]["reason"] == reason and not pin_file(sb).exists()


# ------------------------------------------------------------------ agentloadout pin-code
def test_pin_code_prints_only_to_a_human_terminal(sb):
    r = sb.cli("pin-code")  # captured stdout: a pipe, like a log
    assert r.returncode == 1 and "terminal interaktif" in r.stderr and not code_file(sb).exists()
    rc, out = sb.pty("pin-code", extra_env={"AI_AGENT": "1"})
    assert rc == 1 and "AI_AGENT" in out and not code_file(sb).exists()
    rc, out = sb.pty("pin-code")
    assert rc == 0 and "Kode penyiapan PIN: " in out, out
    shown = out.split("Kode penyiapan PIN: ")[1][:9].replace(" ", "")
    assert shown.isdigit() and shown not in code_file(sb).read_text()
    assert f"http://127.0.0.1:{sb.port}" in out and "Berlaku sampai " in out and "agentloadout ui (biarkan terbuka)" in out
    assert "Jangan berikan kode ini ke agen AI atau tempel ke chat." in out
    sb.set_pin(PIN)
    rc, out = sb.pty("pin-code")
    assert rc == 1 and "PIN sudah dibuat, kode tidak diperlukan." in out and "set-pin --reset" in out


# a parent process with an agent marker that starts the CLI with the marker removed, as
# `env -u CLAUDECODE script -qc "agentloadout pin-code" /dev/null` does (review W1)
CLEAN_CHILD = ("import os, subprocess, sys\n"
               "env = {k: v for k, v in os.environ.items() if k != 'CLAUDECODE'}\n"
               "sys.exit(subprocess.call([sys.executable, '-m', 'agentloadout.cli', *sys.argv[1:]], env=env))")


@pytest.mark.parametrize("cmd", ["pin-code", "set-pin"])
def test_marker_on_a_parent_process_is_refused(sb, cmd):
    from agentloadout import peerproc
    if not peerproc.supported():
        pytest.skip("Linux /proc only")
    rc, out = sb.pty("-c", CLEAN_CHILD, cmd, exe=sys.executable, extra_env={"CLAUDECODE": "1"})
    assert rc in (1, 2) and "penanda agen ada di proses induknya" in out, out
    assert "Kode penyiapan PIN" not in out and "PIN baru" not in out
    assert not code_file(sb).exists() and not pin_file(sb).exists()
    rc, out = sb.pty("-c", CLEAN_CHILD, "pin-code", exe=sys.executable)  # same chain, no marker: works
    assert rc == 0 and "Kode penyiapan PIN: " in out, out


def test_unreadable_parent_chain_is_refused(sb):
    r = sb.py("import sys\nfrom agentloadout import cli, peerproc\n"
              "if not peerproc.supported(): sys.exit(0)\n"
              "peerproc.chain_verdict = lambda pid: 'unknown'\n"
              "print(cli._code_refusal())\nprint(cli._human_terminal('set-pin'))")
    if r.stdout:
        assert "tidak bisa diperiksa" in r.stdout and r.stdout.split()[-1] == "2"
        assert "set-pin ditolak: asal perintah ini tidak bisa diperiksa" in r.stderr


def test_code_lines_warn_against_chat_and_agents():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    warn = "Jangan berikan kode ini ke agen AI atau tempel ke chat."
    assert warn in (root / "src/agentloadout/cli.py").read_text() and warn in (root / "install.sh").read_text()
    # QA Q-B: nothing starts the web for the user, so the address comes with "start it first", never "web down?"
    start = "Jalankan dulu: agentloadout ui (biarkan terbuka)"
    for f in ("src/agentloadout/cli.py", "install.sh"):
        text = (root / f).read_text()
        assert start in text and "Web mati?" not in text and "Web belum berjalan?" not in text
    from agentloadout import mcp_server
    assert "Never ask the user in chat for the one-time code" in mcp_server.INSTRUCTIONS
    skill = (root / "src/agentloadout/skill/agentloadout/SKILL.md").read_text()
    assert "ask the user in chat for the one-time code from their terminal (`agentloadout pin-code`" in skill


def test_create_first_leaves_no_temp_file(sb):
    sb.py("from agentloadout import pin\npin.create_first('24681357')\n"
          "try:\n    pin.create_first('99999999')\nexcept pin.PinAlreadySet: pass\nelse: raise SystemExit(1)")
    assert [p.name for p in sb.al.iterdir() if p.name.endswith(".tmp")] == []
    assert pin_file(sb).stat().st_mode & 0o777 == 0o600



FAIL_LINK = ("import errno, os\n"
             "def _no_link(*a, **k): raise OSError(errno.EPERM, 'Operation not permitted')\n"
             "os.link = _no_link")
# a full disk while the temporary file is synced: only pin.py's view of `os` changes
FAIL_SYNC = ("import errno, os, types\nfrom agentloadout import pin\n"
             "def _full(*a, **k): raise OSError(errno.ENOSPC, 'No space left on device')\n"
             "pin.os = types.SimpleNamespace(**{**vars(os), 'fsync': _full})")


@pytest.mark.parametrize("fail", [FAIL_LINK, FAIL_SYNC], ids=["link", "fsync"])
def test_a_failed_write_is_a_clear_message_not_a_500(sb, fail):
    """S3 (review seq 1392) + Adit S1: no hard links, a read-only or a full disk is a 507, not a 500."""
    sb.catalog()
    ui = sb.ui(boot=OK_BOOT + "\n" + fail)
    r = pin_step(ui, open_session(sb, ui))
    assert r["status"] == 507 and r["json"]["reason"] == "pin_write", r
    assert "agentloadout set-pin" in r["json"]["error"] and PIN not in r["text"]
    assert not pin_file(sb).exists()
    assert [p.name for p in sb.al.iterdir() if p.name.endswith(".tmp")] == []


def test_setup_js_review_details():
    """S4: server numbers are cast before they reach the page; S3: the write failure is shown as text."""
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "src/agentloadout/web/static/setup.js").read_text()
    assert "S.min = Number(r.data.pin_min)" in js and "S.max = Number(r.data.pin_max)" in js
    assert '(why === "rate" || why === "pin_write") && r.data.error) { setAlert(A.text(r.data.error))' in js
    blocked = js[js.index('if (reason === "unsupported")'):]
    assert blocked.count('href="/katalog">Buka katalog') == 2 and 'href="/">Buka katalog' not in blocked

# ------------------------------------------------------------------ the wizard page (frontend)
def test_root_serves_the_wizard_only_on_first_local_run(sb, wiz):
    first = wiz.request("GET", "/")
    assert first["status"] == 200 and 'src="/setup.js"' in first["text"]
    moved = wiz.request("GET", "/", host=f"localhost:{wiz.port}")
    assert moved["status"] == 303 and moved["headers"]["location"] == f"http://127.0.0.1:{wiz.port}/"
    assert 'src="/setup.js"' in wiz.request("GET", "/setup")["text"]
    # S2: "Buka katalog" of the blocked screens goes to /katalog, which is the catalog even before a PIN exists
    cat = wiz.request("GET", "/katalog")
    assert cat["status"] == 200 and 'src="app.js"' in cat["text"] and "setup.js" not in cat["text"]
    for name in ("setup.js", "setup.css"):
        assert wiz.request("GET", f"/{name}")["status"] == 200
    sb.set_pin("13572468")
    after = wiz.request("GET", "/")
    assert after["status"] == 200 and "setup.js" not in after["text"] and "app.js" in after["text"]
    assert 'src="/setup.js"' in wiz.request("GET", "/setup")["text"]  # shows "PIN sudah dibuat" from the API


def test_wizard_page_keeps_secrets_out_of_storage_and_screen():
    from pathlib import Path
    js = (Path(__file__).resolve().parents[1] / "src/agentloadout/web/static/setup.js").read_text()
    for bad in ("localStorage", "sessionStorage", "history.", "location.hash", "location.search", "console.",
                "last4", "Tampilkan", "tampilkan PIN", "document.cookie"):
        assert bad not in js, bad
    assert all(ord(c) < 0x2000 or c in "·" for c in js), "no emoji or unusual symbols"
    assert 'type="password"' in js and "autocomplete=\"new-password\"" in js


def test_wizard_review_fixes_are_in_place():
    """Dinda's UI review: readable muted text, Salin in ink, no outline on headings, K8 and fixed blocked texts."""
    import re
    from pathlib import Path
    static = Path(__file__).resolve().parents[1] / "src/agentloadout/web/static"
    css, js = (static / "setup.css").read_text(), (static / "setup.js").read_text()
    assert "--wz-muted: color-mix(in srgb, var(--muted) 60%, var(--ink2))" in css
    assert [r.split("{")[0].strip() for r in re.findall(r"[^}]*color: var\(--muted\)[^}]*}", css)] == \
        [".field input::placeholder"]  # every other muted text uses --wz-muted
    assert re.search(r"\.cmd button \{[^}]*color: var\(--ink\)", css)
    assert ".wz h2:focus-visible { outline: none; }" in css
    assert "Mulai lagi dari langkah 1" in js and "el.hidden = true" in js
    assert "Penyiapan lewat browser belum tersedia di sistem ini." in js
    assert "tidak bisa dipastikan sebagai browser Anda" in js and "esc(message" not in js
