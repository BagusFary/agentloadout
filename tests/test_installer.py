"""One-line installers (rework T2): install.sh runs with a fake uv/git/curl in a throwaway HOME.

The fake uv "installs" agentloadout as a small script that runs this checkout's code, so setup, the
snapshot download, doctor and uninstall are the real ones. Nothing touches the real uv, network or HOME.
install.ps1 is checked as text (no PowerShell here); a real run on Windows is a QA step.
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from conftest import NO_SNAPSHOT, ROOT, free_port
from test_snapshot import publish, served, snap_data  # noqa: F401  (served is a fixture)

SH = ROOT / "install.sh"
PS1 = ROOT / "install.ps1"

FAKE_UV = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1 $2" in
  "--version "*) echo "uv 0.0.0-fake" ;;
  "tool dir") echo "$HOME/.local/bin" ;;
  "tool install")
    mkdir -p "$HOME/.local/bin"
    printf '#!/bin/sh\\nexec %s -m agentloadout.cli "$@"\\n' "$FAKE_PY" > "$HOME/.local/bin/agentloadout"
    chmod +x "$HOME/.local/bin/agentloadout" ;;
  "tool uninstall") rm -f "$HOME/.local/bin/agentloadout" ;;
  *) exit 1 ;;
esac
"""
# the official Astral installer, faked: puts uv into ~/.local/bin, which is NOT on this PATH
FAKE_CURL = """#!/bin/sh
echo "curl $*" >> "$FAKE_LOG"
echo 'mkdir -p "$HOME/.local/bin" && cp "$FAKE_UV_SRC" "$HOME/.local/bin/uv" && chmod +x "$HOME/.local/bin/uv"'
"""
FAKE_RM = '#!/bin/sh\necho "rm $*" >> "$FAKE_LOG"\n'  # records instead of deleting
BROKEN_GIT = "#!/bin/sh\necho 'xcrun: error: invalid active developer path' >&2\nexit 1\n"


def _script(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


class Box:
    """A throwaway HOME, a PATH of fakes plus /usr/bin:/bin, and the snapshot URL to use."""

    def __init__(self, root, uv=True, git=True, harness=True, snapshot_url=NO_SNAPSHOT):
        self.home = root / "home"
        self.bin = root / "fakebin"
        self.home.mkdir()
        self.bin.mkdir()
        self.log = root / "fake.log"
        self.data = self.home / ".local" / "share" / "agentloadout"
        uv_src = _script(root / "uv-src", FAKE_UV)
        if uv:
            shutil.copy(uv_src, self.bin / "uv")
        _script(self.bin / "curl", FAKE_CURL)
        if not git:
            _script(self.bin / "git", BROKEN_GIT)
        if harness:
            (self.home / ".cursor").mkdir()
            (self.home / ".cursor" / "mcp.json").write_text(json.dumps({"mcpServers": {"github": {"command": "gh-mcp"}}}))
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "C.UTF-8",
                    "FAKE_LOG": str(self.log), "FAKE_PY": sys.executable, "FAKE_UV_SRC": str(uv_src),
                    "PYTHONPATH": str(ROOT / "src"), "AGENTLOADOUT_SNAPSHOT_URL": snapshot_url,
                    "AGENTLOADOUT_GITHUB_API": os.environ["AGENTLOADOUT_GITHUB_API"],
                    "AGENTLOADOUT_PORT": str(free_port())}

    def run(self, *args, **env):
        return subprocess.run(["sh", str(SH), *args], env={**self.env, **env}, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120, cwd=self.home.parent)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def cursor(self):
        return json.loads((self.home / ".cursor" / "mcp.json").read_text())["mcpServers"]


def test_scripts_parse():
    for shell in ("sh", "dash", "bash"):
        if shutil.which(shell):
            r = subprocess.run([shell, "-n", str(SH)], capture_output=True, text=True)
            assert r.returncode == 0, (shell, r.stderr)
    if shutil.which("shellcheck"):
        r = subprocess.run(["shellcheck", "-s", "sh", "-e", "SC2086", str(SH)], capture_output=True, text=True)
        assert r.returncode == 0, r.stdout
    for f in (SH, PS1):
        text = f.read_text()
        assert text.isascii(), f  # PowerShell 5.1 reads a file without BOM as ANSI
        last = [ln for ln in text.splitlines() if ln.strip()][-1]
        assert last in ('main "$@"', "Invoke-AgentLoadoutInstaller $args"), last  # half a download runs nothing
    assert '"$(id -u 2>/dev/null)" = 0' in SH.read_text()  # run as root/sudo: refused


def test_install_rerun_uninstall_and_purge(tmp_path, served):  # noqa: F811
    root, url = served
    publish(root, snap_data(n=5))
    box = Box(tmp_path, snapshot_url=url)
    # an older Agent Loadout is already there: it is replaced with --force
    (box.home / ".local" / "bin").mkdir(parents=True)
    _script(box.home / ".local" / "bin" / "agentloadout", '#!/bin/sh\n[ "$1" = --version ] && echo "agentloadout 0.5.0" '
            f'&& exit 0\nexec {sys.executable} -m agentloadout.cli "$@"\n')

    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "[1/4] Memeriksa uv dan git" in out and "[4/4] Mengunduh katalog" in out and "GAGAL" not in out
    assert "OK  Cursor" in out and "5 item (data " in out
    installs = [c for c in box.calls() if c.startswith("tool install")]
    assert installs == ["tool install --force git+https://github.com/BagusFary/agentloadout@v0.6.0"]
    assert "Agent Loadout 0.6.0 terpasang." in out and "server MCP di 1 agen" in out
    assert "Data di   : ~/.local/share/agentloadout" in out
    assert "uv tool update-shell" in out  # ~/.local/bin is not on this PATH
    assert "agentloadout pin-code" in out and "(PIN belum dibuat, itu langkah 2)" in out  # no tty: no code here
    assert sorted(box.cursor()) == ["agentloadout", "github"]
    assert (box.data / "install.log").exists() and (box.data / "catalog.db").exists()
    (box.data / "plans").mkdir(exist_ok=True)
    (box.data / "plans" / "keep.json").write_text("{}")  # stands in for the user's PIN and plans

    # run again: same version, nothing reinstalled, nothing broken; a failing snapshot is only a warning
    r = box.run(AGENTLOADOUT_SNAPSHOT_URL=NO_SNAPSHOT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "OK  sudah versi ini" in r.stdout and "PERINGATAN" in r.stdout and "Katalog   : " in r.stdout
    assert len([c for c in box.calls() if c.startswith("tool install")]) == 1
    assert sorted(box.cursor()) == ["agentloadout", "github"]

    r = box.run("--uninstall")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "tool uninstall agentloadout" in box.calls()
    assert not (box.home / ".local" / "bin" / "agentloadout").exists()
    assert sorted(box.cursor()) == ["github"]
    assert (box.data / "plans" / "keep.json").exists() and "tetap di: ~/.local/share/agentloadout" in r.stdout

    r = box.run("--uninstall", "--purge")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not box.data.exists() and "juga dihapus" in r.stdout
    assert (box.bin / "uv").exists()  # uv itself stays


def test_purge_refuses_unsafe_data_folders(tmp_path):
    box = Box(tmp_path)
    _script(box.bin / "rm", FAKE_RM)  # even a wrong verdict deletes nothing
    (box.home / "catalog.db").write_text("")  # markers alone are not enough
    (tmp_path / "catalog.db").write_text("")
    other = tmp_path / "other" / "agentloadout"
    other.mkdir(parents=True)
    (other / "keep.txt").write_text("not ours")
    bad = ["/", "/home", str(tmp_path), f"{box.home}/..", str(box.home), f"{box.home}/", "rel/agentloadout",
           f"{box.home}/x/../agentloadout", str(other), str(tmp_path / "missing")]
    for value in bad:
        r = box.run("--uninstall", "--purge", AGENTLOADOUT_HOME=value)
        assert r.returncode == 1 and "tidak aman untuk dihapus" in r.stdout, (value, r.stdout)
    assert not [c for c in box.calls() if c.startswith("rm ")]
    assert not (tmp_path / "rel").exists()  # uninstall creates no folder for its log

    ours = box.home / "custom-data"
    ours.mkdir()
    for f in ("config.toml", "approval_pin.json"):  # S2: common names alone do not prove the folder is ours
        (ours / f).write_text("")
    r = box.run("--uninstall", "--purge", AGENTLOADOUT_HOME=str(ours))
    assert r.returncode == 1 and "tidak aman untuk dihapus" in r.stdout, r.stdout
    assert not [c for c in box.calls() if c.startswith("rm ")]
    (ours / "catalog.db").write_text("")
    r = box.run("--uninstall", "--purge", AGENTLOADOUT_HOME=str(ours))
    assert r.returncode == 0 and f"rm -rf -- {ours}" in box.calls(), r.stdout


def test_root_is_refused_before_anything_is_made(tmp_path):
    box = Box(tmp_path)
    _script(box.bin / "id", "#!/bin/sh\necho 0\n")
    r = box.run()
    assert r.returncode == 1 and "jangan jalankan dengan sudo" in r.stdout and "Log      :" not in r.stdout
    assert not (box.home / ".local").exists() and box.calls() == []


def test_missing_git_is_a_friendly_stop(tmp_path):
    box = Box(tmp_path, git=False)
    r = box.run()
    assert r.returncode == 1
    assert "Pemasangan berhenti. Belum ada yang diubah di agen Anda." in r.stdout
    assert "git belum terpasang" in r.stdout and "apt install git" in r.stdout
    assert box.calls() == [] and box.cursor() == {"github": {"command": "gh-mcp"}}


def test_uv_from_the_official_installer_and_no_agent_found(tmp_path):
    box = Box(tmp_path, uv=False, harness=False)
    r = box.run()
    calls = box.calls()
    assert calls[0] == "curl -LsSf https://astral.sh/uv/0.14.0/install.sh"  # pinned uv release
    # uv was called by its full path: ~/.local/bin is not on PATH and the shell did not change
    assert "uv dipasang dari installer resmi Astral" in r.stdout
    assert "tool install git+https://github.com/BagusFary/agentloadout@v0.6.0" in calls
    assert r.returncode == 1, r.stdout
    assert "[3/4] Mendaftarkan ke agen" in r.stdout and "GAGAL" in r.stdout
    assert "tidak ada aplikasi agen AI yang didukung" in r.stdout
    assert "Perintah agentloadout sudah terpasang, tapi belum terdaftar di agen mana pun." in r.stdout


def test_fresh_uv_is_seen_by_the_closing_doctor(tmp_path, served):  # noqa: F811
    # Q1: no uv yet, PATH=/usr/bin:/bin plus fakes; the official installer puts uv in ~/.local/bin, which this
    # shell does not know. The doctor at the end must still find it, not report "uv tidak ditemukan".
    root, url = served
    publish(root, snap_data(n=3))
    box = Box(tmp_path, uv=False, snapshot_url=url)
    r = box.run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "uv tidak ditemukan" not in r.stdout and "GAGAL" not in r.stdout
    log = (box.data / "install.log").read_text()
    assert re.search(r"OK +uv +uv 0\.0\.0-fake ditemukan", log), log
    r = box.run("--uninstall")
    assert r.returncode == 0 and not [c for c in box.calls() if c.startswith("where")]


def test_powershell_installer_text():
    text = PS1.read_text()
    assert "EKSPERIMENTAL" in text
    assert "GetEnvironmentVariable('Path', 'User')" in text  # PATH re-read from the registry after installing uv
    assert "'--force'" in text and "tool update-shell" in text and "'setup', '--yes'" in text
    assert "'refresh', '--snapshot'" in text and "@('doctor')" in text and "'uninstall', '--yes'" in text
    assert "Read-Host" not in text  # irm | iex: no questions
    assert "https://astral.sh/uv/0.14.0/install.ps1" in text
    # --purge: same rules as install.sh, checked before anything is removed
    guard = text.split("function Test-PurgeSafe", 1)[1].split("function Get-InstalledVersion", 1)[0]
    for rule in ("[A-Za-z]:", "'..'", "GetPathRoot", "USERPROFILE", "ReparsePoint", "$d.Parent", "'catalog.db'"):
        assert rule in guard, rule
    assert "config.toml" not in guard.split("# config.toml", 1)[0]  # S2: catalog.db is required
    assert guard.index("ReparsePoint") < guard.index("'catalog.db'")
    assert " where" not in text  # Q2: uninstall does not start agentloadout, which would create the folder
    doctor = text.split("@('doctor')", 1)[0].rsplit("$env:NO_COLOR = '1'", 1)[1]
    assert "Split-Path -Parent $uv" in doctor and "$env:Path = $oldPath" in text  # Q1: doctor sees the new uv
    assert text.index("Test-PurgeSafe $data") < text.index("Write-Step 1 'Melepas dari agen'")
    code = [ln.split("#")[0] for ln in text.splitlines()]
    assert not [ln for ln in code if ln.strip().startswith("exit")]  # exit would close the user's window
