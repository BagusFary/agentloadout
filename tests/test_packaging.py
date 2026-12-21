"""Packaging (H8): sdist and wheel carry no personal paths or tailnet addresses."""
import re
import shutil
import subprocess
import tarfile
import zipfile

import pytest

from conftest import ROOT

from agentloadout import __version__

# built from pieces so this file does not match its own search
PATTERNS = [re.compile(p) for p in ("/" + "home/", r"ts\." + "net", "tail" + "[0-9a-f]{6}")]


@pytest.mark.skipif(not shutil.which("uv"), reason="needs uv")
def test_sdist_and_wheel_are_clean(sb):
    out = sb.root / "dist"
    r = subprocess.run(["uv", "build", "--out-dir", str(out), str(ROOT)], env=sb.env, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr
    sdist = next(out.glob(f"agentloadout-{__version__}.tar.gz"))
    wheel = next(out.glob(f"agentloadout-{__version__}-*.whl"))

    files = {}
    with tarfile.open(sdist) as t:
        for m in t.getmembers():
            if m.isfile():
                files[f"sdist:{m.name}"] = t.extractfile(m).read()
    with zipfile.ZipFile(wheel) as z:
        for n in z.namelist():
            files[f"wheel:{n}"] = z.read(n)

    names = [n.split("/", 1)[1] for n in files if n.startswith("sdist:")]
    assert not [n for n in names if n.startswith(("docs/", "scripts/", "TODO", "data/", "dist/"))], names
    hits = [(n, p.pattern) for n, b in files.items() for p in PATTERNS if p.search(b.decode("utf-8", "replace"))]
    assert hits == []


def test_installers_carry_the_package_version():
    """install.sh / install.ps1 pin VERSION; the release commit changes it together with pyproject (RELEASING.md)."""
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M)[1]
    assert pyproject == __version__
    sh = re.search(r'^VERSION="([^"]+)"', (ROOT / "install.sh").read_text(), re.M)[1]
    ps1 = re.search(r'^\$Version = "([^"]+)"', (ROOT / "install.ps1").read_text(), re.M)[1]
    assert sh == ps1 == __version__


def test_readme_install_commands_carry_the_package_version():
    """The one-command install in the README names the installer of this version (RELEASING.md step 4)."""
    readme = (ROOT / "README.md").read_text()
    install = readme[readme.index("## Install\n"):readme.index("## Advanced: manual install")]
    urls = re.findall(r"https://raw\.githubusercontent\.com/BagusFary/agentloadout/v([^/]+)/install\.(sh|ps1)", install)
    assert {kind for _, kind in urls} == {"sh", "ps1"}, urls
    assert {v for v, _ in urls} == {__version__}, urls
    manual = readme[readme.index("## Advanced: manual install"):readme.index("## OpenBot")]
    assert f'agentloadout@v{__version__}"' in manual
