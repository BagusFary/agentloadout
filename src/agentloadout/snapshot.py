"""Ready-made catalog: export in CI, strict validation, download and import on the user's computer.

A snapshot is JSON, never an SQLite file (opening someone else's SQLite file can run its triggers/views).
The CI workflow (.github/workflows/catalog.yml) runs the collector, exports with
`python -m agentloadout.snapshot export --out dist` and publishes `catalog-YYYY-MM-DD.json.gz` plus
`catalog-manifest.json` (uploaded last) on the `catalog-latest` prerelease. A client downloads
manifest -> data file -> checks sha256 -> validates -> imports in one transaction.

    catalog-manifest.json  {format, generated_at, file, sha256, bytes, items, unchecked, min_client}
    catalog-<date>.json.gz {format, generated_at, items: [items columns without description_id],
                            star_snapshots: [[id, day, stars], ... last 8 days]}

The snapshot is untrusted data from the internet: gz <= 5 MB, unpacked <= 25 MB (read in chunks, so a gzip
bomb stops early), <= 3000 items of <= 64 KB, kind mcp/skill/app only, url must be
https://github.com/<full_name>, risk codes come from a fixed list (labels are ours, not the file's), a newer
format or a snapshot older than 7 days is refused. sha256 next to the file proves the file is complete, not
who made it.

Import keeps the user's own tables (installs, translations, other meta): it replaces the rows of `items`,
adds `star_snapshots` and records `last_run` with source "snapshot" (its `at` is when the snapshot was made,
so the catalog age stays honest).
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

from . import __version__

FORMAT = 1
MIN_CLIENT = "0.6.0"  # raise only when older clients can no longer read the file
MAX_GZ = 5 * 1024 * 1024
MAX_JSON = 25 * 1024 * 1024
MAX_MANIFEST = 64 * 1024
MAX_ITEMS = 3000
MAX_ITEM_BYTES = 64 * 1024
MAX_STAR_ROWS = MAX_ITEMS * 10
MAX_AGE_DAYS = 7
HISTORY_DAYS = 8
TIMEOUT = 20
DEFAULT_URL = "https://github.com/BagusFary/agentloadout/releases/download/catalog-latest/catalog-manifest.json"
MANIFEST_NAME = "catalog-manifest.json"
MAX_DROP = 0.20  # CI: refuse to publish when the item count falls more than this vs the last snapshot
MAX_UNCHECKED = 0.50  # CI: refuse to publish when more items than this were not fully checked

# date and UTC time (HHMM): a second run on the same day never replaces a file an older manifest points to
FILE_RE = re.compile(r"catalog-\d{4}-\d{2}-\d{2}-\d{4}\.json\.gz")
FULL_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}([T ][0-9:.]+(Z|[+-]\d{2}:?\d{2})?)?")
DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
SHA_RE = re.compile(r"[0-9a-f]{64}")

# The only risk labels a snapshot can carry; collector.risks_for() makes the same codes (tested).
RISKS = {
    "shell": ("Bisa menjalankan perintah shell", "high"),
    "desktop": ("Bisa mengendalikan desktop/mouse", "high"),
    "files": ("Akses baca/tulis file lokal", "medium"),
    "browser": ("Mengendalikan browser", "medium"),
    "http": ("Bisa membuka server HTTP/SSE", "medium"),
    "cloud": ("Akses akun cloud/layanan berbayar", "medium"),
    "key": ("Butuh API key/token", "info"),
    "archived": ("Repo diarsipkan", "high"),
    "stale": ("Tidak diperbarui > 6 bulan", "medium"),
    "nolicense": ("Tanpa lisensi", "info"),
    "surge": ("Repo sangat baru & naik sangat cepat, cek keasliannya", "medium"),
}
KINDS = ("mcp", "skill", "app")

# items columns (description_id stays local: translations are made per instance)
TEXT = {"name": 200, "description": 2000, "language": 100, "license": 100, "homepage": 500, "category": 100,
        "registry_name": 300, "momentum_basis": 20, "default_branch": 300}
DATES = ("created_at", "pushed_at", "first_seen", "updated_at")
INTS = ("stars", "forks", "open_issues", "stars_7d")
LISTS = ("topics", "install", "env_vars", "risks", "skill_paths", "sources", "skills")
COLUMNS = ("id", "kind", "name", "full_name", "url", "description", "topics", "language", "license", "stars",
           "forks", "open_issues", "created_at", "pushed_at", "archived", "homepage", "category", "install",
           "env_vars", "risks", "skill_paths", "registry_name", "stars_7d", "momentum", "momentum_basis",
           "sources", "first_seen", "updated_at", "skills", "default_branch", "checked")


class SnapshotError(Exception):
    """The snapshot cannot be used (offline, missing, damaged, invalid or too old). Message in Indonesian."""


class SnapshotMissing(SnapshotError):
    """The server answered 404: nothing published yet (a first CI run), not a broken download."""


# --------------------------------------------------------------------------- validation
def _str(v, name, limit, required=False):
    if v is None and not required:
        return None
    if not isinstance(v, str) or len(v) > limit or (required and not v):
        raise SnapshotError(f"kolom {name} tidak valid")
    return v


def _int(v, name, nullable=True):
    if v is None and nullable:
        return None
    if isinstance(v, bool) or not isinstance(v, int) or abs(v) > 10**12:
        raise SnapshotError(f"kolom {name} tidak valid")
    return v


def _strlist(v, name, limit=500, count=500):
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > count or not all(isinstance(x, str) and len(x) <= limit for x in v):
        raise SnapshotError(f"kolom {name} tidak valid")
    return v


def _dictlist(v, name, keys, count=200, limit=20000):
    """A list of small dicts: only `keys` are kept (str values; key 'secret' is a bool)."""
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > count:
        raise SnapshotError(f"kolom {name} tidak valid")
    out = []
    for d in v:
        if not isinstance(d, dict):
            raise SnapshotError(f"kolom {name} tidak valid")
        row = {}
        for k in keys:
            x = d.get(k)
            if k == "secret":
                if not isinstance(x, (bool, type(None))):
                    raise SnapshotError(f"kolom {name} tidak valid")
                row[k] = bool(x)
            elif x is None:
                row[k] = ""
            elif isinstance(x, str) and len(x) <= limit:
                row[k] = x
            else:
                raise SnapshotError(f"kolom {name} tidak valid")
        out.append(row)
    return out


def _safe_path(p) -> bool:
    """A skill folder inside the repo: "." or a relative POSIX path, never absolute, a drive, "\\" or "..".
    plans.apply() also checks the resolved folder stays inside the clone."""
    return isinstance(p, str) and (p == "." or (
        p != "" and not p.startswith("/") and "\\" not in p and "\0" not in p
        and not re.match(r"[A-Za-z]:", p) and ".." not in p.split("/")))


def clean_item(raw) -> dict:
    """One validated item with only known columns; list columns as Python lists. Raises SnapshotError."""
    if not isinstance(raw, dict):
        raise SnapshotError("item bukan objek")
    if len(json.dumps(raw, ensure_ascii=False).encode()) > MAX_ITEM_BYTES:
        raise SnapshotError(f"item terlalu besar (> {MAX_ITEM_BYTES // 1024} KB)")
    full = raw.get("full_name")
    if not isinstance(full, str) or not FULL_NAME_RE.fullmatch(full) or full.split("/")[1].strip(".") == "":
        raise SnapshotError("nama repo tidak valid")
    if raw.get("id") != full.lower():
        raise SnapshotError(f"id {full} tidak cocok dengan nama repo")
    if raw.get("url") != f"https://github.com/{full}":
        raise SnapshotError(f"url {full} bukan https://github.com/{full}")
    if raw.get("kind") not in KINDS:
        raise SnapshotError(f"jenis item {full} tidak dikenal")
    it = {"id": full.lower(), "kind": raw["kind"], "full_name": full, "url": raw["url"]}
    for k, limit in TEXT.items():
        it[k] = _str(raw.get(k), k, limit, required=(k == "name"))
    if it["homepage"] and not it["homepage"].startswith(("https://", "http://")):
        it["homepage"] = None  # a link the web shows: never javascript: or other schemes
    if it["momentum_basis"] not in (None, "7d", "lifetime"):
        raise SnapshotError("kolom momentum_basis tidak valid")
    for k in DATES:
        v = _str(raw.get(k), k, 40)
        if v is not None and not DATE_RE.fullmatch(v):
            raise SnapshotError(f"kolom {k} bukan tanggal")
        it[k] = v
    for k in INTS:
        it[k] = _int(raw.get(k), k)
    m = raw.get("momentum")
    if m is not None and (isinstance(m, bool) or not isinstance(m, (int, float)) or not abs(m) < 1e12):
        raise SnapshotError("kolom momentum tidak valid")
    it["momentum"] = m
    for k in ("archived", "checked"):
        v = raw.get(k)
        if v not in (None, 0, 1) or isinstance(v, bool):
            raise SnapshotError(f"kolom {k} tidak valid")
        it[k] = v
    it["archived"] = it["archived"] or 0
    it["checked"] = 0 if it["checked"] == 0 else 1
    it["topics"] = _strlist(raw.get("topics"), "topics", 100, 100)
    # an unsafe skill path is dropped (not the whole snapshot): one odd repo must not block the catalog
    it["skill_paths"] = [p for p in _strlist(raw.get("skill_paths"), "skill_paths", 500, 200) if _safe_path(p)]
    it["sources"] = _strlist(raw.get("sources"), "sources", 300, 50)
    it["install"] = _dictlist(raw.get("install"), "install", ("client", "lang", "snippet"), 20)
    it["env_vars"] = _dictlist(raw.get("env_vars"), "env_vars", ("name", "secret", "description"), 100, 2000)
    it["skills"] = [s for s in _dictlist(raw.get("skills"), "skills", ("path", "name", "description"), 200, 2000)
                    if _safe_path(s["path"])]
    if not isinstance(raw.get("risks") or [], list) or len(raw.get("risks") or []) > 50:
        raise SnapshotError("kolom risks tidak valid")
    risks = []
    for r in raw.get("risks") or []:
        code = r.get("code") if isinstance(r, dict) else None
        if code not in RISKS:
            raise SnapshotError(f"kode risiko tidak dikenal di {full}")
        label, level = RISKS[code]
        risks.append({"code": code, "label": label, "level": level})
    it["risks"] = risks
    return it


def _when(v, what) -> dt.datetime:
    try:
        t = dt.datetime.fromisoformat(v)
    except (TypeError, ValueError):
        raise SnapshotError(f"{what} tidak valid") from None
    if t.tzinfo is None:
        raise SnapshotError(f"{what} tanpa zona waktu")
    return t


def validate(data, max_age_days: float | None = MAX_AGE_DAYS) -> dict:
    """The whole decoded snapshot -> {generated_at, items: [clean], star_snapshots: [(id, day, stars)]}.
    max_age_days=None accepts an old snapshot (CI uses yesterday's file as its base)."""
    if not isinstance(data, dict):
        raise SnapshotError("isi snapshot bukan objek")
    fmt = data.get("format")
    if isinstance(fmt, bool) or not isinstance(fmt, int) or fmt < 1:
        raise SnapshotError("format snapshot tidak valid")
    if fmt > FORMAT:
        raise SnapshotError(f"format snapshot {fmt} lebih baru dari yang dikenal; perbarui Agent Loadout")
    made = _when(data.get("generated_at"), "waktu pembuatan snapshot")
    age = (dt.datetime.now(dt.timezone.utc) - made).total_seconds() / 86400
    if age < -1:
        raise SnapshotError("waktu pembuatan snapshot ada di masa depan")
    if max_age_days is not None and age > max_age_days:
        raise SnapshotError(f"snapshot kedaluwarsa ({age:.0f} hari, batas {max_age_days} hari)")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise SnapshotError("snapshot tidak berisi item")
    if len(items) > MAX_ITEMS:
        raise SnapshotError(f"snapshot berisi lebih dari {MAX_ITEMS} item")
    clean, seen = [], set()
    for raw in items:
        it = clean_item(raw)
        if it["id"] in seen:
            raise SnapshotError(f"item ganda: {it['full_name']}")
        seen.add(it["id"])
        clean.append(it)
    stars = data.get("star_snapshots") or []
    if not isinstance(stars, list) or len(stars) > MAX_STAR_ROWS:
        raise SnapshotError("riwayat bintang tidak valid")
    rows = []
    for s in stars:
        if (not isinstance(s, list) or len(s) != 3 or not isinstance(s[0], str) or s[0] not in seen
                or not isinstance(s[1], str) or not DAY_RE.fullmatch(s[1])
                or isinstance(s[2], bool) or not isinstance(s[2], int) or not 0 <= s[2] < 10**10):
            raise SnapshotError("riwayat bintang tidak valid")
        rows.append((s[0], s[1], s[2]))
    return {"generated_at": made.isoformat(timespec="seconds"), "items": clean, "star_snapshots": rows}


def _version(v) -> tuple:
    if not isinstance(v, str) or not re.fullmatch(r"\d+(\.\d+){0,3}", v):
        raise SnapshotError("versi minimum di manifest tidak valid")
    return tuple(int(x) for x in v.split("."))


def check_manifest(m) -> dict:
    if not isinstance(m, dict):
        raise SnapshotError("manifest bukan objek")
    fmt = m.get("format")
    if isinstance(fmt, bool) or not isinstance(fmt, int) or fmt < 1:
        raise SnapshotError("format manifest tidak valid")
    if fmt > FORMAT:
        raise SnapshotError(f"format snapshot {fmt} lebih baru dari yang dikenal; perbarui Agent Loadout")
    if not isinstance(m.get("file"), str) or not FILE_RE.fullmatch(m["file"]):
        raise SnapshotError("nama file di manifest tidak valid")
    if not isinstance(m.get("sha256"), str) or not SHA_RE.fullmatch(m["sha256"]):
        raise SnapshotError("sha256 di manifest tidak valid")
    for k, top in (("bytes", MAX_GZ), ("items", MAX_ITEMS)):
        v = m.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or not 0 < v <= top:
            raise SnapshotError(f"{k} di manifest tidak valid")
    _when(m.get("generated_at"), "waktu pembuatan di manifest")
    base = re.match(r"\d+(\.\d+)*", __version__)
    if _version(m.get("min_client", "0")) > _version(base.group(0) if base else "0"):
        raise SnapshotError(f"snapshot butuh Agent Loadout {m['min_client']} atau lebih baru")
    return m


def gunzip(blob: bytes, limit: int = MAX_JSON) -> bytes:
    """Unpack in chunks and stop as soon as the output passes `limit` (gzip bomb)."""
    out = bytearray()
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(blob)) as g:
            while chunk := g.read(1 << 16):
                out += chunk
                if len(out) > limit:
                    raise SnapshotError(f"isi snapshot lebih dari {limit // (1024 * 1024)} MB setelah dibuka")
    except (OSError, EOFError, zlib.error) as e:
        raise SnapshotError("file snapshot rusak (gzip)") from e
    return bytes(out)


def parse(blob: bytes, max_age_days: float | None = MAX_AGE_DAYS) -> dict:
    if len(blob) > MAX_GZ:
        raise SnapshotError(f"file snapshot lebih dari {MAX_GZ // (1024 * 1024)} MB")
    try:
        data = json.loads(gunzip(blob))
    except (ValueError, RecursionError) as e:
        raise SnapshotError("isi snapshot bukan JSON yang valid") from e
    return validate(data, max_age_days)


# --------------------------------------------------------------------------- download
def _allowed(url: str) -> bool:
    u = urllib.parse.urlsplit(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"))


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # loopback http is only for the URL we were given (tests, env); a server may never send us there
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise SnapshotError("pengalihan ke alamat yang tidak aman ditolak")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str, limit: int) -> bytes:
    if not _allowed(url):
        raise SnapshotError("alamat snapshot harus https://")
    req = urllib.request.Request(url, headers={"User-Agent": f"agentloadout/{__version__}"})
    try:
        with urllib.request.build_opener(_Redirects).open(req, timeout=TIMEOUT) as r:
            size = r.headers.get("Content-Length")
            if size and size.isdigit() and int(size) > limit:
                raise SnapshotError(f"file terlalu besar ({int(size)} byte)")
            body = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise SnapshotMissing("server menjawab 404 (belum ada snapshot)") from None
        raise SnapshotError(f"server menjawab {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        reason = getattr(e, "reason", None) or e
        raise SnapshotError(f"tidak bisa mengunduh snapshot ({type(reason).__name__})") from None
    if len(body) > limit:
        raise SnapshotError(f"file lebih dari {limit} byte")
    return body


def download(url: str, max_age_days: float | None = MAX_AGE_DAYS, known_sha: str | None = None):
    """manifest -> data -> sha256 -> validate. Returns (manifest, snapshot) or (manifest, None) when the
    manifest points to the file already imported (`known_sha`)."""
    try:
        manifest = check_manifest(json.loads(fetch(url, MAX_MANIFEST)))
    except ValueError:
        raise SnapshotError("manifest bukan JSON yang valid") from None
    if known_sha and manifest["sha256"] == known_sha:
        return manifest, None
    try:
        blob = fetch(urllib.parse.urljoin(url, manifest["file"]), min(manifest["bytes"], MAX_GZ))
    except SnapshotMissing:  # the manifest exists, so a missing data file is a broken release
        raise SnapshotError("file snapshot dari manifest tidak ada di server (404)") from None
    if len(blob) != manifest["bytes"] or hashlib.sha256(blob).hexdigest() != manifest["sha256"]:
        raise SnapshotError("checksum snapshot tidak cocok (file tidak utuh)")
    snap = parse(blob, max_age_days)
    if len(snap["items"]) != manifest["items"]:
        raise SnapshotError("jumlah item tidak cocok dengan manifest")
    if _when(manifest["generated_at"], "waktu pembuatan di manifest") != _when(snap["generated_at"], "waktu"):
        raise SnapshotError("waktu pembuatan di manifest tidak cocok dengan snapshot")
    return manifest, snap


# --------------------------------------------------------------------------- import
def _translation(con, text):
    if not text:
        return None
    row = con.execute("SELECT text FROM translations WHERE src_hash=? AND lang='id'",
                      (hashlib.sha1(text.strip().encode()).hexdigest(),)).fetchone()
    return row[0] if row else None


def import_snapshot(con, snap: dict, *, origin: str = "", sha256: str = "", file: str = "",
                    seconds: float = 0.0) -> dict:
    """Replace the items and add the star history in ONE transaction; installs, translations and the rest
    of the meta stay. Returns the last_run record."""
    from . import db
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    items = snap["items"]
    counts = {}
    for it in items:
        counts[it["kind"]] = counts.get(it["kind"], 0) + 1
    unchecked = sum(1 for it in items if it["checked"] == 0)
    run = {"at": snap["generated_at"], "seconds": round(seconds, 1), "counts": counts, "items": len(items),
           "unchecked": unchecked, "token": False, "token_source": None, "quota_exhausted": [], "source": "snapshot",
           "origin": origin, "imported_at": now, "file": file}
    if con.in_transaction:
        con.commit()
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("DELETE FROM items")
        sql = (f"INSERT INTO items({', '.join(COLUMNS)}, description_id) "
               f"VALUES({', '.join('?' * len(COLUMNS))}, ?)")
        con.executemany(sql, [tuple(json.dumps(it[c]) if c in LISTS else it[c] for c in COLUMNS)
                              + (_translation(con, it["description"]),) for it in items])
        con.executemany("INSERT OR REPLACE INTO star_snapshots(id, day, stars) VALUES(?,?,?)", snap["star_snapshots"])
        db.set_meta(con, "last_run", run)
        db.set_meta(con, "snapshot", {"sha256": sha256, "file": file, "generated_at": snap["generated_at"],
                                      "imported_at": now, "items": len(items)})
        db.set_meta(con, "progress", {"running": False, "step": 4, "steps": 4, "label": "Selesai", "at": now,
                                      "source": origin or "cli"})
        db.set_meta(con, "last_error", None)
        con.commit()
    except BaseException:
        con.rollback()
        raise
    return run


def item_count(con) -> int:
    return con.execute("SELECT COUNT(*) FROM items").fetchone()[0]


def update(url: str | None = None, max_age_days: float | None = MAX_AGE_DAYS, log=print) -> dict:
    """Download and import the newest snapshot into the local catalog. Raises SnapshotError."""
    from . import config, db
    url = url or config.snapshot_url()
    t0 = time.time()
    origin = os.environ.get("AGENTLOADOUT_REFRESH_SOURCE", "cli")
    con = db.connect()
    try:
        known = (db.get_meta(con, "snapshot") or {}).get("sha256") if item_count(con) else None
        db.set_meta(con, "progress", {"running": True, "step": 2, "steps": 4, "label": "Mengunduh katalog siap pakai",
                                      "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                      "source": origin, "started_at": os.environ.get("AGENTLOADOUT_REFRESH_STARTED")})
        con.commit()
        log("Mengunduh katalog siap pakai...")
        manifest, snap = download(url, max_age_days, known)
        if snap is None:
            db.set_meta(con, "progress", {"running": False, "step": 4, "steps": 4, "label": "Sudah terbaru",
                                          "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                          "source": origin})
            db.set_meta(con, "last_error", None)
            con.commit()
            log("Katalog siap pakai sudah terbaru.")
            return {"status": "unchanged", "file": manifest["file"]}
        run = import_snapshot(con, snap, origin=origin, sha256=manifest["sha256"], file=manifest["file"],
                              seconds=time.time() - t0)
    finally:
        con.close()
    log(f"Selesai: {run['items']} item dari katalog siap pakai ({manifest['file']}).")
    return {"status": "imported", **run}


# --------------------------------------------------------------------------- export (CI only)
def export(con, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    cols = ", ".join(COLUMNS)
    items = []
    for row in con.execute(f"SELECT {cols} FROM items ORDER BY id"):
        it = dict(zip(COLUMNS, tuple(row)))
        for c in LISTS:
            it[c] = json.loads(it[c]) if it[c] else []
        it["checked"] = 0 if it["checked"] == 0 else 1
        items.append(it)
    since = (now.date() - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    stars = [list(r) for r in con.execute(
        "SELECT id, day, stars FROM star_snapshots WHERE day >= ? AND id IN (SELECT id FROM items) ORDER BY id, day",
        (since,))]
    return {"format": FORMAT, "generated_at": now.isoformat(timespec="seconds"), "items": items,
            "star_snapshots": stars}


def publish_check(data: dict, base_items: int | None) -> str | None:
    """CI gate before publishing: why this export looks broken against the last snapshot, or None.
    Without a last snapshot (first run) there is nothing to compare: the export passes and its manifest
    records how many items are unchecked, for the next runs to complete."""
    if not base_items:
        return None
    n = len(data["items"])
    unchecked = sum(1 for it in data["items"] if it.get("checked") == 0)
    if n < base_items * (1 - MAX_DROP):
        return f"jumlah item turun dari {base_items} ke {n} (lebih dari {MAX_DROP:.0%})"
    if unchecked > n * MAX_UNCHECKED:
        return f"{unchecked} dari {n} item belum diperiksa (lebih dari {MAX_UNCHECKED:.0%})"
    return None


def write(data: dict, outdir) -> dict:
    """Write the dated data file and the manifest (validated first, so CI never publishes a bad file)."""
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    blob = gzip.compress(raw, compresslevel=9, mtime=0)
    snap = parse(blob)  # the exact checks a client runs
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    made = dt.datetime.fromisoformat(data["generated_at"]).astimezone(dt.timezone.utc)
    name = made.strftime("catalog-%Y-%m-%d-%H%M.json.gz")
    (out / name).write_bytes(blob)
    manifest = {"format": FORMAT, "generated_at": data["generated_at"], "file": name,
                "sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob), "items": len(snap["items"]),
                "unchecked": sum(1 for it in snap["items"] if it["checked"] == 0), "min_client": MIN_CLIENT}
    (out / MANIFEST_NAME).write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m agentloadout.snapshot")
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export", help="CI: write catalog-<date>.json.gz + catalog-manifest.json")
    e.add_argument("--out", required=True)
    e.add_argument("--force", action="store_true", help="publish even when the sanity checks fail (manual run)")
    p = sub.add_parser("pull", help="download the newest snapshot into the local catalog")
    p.add_argument("--url")
    p.add_argument("--allow-stale", action="store_true", help="accept a snapshot older than 7 days (CI base)")
    a = ap.parse_args(argv)
    from . import db
    if a.cmd == "export":
        # snapshots are made only by the CI workflow from a full collector run, never from a personal instance
        if os.environ.get("GITHUB_ACTIONS") != "true":
            print("snapshot export hanya dijalankan di GitHub Actions (workflow catalog.yml)", file=sys.stderr)
            return 2
        con = db.connect()
        data = export(con)
        why = publish_check(data, (db.get_meta(con, "snapshot") or {}).get("items"))
        if why and not a.force:
            print(f"snapshot tidak diterbitkan: {why} (lewati dengan input force pada run manual)", file=sys.stderr)
            return 1
        if why:
            print(f"::warning::force: snapshot tetap diterbitkan walau {why}", file=sys.stderr)
        m = write(data, a.out)
        print(json.dumps(m))
        return 0
    try:
        update(a.url, None if a.allow_stale else MAX_AGE_DAYS)
    except SnapshotMissing as err:  # CI: only this one means "first run, no base" (exit 3)
        print(f"snapshot tidak dipakai: {err}", file=sys.stderr)
        return 3
    except SnapshotError as err:
        print(f"snapshot tidak dipakai: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
