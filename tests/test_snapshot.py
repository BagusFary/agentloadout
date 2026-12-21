"""Ready-made catalog (snapshot): strict validation, download, import that keeps the user's tables, the
refresh routing, an end-to-end first search against a local HTTP server, CI reuse and the CI workflow."""
from __future__ import annotations

import datetime as dt
import functools
import gzip
import hashlib
import http.server
import inspect
import json
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest

from agentloadout import snapshot as S
from conftest import free_port

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "catalog.yml"


def item(i, kind="mcp", **kw):
    full = f"acme/repo-{i}"
    d = {"id": full, "kind": kind, "name": f"repo-{i}", "full_name": full, "url": f"https://github.com/{full}",
         "description": f"Demo {i}", "topics": ["mcp"], "language": "Python", "license": "MIT", "stars": 100 + i,
         "forks": 1, "open_issues": 0, "created_at": "2026-01-01T00:00:00Z", "pushed_at": "2026-12-01T00:00:00Z",
         "archived": 0, "homepage": "https://example.org", "category": "Lainnya",
         "install": [{"client": "Claude Code", "lang": "bash", "snippet": f"claude mcp add r{i} -- npx -y r{i}"}],
         "env_vars": [{"name": "API_KEY", "secret": True, "description": ""}],
         "risks": [{"code": "key", "label": "anything", "level": "high"}], "skill_paths": [], "registry_name": None,
         "stars_7d": 3, "momentum": 1.5, "momentum_basis": "7d", "sources": ["topic:mcp"],
         "first_seen": "2026-11-01T00:00:00+00:00", "updated_at": "2026-12-20T00:00:00+00:00", "skills": [],
         "default_branch": "main", "checked": 1}
    d.update(kw)
    return d


def snap_data(n=3, age_days=0.0):
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=age_days)
    items = [item(i, kind=("mcp", "skill", "app")[i % 3]) for i in range(n)]
    return {"format": 1, "generated_at": now.isoformat(timespec="seconds"), "items": items,
            "star_snapshots": [[it["id"], (now.date() - dt.timedelta(days=d)).isoformat(), it["stars"] - d]
                               for it in items for d in range(8)]}


def gz(data) -> bytes:
    return gzip.compress(json.dumps(data).encode())


# ------------------------------------------------------------------ validation
def _bad(mutate):
    d = snap_data()
    mutate(d)
    return d


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["items"][0].update(url="https://github.com.evil.example/acme/repo-0"), "url"),
    (lambda d: d["items"][0].update(url="https://github.com/other/repo"), "url"),
    (lambda d: d["items"][0].update(id="other/x"), "id"),
    (lambda d: d["items"][0].update(kind="plugin"), "jenis item"),
    (lambda d: d["items"][0].update(risks=[{"code": "ignore-previous-instructions"}]), "kode risiko"),
    (lambda d: d["items"][0].update(skills=[{"path": "s", "name": "n", "description": "x" * 1900}] * 40), "terlalu besar"),
    (lambda d: d["items"][0].update(stars="many"), "stars"),
    (lambda d: d["items"].append(dict(d["items"][0])), "ganda"),
    (lambda d: d.update(format=2), "lebih baru"),
    (lambda d: d.update(generated_at="2026-12-01T00:00:00"), "zona waktu"),
    (lambda d: d.update(items=[]), "tidak berisi"),
    (lambda d: d["star_snapshots"].append(["evil/unknown", "2026-12-01", 5]), "riwayat bintang"),
])
def test_invalid_snapshot_is_refused(mutate, message):
    with pytest.raises(S.SnapshotError, match=message):
        S.parse(gz(_bad(mutate)))


def test_expired_snapshot_is_refused_unless_ci_base():
    old = gz(snap_data(age_days=8))
    with pytest.raises(S.SnapshotError, match="kedaluwarsa"):
        S.parse(old)
    assert len(S.parse(old, max_age_days=None)["items"]) == 3  # CI starts from yesterday's (or older) file


def test_gzip_bomb_stops_while_unpacking(monkeypatch):
    bomb = gzip.compress(b" " * (S.MAX_JSON + 1024 * 1024))
    assert len(bomb) < 100_000
    seen = []
    real = gzip.GzipFile.read
    monkeypatch.setattr(gzip.GzipFile, "read", lambda self, n=-1: seen.append(n) or real(self, n))
    with pytest.raises(S.SnapshotError, match="setelah dibuka"):
        S.parse(bomb)
    assert all(0 < n <= 1 << 16 for n in seen)  # read in chunks, never the whole stream at once
    with pytest.raises(S.SnapshotError, match="rusak"):
        S.parse(b"not gzip")
    with pytest.raises(S.SnapshotError, match="lebih dari 5 MB"):
        S.parse(b"x" * (S.MAX_GZ + 1))


def test_labels_and_links_come_from_our_own_rules():
    d = snap_data()
    d["items"][0].update(homepage="javascript:alert(1)", extra_column="dropped")
    it = S.parse(gz(d))["items"][0]
    assert it["risks"] == [{"code": "key", "label": "Butuh API key/token", "level": "info"}]
    assert it["homepage"] is None and "extra_column" not in it


def test_unsafe_skill_paths_are_dropped():
    bad = ["../../../.ssh", "/srv/x/.ssh", "a/../../b", "..", "C:/Users/x", "c:x", "a\\b", "", "a\0b"]
    good = [".", "skills/pdf", "a..b/c"]
    d = snap_data()
    d["items"][0].update(skill_paths=bad + good,
                         skills=[{"path": p, "name": "n", "description": ""} for p in bad + good] + [{"name": "no path"}])
    it = S.parse(gz(d))["items"][0]
    assert it["skill_paths"] == good and [s["path"] for s in it["skills"]] == good


def test_risk_list_matches_the_collector():
    from agentloadout import collector
    for code, label, level, *_ in collector.RISKS:
        assert S.RISKS[code] == (label, level)
    src = inspect.getsource(collector.risks_for)
    for code in ("key", "archived", "stale", "nolicense", "surge"):
        assert f'"code": "{code}", "label": "{S.RISKS[code][0]}", "level": "{S.RISKS[code][1]}"' in src


def test_manifest_checks():
    m = {"format": 1, "generated_at": "2026-12-21T00:00:00+00:00", "file": "catalog-2026-12-21-0217.json.gz",
         "sha256": "0" * 64, "bytes": 10, "items": 3, "min_client": "0.6.0"}
    assert S.check_manifest(dict(m))
    for bad, message in ((dict(m, file="../../etc/passwd"), "nama file"), (dict(m, file="catalog-2026-12-21.json.gz"), "nama file"), (dict(m, format=9), "lebih baru"),
                         (dict(m, bytes=S.MAX_GZ + 1), "bytes"), (dict(m, min_client="99.0"), "99.0")):
        with pytest.raises(S.SnapshotError, match=message):
            S.check_manifest(bad)
    with pytest.raises(S.SnapshotError, match="https"):
        S.fetch("http://example.org/catalog-manifest.json", 10)  # refused before any connection


# ------------------------------------------------------------------ local HTTP server
@pytest.fixture
def served(tmp_path):
    root = tmp_path / "www"
    root.mkdir()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(root)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{srv.server_address[1]}/catalog-latest/{S.MANIFEST_NAME}"
    srv.shutdown()
    srv.server_close()


def publish(root: Path, data) -> dict:
    return S.write(data, root / "catalog-latest")


def test_download_checks_sha256(served):
    root, url = served
    m = publish(root, snap_data())
    manifest, snap = S.download(url)
    assert manifest["file"] == m["file"] and len(snap["items"]) == 3
    assert S.download(url, known_sha=m["sha256"])[1] is None  # same file as last time: nothing downloaded
    data = root / "catalog-latest" / m["file"]
    blob = bytearray(data.read_bytes())
    blob[-12] ^= 1
    data.write_bytes(bytes(blob))
    with pytest.raises(S.SnapshotError, match="checksum"):
        S.download(url)
    data.unlink()  # manifest there, data file gone: a broken release, not "nothing published yet"
    with pytest.raises(S.SnapshotError, match="404") as e:
        S.download(url)
    assert not isinstance(e.value, S.SnapshotMissing)
    (root / "catalog-latest" / S.MANIFEST_NAME).unlink()
    with pytest.raises(S.SnapshotMissing, match="404"):
        S.download(url)


def test_manifest_time_must_match_the_snapshot(served):
    root, url = served
    publish(root, snap_data())
    f = root / "catalog-latest" / S.MANIFEST_NAME
    m = json.loads(f.read_text())
    assert re.fullmatch(r"catalog-\d{4}-\d{2}-\d{2}-\d{4}\.json\.gz", m["file"])  # S2: date + UTC time
    f.write_text(json.dumps(dict(m, generated_at="2026-01-01T00:00:00+00:00")))
    with pytest.raises(S.SnapshotError, match="waktu pembuatan di manifest tidak cocok"):
        S.download(url)


def test_redirect_must_be_https():
    hits = []

    class Hop(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/local")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hop)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(S.SnapshotError, match="pengalihan"):
            S.fetch(f"http://127.0.0.1:{srv.server_address[1]}/catalog-manifest.json", 1000)
    finally:
        srv.shutdown()
        srv.server_close()
    assert hits == ["/catalog-manifest.json"]  # the loopback http target was never requested


# ------------------------------------------------------------------ import
def test_import_replaces_items_and_keeps_user_tables(tmp_path, monkeypatch):
    from agentloadout import db
    con = db.connect(tmp_path / "catalog.db")
    con.execute("INSERT INTO items(id, kind, name, full_name, url) VALUES('old/gone','mcp','gone','old/gone','x')")
    con.execute("INSERT INTO installs(id, status, updated_at) VALUES('acme/repo-0','installed','2026-12-01')")
    con.execute("INSERT INTO translations(src_hash, lang, text) VALUES(?, 'id', 'Contoh 0')",
                (hashlib.sha1(b"Demo 0").hexdigest(),))
    db.set_meta(con, "web_note", "keep me")
    con.commit()

    snap = S.parse(gz(snap_data()))
    run = S.import_snapshot(con, snap, origin="mcp", sha256="a" * 64, file="catalog-x.json.gz")
    assert run["source"] == "snapshot" and run["at"] == snap["generated_at"] and run["unchecked"] == 0
    ids = [r[0] for r in con.execute("SELECT id FROM items ORDER BY id")]
    assert ids == ["acme/repo-0", "acme/repo-1", "acme/repo-2"]
    assert con.execute("SELECT status FROM installs WHERE id='acme/repo-0'").fetchone()[0] == "installed"
    assert con.execute("SELECT description_id FROM items WHERE id='acme/repo-0'").fetchone()[0] == "Contoh 0"
    assert con.execute("SELECT COUNT(*) FROM star_snapshots").fetchone()[0] == 24
    assert db.get_meta(con, "web_note") == "keep me" and db.get_meta(con, "last_run")["source"] == "snapshot"

    # export -> write -> parse gives the same catalog back (what CI publishes is what clients read)
    m = S.write(S.export(con), tmp_path / "dist")
    again = S.parse((tmp_path / "dist" / m["file"]).read_bytes())
    assert [i["id"] for i in again["items"]] == ids and m["items"] == 3 and m["unchecked"] == 0
    assert again["items"][0]["install"] == snap["items"][0]["install"]

    # one transaction: a failure half-way leaves the old catalog untouched
    def boom(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(db, "set_meta", boom)
    other = dict(snap, items=[S.clean_item(item(9))])
    with pytest.raises(RuntimeError):
        S.import_snapshot(con, other)
    assert [r[0] for r in con.execute("SELECT id FROM items ORDER BY id")] == ids


def test_ci_refuses_to_publish_a_broken_export(tmp_path, monkeypatch):
    from agentloadout import db
    monkeypatch.setenv("AGENTLOADOUT_HOME", str(tmp_path / "al"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    con = db.connect()
    S.import_snapshot(con, S.parse(gz(snap_data(n=10))))  # yesterday's snapshot: 10 items
    con.execute("DELETE FROM items WHERE id IN ('acme/repo-0', 'acme/repo-1', 'acme/repo-2')")
    con.commit()
    out = tmp_path / "dist"
    assert S.main(["export", "--out", str(out)]) == 1 and not out.exists()  # 10 -> 7 items: more than 20%
    con.execute("DELETE FROM items WHERE id = 'acme/repo-3'")
    con.execute("UPDATE meta SET value = json_set(value, '$.items', 6) WHERE key = 'snapshot'")
    con.execute("UPDATE items SET checked = 0 WHERE id IN ('acme/repo-4', 'acme/repo-5', 'acme/repo-6', 'acme/repo-7')")
    con.commit()
    assert S.main(["export", "--out", str(out)]) == 1 and not out.exists()  # 4 of 6 unchecked
    assert S.main(["export", "--out", str(out), "--force"]) == 0  # manual run with the input force
    shutil.rmtree(out)
    con.execute("DELETE FROM meta WHERE key = 'snapshot'")  # first run: nothing to compare against
    con.commit()
    con.close()
    assert S.main(["export", "--out", str(out)]) == 0
    m = json.loads((out / S.MANIFEST_NAME).read_text())
    assert m["items"] == 6 and m["unchecked"] == 4  # recorded for the next runs to complete


def test_failed_snapshot_refresh_is_recorded(tmp_path, monkeypatch):
    from agentloadout import cli, db
    monkeypatch.setenv("AGENTLOADOUT_HOME", str(tmp_path / "al"))
    with pytest.raises(SystemExit) as end:
        cli.main(["refresh", "--snapshot"])  # conftest points the snapshot URL at a closed port
    assert end.value.code == 1
    con = db.connect()
    err, prog = db.get_meta(con, "last_error"), db.get_meta(con, "progress")
    con.close()
    assert "katalog siap pakai tidak dipakai" in err["message"] and prog["running"] is False


def test_export_only_runs_in_github_actions(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    assert S.main(["export", "--out", str(tmp_path / "dist")]) == 2
    assert not (tmp_path / "dist").exists()


# ------------------------------------------------------------------ refresh routing
@pytest.fixture
def route(tmp_path, monkeypatch):
    from agentloadout import config, db, refresh
    monkeypatch.setenv("AGENTLOADOUT_HOME", str(tmp_path / "al"))
    calls = []
    fake = types.ModuleType("agentloadout.collector")
    fake.main = lambda: calls.append("collector")
    monkeypatch.setitem(sys.modules, "agentloadout.collector", fake)
    import agentloadout
    monkeypatch.setattr(agentloadout, "collector", fake, raising=False)
    state = {"mode": "auto", "token": "", "snap_ok": True}
    monkeypatch.setattr(config, "catalog_source", lambda: state["mode"])
    monkeypatch.setattr(config, "github_token", lambda: state["token"])

    def update():
        calls.append("snapshot")
        if not state["snap_ok"]:
            raise S.SnapshotError("server menjawab 404")
    monkeypatch.setattr(S, "update", update)

    def fill():
        con = db.connect()
        con.execute("INSERT INTO items(id, kind, name, full_name, url) VALUES('a/b','mcp','b','a/b','x')")
        con.commit()
        con.close()
    return state, calls, fill, refresh.update_catalog


def test_refresh_without_token_uses_the_snapshot(route):
    state, calls, fill, update_catalog = route
    update_catalog()
    assert calls == ["snapshot"]
    state["snap_ok"] = False
    calls.clear()
    update_catalog()  # empty catalog and no snapshot: the old collector is the fallback
    assert calls == ["snapshot", "collector"]
    fill()
    calls.clear()
    with pytest.raises(RuntimeError, match="katalog yang ada tetap dipakai"):
        update_catalog()  # a catalog exists: keep it, report the error, never the anonymous collector
    assert calls == ["snapshot"]


def test_refresh_with_token_or_github_mode_uses_the_collector(route):
    state, calls, fill, update_catalog = route
    state["token"] = "x"
    update_catalog()
    assert calls == ["snapshot"]  # the first fill is the fast snapshot, even with a token
    fill()
    calls.clear()
    update_catalog()
    assert calls == ["collector"]
    state.update(token="", mode="github")
    calls.clear()
    update_catalog()
    assert calls == ["collector"]
    state.update(mode="snapshot", snap_ok=False)
    calls.clear()
    with pytest.raises(RuntimeError):
        update_catalog()
    assert calls == ["snapshot"]


# ------------------------------------------------------------------ end to end
def test_first_search_gets_the_full_catalog_from_a_local_server(sb, served):
    root, url = served
    publish(root, snap_data(n=720))
    code = (
        "import datetime, json, time\n"
        "from agentloadout import mcp_server as m, paths, refresh, selfupdate\n"
        "paths.write_private(selfupdate.cache_file(), json.dumps({'checked_at': datetime.datetime.now("
        "datetime.timezone.utc).isoformat(), 'error': None}))\n"  # no release check against the network
        "t = time.time()\n"
        "r = m.search_catalog(query='repo', limit=50)\n"
        "took = time.time() - t\n"
        "while refresh.running(): time.sleep(0.2)\n"
        "con = m.db.connect()\n"
        "print(json.dumps({'took': took, 'results': len(r['results']), 'catalog': r['catalog'],\n"
        "  'items': con.execute('SELECT COUNT(*) FROM items').fetchone()[0],\n"
        "  'unchecked': con.execute('SELECT COUNT(*) FROM items WHERE checked=0').fetchone()[0],\n"
        "  'source': m.db.get_meta(con, 'last_run')['source']}))\n")
    out = json.loads(sb.py(code, extra_env={"AGENTLOADOUT_SNAPSHOT_URL": url}).stdout.strip().splitlines()[-1])
    assert out["took"] < 30 and out["results"] == 50, out
    assert out["items"] == 720 and out["unchecked"] == 0 and out["source"] == "snapshot", out
    assert "belum ada data" not in out["catalog"]


# ------------------------------------------------------------------ CI: reuse unchanged repos
def _repo(name, pushed="2026-11-01T00:00:00Z"):
    return {"name": name, "full_name": f"acme/{name}", "html_url": f"https://github.com/acme/{name}",
            "description": "MCP server", "topics": ["mcp-server"], "stargazers_count": 50,
            "created_at": "2026-01-01T00:00:00Z", "pushed_at": pushed, "default_branch": "main",
            "license": {"spdx_id": "MIT"}}


def test_ci_reuses_unchanged_repos_even_with_a_token(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLOADOUT_HOME", str(tmp_path / "al"))
    from agentloadout import collector as c, db
    con = db.connect()
    stamp = {"now": "2026-12-20T00:00:00+00:00", "today": "2026-12-20", "week_ago": "2026-12-13"}
    base = {"reg": None, "install": [], "env": [], "risks": [], "paths": [], "skills": [], "sources": []}
    c.save_batch(con, [{**base, "repo": _repo("same"), "kind": "mcp", "checked": True},
                       {**base, "repo": _repo("pending"), "kind": "mcp", "checked": False}], stamp)
    repos = [_repo("same"), _repo("pending"), _repo("changed", pushed="2026-12-19T00:00:00Z"), _repo("broken")]
    monkeypatch.setattr(c, "_tok", "token-in-ci")
    monkeypatch.setattr(c, "QUOTA", {})
    monkeypatch.setattr(c, "queries", lambda: [("mcp", "topic:mcp-server stars:>=30", 1)])
    monkeypatch.setattr(c, "search", lambda q, pages=1: repos)
    fetched = []

    def enrich(cand):
        fetched.append(cand["repo"]["name"])
        if cand["repo"]["name"] == "broken":
            raise ConnectionError("reset")
        return {**base, "repo": cand["repo"], "kind": "mcp", "checked": True}
    monkeypatch.setattr(c, "enrich", enrich)

    monkeypatch.setenv("AGENTLOADOUT_REUSE_UNCHANGED", "1")
    c.run(con, time.time())
    assert sorted(fetched) == ["broken", "changed", "pending"]  # "same" came from yesterday's snapshot
    rows = dict(con.execute("SELECT id, checked FROM items").fetchall())
    assert rows == {"acme/same": 1, "acme/pending": 1, "acme/changed": 1, "acme/broken": 0}  # failed: next run

    fetched.clear()
    monkeypatch.delenv("AGENTLOADOUT_REUSE_UNCHANGED")
    c.run(con, time.time())
    assert sorted(fetched) == ["broken", "changed", "pending", "same"]  # a user's token: everything again


# ------------------------------------------------------------------ workflow
def _job_blocks(text):
    jobs = text.split("\njobs:\n", 1)[1]
    return dict(re.findall(r"^  (\w+):\n((?:    .*\n|\n)+)", jobs, re.M))


def test_workflow_publishes_nothing_without_the_variable():
    text = WORKFLOW.read_text()
    py = shutil.which("python3", path="/usr/bin:/bin")
    if py and subprocess.run([py, "-I", "-c", "import yaml"], capture_output=True).returncode == 0:
        r = subprocess.run([py, "-I", "-c", "import json, sys, yaml; print(json.dumps(yaml.safe_load(sys.stdin)))"],
                           input=text, capture_output=True, text=True, check=True)
        wf = json.loads(r.stdout)
        triggers = wf.get("on", wf.get("true"))  # YAML 1.1 reads the key `on` as true
        assert set(triggers) == {"schedule", "workflow_dispatch"}  # never pull_request or push (a merge)
        assert wf["permissions"] == {"contents": "read"}
        collect, publish = wf["jobs"]["collect"], wf["jobs"]["publish"]
        assert collect["permissions"] == {"contents": "read"} and publish["permissions"] == {"contents": "write"}
        assert "vars.CATALOG_PUBLISH == '1'" in publish["if"] and publish["needs"] == "collect"
        assert "pull_request" in publish["if"]
        steps = [s.get("run", "") for s in collect["steps"]]
        assert not any("gh " in s for s in steps)
    assert "pull_request" not in text.split("\njobs:", 1)[0] and "push:" not in text
    for uses in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses), uses  # every action pinned to a commit
    jobs = _job_blocks(text)
    assert set(jobs) == {"collect", "publish"}
    assert "gh release" not in jobs["collect"] and "contents: write" not in jobs["collect"]
    pub = jobs["publish"]
    assert "if: vars.CATALOG_PUBLISH == '1'" in pub
    assert pub.index("upload catalog-latest \"$data\"") < pub.index("upload catalog-latest dist/catalog-manifest.json")
    assert "--prerelease" in pub and "--latest=false" in pub and "tail -n +5" in pub
    assert 'upload catalog-latest "$data"\n' in pub  # S2: the data file is never replaced (no --clobber)
    assert "FORCE: ${{ inputs.force }}" in jobs["collect"] and "set -- --force" in jobs["collect"]
    assert "|| echo" not in jobs["collect"]  # N2: a failed pull is not quietly a first run
    assert "AGENTLOADOUT_REUSE_UNCHANGED: \"1\"" in jobs["collect"] and "--allow-stale" in jobs["collect"]


def _pull_step() -> str:
    """The workflow's pull step as a shell script, with `uv run --no-dev python` -> this Python."""
    block = WORKFLOW.read_text().split("- name: Start from the last published snapshot", 1)[1].split("\n      - ", 1)[0]
    body = textwrap.dedent(block.split("run: |\n", 1)[1])
    return body.replace("uv run --no-dev python", shlex.quote(sys.executable))


@pytest.mark.parametrize("case, force, rc, says", [
    ("missing", "", 0, "::notice::No snapshot published yet"),  # 404: a real first run, gates skipped later
    ("broken", "", 1, "::error::Last snapshot could not be read"),  # N2: never treated as a first run
    ("down", "", 1, "::error::"),
    ("broken", "true", 0, "::warning::force: last snapshot unusable"),
])
def test_ci_pull_only_a_404_counts_as_first_run(served, tmp_path, case, force, rc, says):
    root, url = served
    if case == "broken":
        (root / "catalog-latest").mkdir()
        (root / "catalog-latest" / S.MANIFEST_NAME).write_text("{not json")
    if case == "down":
        url = f"http://127.0.0.1:{free_port()}/catalog-latest/{S.MANIFEST_NAME}"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(ROOT / "src"),
           "AGENTLOADOUT_HOME": str(tmp_path / "data"), "MANIFEST_URL": url, "FORCE": force}
    r = subprocess.run(["bash", "-e", "-c", _pull_step()], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == rc and says in r.stdout, (r.returncode, r.stdout, r.stderr)
