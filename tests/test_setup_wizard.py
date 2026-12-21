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


def post(ui, code, pin_value=PIN, headers=None, host=None, tok=None, **extra):
    body = {"page_token": tok if tok is not None else token(ui), "code": code, "pin": pin_value,
            "confirm": pin_value, **extra}
    return ui.request("POST", "/api/setup/pin", headers=page(ui) if headers is None else headers, body=body, host=host)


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
    r = post(wiz, f"{code[:4]} {code[4:]}")
    assert r["status"] == 201 and r["json"]["ok"] and r["json"]["set_by"] == "web-wizard", r["json"]
    assert PIN not in r["text"] and code not in r["text"]
    assert not code_file(sb).exists()
    sb.py(f"from agentloadout import pin\nassert pin.verify({PIN!r})")
    after = state(wiz)["json"]
    assert not after["available"] and after["reason"] == "pin_set" and "page_token" not in after
    again = post(wiz, code, tok="x")
    assert again["status"] == 409 and again["json"]["reason"] == "pin_set"
    log = wiz.output()
    assert PIN not in log and code not in log
    out = sb.cli("doctor").stdout
    assert "sudah dibuat lewat wizard web" in out


# ------------------------------------------------------------------ web wizard: every gate refuses
@pytest.mark.parametrize("name,host,headers", [
    ("localhost host", "localhost:{port}", None),
    ("x-forwarded-for", None, {"X-Forwarded-For": "1.2.3.4"}),
    ("forwarded", None, {"Forwarded": "for=1.2.3.4"}),
    ("tailscale funnel", None, {"Tailscale-Funnel-Request": "?1"}),
    ("tailscale user", None, {"Tailscale-User-Login": "x@example.com"}),
])
def test_wizard_refuses_anything_not_pure_local(sb, wiz, name, host, headers):
    code = new_code(sb)
    h = {**page(wiz), **(headers or {})}
    hst = host.format(port=wiz.port) if host else None
    st = state(wiz, headers=h, host=hst)
    # the general gate (login for non-local requests) may refuse first; either way no wizard, no token
    assert "page_token" not in st["text"], name
    assert st["status"] != 200 or (not st["json"]["available"] and st["json"]["reason"] == "not_local"), name
    r = post(wiz, code, headers=h, host=hst, tok="x")
    assert r["status"] in (401, 403) and r["status"] != 201, name
    assert r["status"] != 403 or (r["json"] or {}).get("reason", "not_local") == "not_local", name
    assert not pin_file(sb).exists() and json.loads(code_file(sb).read_text())["fails"] == 0


@pytest.mark.parametrize("drop,change", [
    ("Origin", None), ("Sec-Fetch-Site", None), ("X-Agentloadout", None),
    (None, {"Origin": "http://localhost:{port}"}), (None, {"Origin": "http://evil.example"}),
    (None, {"Sec-Fetch-Site": "cross-site"}), (None, {"Sec-Fetch-Site": "none"}),
])
def test_wizard_refuses_requests_not_from_its_own_page(sb, wiz, drop, change):
    code = new_code(sb)
    h = page(wiz)
    if drop:
        h.pop(drop)
    for k, v in (change or {}).items():
        h[k] = v.format(port=wiz.port)
    body = {"page_token": token(wiz), "code": code, "pin": PIN, "confirm": PIN}
    if drop == "X-Agentloadout":  # UI.request adds it to every body: send the bytes ourselves
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", wiz.port, timeout=30)
        c.request("POST", "/api/setup/pin", body=json.dumps(body), headers={**h, "Content-Type": "application/json"})
        resp = c.getresponse()
        status, reason = resp.status, json.loads(resp.read())["reason"]
        c.close()
    else:
        r = wiz.request("POST", "/api/setup/pin", headers=h, body=body)
        status, reason = r["status"], r["json"]["reason"]
    assert (status, reason) == (403, "expired")
    assert not pin_file(sb).exists() and json.loads(code_file(sb).read_text())["fails"] == 0


def test_wizard_needs_a_fresh_page_token(sb, wiz):
    code = new_code(sb)
    for tok in ("", "made-up", None):
        r = post(wiz, code, tok=tok if tok is not None else 0)
        assert r["status"] == 403 and r["json"]["reason"] == "expired"
    tok = token(wiz)
    r = post(wiz, "00000000" if code != "00000000" else "11111111", tok=tok)
    assert r["json"]["reason"] == "code_wrong"
    r = post(wiz, code, tok=tok)  # the same page token twice
    assert r["status"] == 403 and r["json"]["reason"] == "expired"
    assert not pin_file(sb).exists()


def test_wizard_refuses_missing_wrong_expired_and_locked_codes(sb, wiz):
    r = post(wiz, "12345678")
    assert r["status"] == 403 and r["json"]["reason"] == "code_missing"
    code = new_code(sb)
    wrong = "00000000" if code != "00000000" else "11111111"
    r = post(wiz, "")
    assert r["status"] == 403 and r["json"]["reason"] == "code_wrong" and r["json"]["left"] == 4
    assert "page_token" in r["json"]  # still allowed: the next try gets a fresh token
    for _ in range(3):
        assert post(wiz, wrong)["json"]["reason"] == "code_wrong"
    r = post(wiz, wrong)
    assert r["status"] == 429 and r["json"]["reason"] == "code_locked"
    r = post(wiz, code)
    assert r["status"] == 429 and r["json"]["reason"] == "code_locked"
    assert state(wiz)["json"]["code"] == "locked" and not pin_file(sb).exists()


def test_wizard_refuses_an_expired_code_and_bad_pins_do_not_use_it(sb):
    sb.catalog()
    wiz = sb.ui(boot=OK_BOOT)
    code = new_code(sb)
    r = post(wiz, code, pin_value="1234")
    assert r["status"] == 400 and r["json"]["reason"] == "pin_format"
    r = post(wiz, code, confirm="13572468")
    assert r["status"] == 400 and r["json"]["reason"] == "pin_mismatch"
    assert json.loads(code_file(sb).read_text())["fails"] == 0  # not a code try
    rec = json.loads(code_file(sb).read_text())
    rec["expires_at"] = time.time() - 1
    code_file(sb).write_text(json.dumps(rec))
    r = post(wiz, code)
    assert r["status"] == 403 and r["json"]["reason"] == "code_expired" and not pin_file(sb).exists()


def test_wizard_refuses_when_a_pin_exists(sb, wiz):
    code = new_code(sb)
    sb.set_pin("13572468")
    st = state(wiz)["json"]
    assert not st["available"] and st["reason"] == "pin_set"
    r = post(wiz, code, tok="x")
    assert r["status"] == 409 and r["json"]["reason"] == "pin_set"
    sb.py("from agentloadout import pin\nassert pin.verify('13572468')")


def test_two_posts_at_once_only_one_wins(sb, wiz):
    code = new_code(sb)
    toks = [token(wiz), token(wiz)]
    pins = ["11112222", "33334444"]
    out = [None, None]

    def go(i):
        out[i] = post(wiz, code, pin_value=pins[i], tok=toks[i])
    ts = [threading.Thread(target=go, args=(i,)) for i in (0, 1)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    statuses = sorted(r["status"] for r in out)
    assert statuses.count(201) == 1, [r["json"] for r in out]
    loser = next(r for r in out if r["status"] != 201)
    assert loser["json"]["reason"] in ("pin_set", "code_missing")
    winner = pins[[r["status"] for r in out].index(201)]
    sb.py(f"from agentloadout import pin\nassert pin.verify({winner!r})")


def test_wizard_rate_limit(sb, wiz):
    new_code(sb)
    seen = [post(wiz, "1234-5678", pin_value="1")["status"] for _ in range(11)]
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
    r = post(ui, code, tok="x")
    assert r["status"] == 403 and r["json"]["reason"] == reason and not pin_file(sb).exists()


# ------------------------------------------------------------------ agentloadout pin-code
def test_pin_code_prints_only_to_a_human_terminal(sb):
    r = sb.cli("pin-code")  # captured stdout: a pipe, like a log
    assert r.returncode == 2 and "terminal" in r.stderr and not code_file(sb).exists()
    rc, out = sb.pty("pin-code", extra_env={"AI_AGENT": "1"})
    assert rc == 2 and "AI_AGENT" in out and not code_file(sb).exists()
    rc, out = sb.pty("pin-code")
    assert rc == 0 and "Kode untuk membuat PIN di web: " in out, out
    shown = out.split("Kode untuk membuat PIN di web: ")[1][:9].replace(" ", "")
    assert shown.isdigit() and shown not in code_file(sb).read_text()
    assert f"http://127.0.0.1:{sb.port}" in out
    sb.set_pin(PIN)
    rc, out = sb.pty("pin-code")
    assert rc == 1 and "set-pin --reset" in out
