"""A skill folder from a cloned repo never reaches outside that repo: not through the plan's path (even a
symlink inside the repo) and not through a link inside the skill folder that copytree would follow."""
import datetime as dt

import pytest

from agentloadout import harness


def test_apply_refuses_a_skill_folder_outside_the_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLOADOUT_HOME", str(tmp_path / "al"))
    from agentloadout import paths, pin, plans
    monkeypatch.setattr(pin, "current_gen", lambda: 1)
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "SKILL.md").write_text("x")
    repo = paths.work_dir() / "acme__skills"  # already cloned: nothing is fetched
    repo.mkdir()
    (repo / "out").symlink_to(secret)
    for i, path in enumerate(["../../../secret", str(secret), "out"]):
        p = {"id": f"badpath{i}", "kind": "skill", "item_id": "acme/skills", "targets": ["claude-code"],
             "mcp_name": None, "spec": None, "skill": {"path": path, "slug": "x"},
             "changes": [{"harness": "claude", "action": "add", "target": "x", "detail": ""}],
             "status": "approved", "approved_by": "pin:cli", "pin_gen": 1,
             "approved_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        p["hash"] = plans._hash(p)
        p["approval_hash"] = plans._approval_hash(p)
        plans.save(p)
        with pytest.raises(PermissionError, match="di luar repo"):
            plans.apply(p["id"])


def test_skill_with_a_link_outside_its_folder_is_refused(tmp_path, monkeypatch):
    monkeypatch.setitem(harness.SKILL_LOCATIONS, "claude", {"dir": tmp_path / "skills", "read_by": []})
    (tmp_path / "secret.txt").write_text("private")
    src = tmp_path / "repo" / "skill"
    src.mkdir(parents=True)
    (src / "SKILL.md").write_text("x")
    (src / "notes.md").write_text("ok")
    (src / "same.md").symlink_to("notes.md")  # a link inside the folder is fine
    harness.install_skill_folder(src, "demo", "claude")
    assert (tmp_path / "skills" / "demo" / "same.md").read_text() == "ok"

    (src / "key").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(harness.HarnessError, match="tautan ke luar"):
        harness.install_skill_folder(src, "demo2", "claude")
    assert not (tmp_path / "skills" / "demo2").exists()
