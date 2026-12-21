# Releasing Agent Loadout

1. All tests pass (`uv run pytest`, `tests/e2e_mcp.py`), review and QA approved.
2. `pyproject.toml` and `src/agentloadout/__init__.py` carry the new version.
   `VERSION=` in `install.sh` and `$Version` in `install.ps1` carry it too (checked by `tests/test_packaging.py`).
   All four change in ONE release commit: the installers install exactly the tag they name, so a VERSION
   pointing to an older tag would install a release without `doctor` or `refresh --snapshot`.
3. **`CHANGELOG.md` has a `## [X.Y.Z] - <date>` section for the release.** `agentloadout upgrade` shows
   it to users, read from the release commit.
4. The README install commands point to the new tag: the `install.sh` / `install.ps1` URLs under *Install*
   and the `uv tool install` line under *Advanced* (checked by `tests/test_packaging.py`).
5. Merge to `main`, then create the tag `vX.Y.Z` on the merge commit (owner's approval needed) and push it.
   Never move a published tag: `agentloadout upgrade` refuses a tag that changed since it was checked.
   After pushing the tag, check that the installer URLs answer 200 (`curl -fsSI
   https://raw.githubusercontent.com/BagusFary/agentloadout/vX.Y.Z/install.sh`, same for `install.ps1`)
   before announcing the install command.
6. Backlog: signed tags.
