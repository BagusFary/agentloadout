# Changelog

All notable changes to Agent Loadout. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow `vMAJOR.MINOR.PATCH` git tags. `agentloadout upgrade` shows the section of the new version
(read from this file at the release commit), so every release needs an entry here (see RELEASING.md).

## [Unreleased]

### Added
- First-PIN web wizard, backend (Linux only): `GET /api/setup/state`, `POST /api/setup/code` (the terminal
  code opens a setup session that ends when the code would have expired; a malformed code is not counted)
  and `POST /api/setup/pin` create the first approval PIN (`set_by` `web-wizard`, shown by `doctor` and `where`) only over exactly
  `http://127.0.0.1:<port>` (no proxy, Tailscale or Funnel header), while no PIN exists, with the page's own
  headers (`X-Agentloadout`, `Origin`, `Sec-Fetch-Site: same-origin`), a single-use page token, a rate limit
  and a one-time 8-digit code from the user's terminal. The code is stored as a scrypt hash (0600), works once
  for 30 minutes and locks after 5 wrong tries. The server also refuses a requester process (found through
  `/proc`) whose environment or ancestors carry agent markers, but that check is weak (an agent can start a
  browser without them): the terminal code is the real safeguard. The PIN is written with `O_EXCL` under the
  PIN lock, so two requests at once create one PIN. Changing a PIN stays `agentloadout set-pin --reset`.
- First-PIN web wizard, page (`/setup`, and `/` on the first local run): four steps (Kode, Buat PIN, Token
  GitHub optional with Lewati, Selesai) with every error, lock and expiry state, plus "not available" screens
  for network access, an existing PIN and a refused requester. `http://localhost:<port>/` is sent to
  `127.0.0.1` while no PIN exists; once a PIN exists `/` is the catalog again. `/katalog` is always the
  catalog, so "Buka katalog" on the "not available" screens no longer loops back to the wizard. The code, PIN and token are
  never kept in the address, browser storage or page text, the PIN has no "show" button and the saved token
  is not shown back. Light and dark theme, 390 px phones, keyboard and screen-reader labels.
- `agentloadout pin-code`: prints a new one-time code for the wizard, only to a terminal (not to a pipe, file
  or log) and not inside an agent. `setup` prints one at its end on Linux when no PIN exists, and
  `install.sh` shows one in its final summary (never in `install.log`). macOS and Windows keep `set-pin`.
- `agentloadout doctor [--online]`: checks uv (a uv in `~/.local/bin` that the terminal does not know yet is a
  warning: open a new terminal), every detected harness (MCP server registered with the current path), the guide skill, the approval PIN, the GitHub token (only whether it exists and its source, never the value), catalog age (old after 7 days) and the web port, with one `Perbaiki:` line per problem (GitHub answering 403/429 with `--online` is shown as an exhausted quota, not as offline). Read-only (creates no file), offline by default, ASCII output, no color with `NO_COLOR`; exit 1 only when a check fails (a missing PIN is a warning).
- Ready-made catalog (snapshot): a new install fills the catalog in seconds from a JSON snapshot instead of
  fetching every repository from GitHub. The download (manifest, then the dated file, then its sha256) is
  validated strictly (size limits, chunked unpacking, GitHub URLs only, known kinds and risk codes, format
  version, at most 7 days old, manifest time equal to the file's, redirects only to https, skill paths that
  could leave the repository dropped) and imported in one transaction that keeps install history and translations.
  The first `search_catalog` on an empty catalog waits up to 15 s for it. New settings `[catalog] source =
  auto|snapshot|github` and `snapshot_url` (env `AGENTLOADOUT_SNAPSHOT_URL`).
- `.github/workflows/catalog.yml`: daily (and manual) CI job that builds the snapshot from a full collector run
  on top of the last published one and publishes it on the `catalog-latest` prerelease (data file first,
  manifest last, 3 older files kept; file names carry the UTC time and a published file is never replaced).
  It refuses to publish when the item count drops more than 20% against the last snapshot or more than half
  of the items are unchecked (no check on a first run, which is only when the last snapshot answers 404; any
  other failure to read it stops the job; a manual run with the input `force` publishes anyway). It publishes nothing unless the repository variable
  `CATALOG_PUBLISH` is `1`; it never runs for pull requests.
- One-line installers: `install.sh` (Linux, macOS; `curl -fsSL …/install.sh | sh`) and `install.ps1`
  (Windows, experimental). They check that git really runs, install uv with the official Astral installer
  pinned to uv 0.14.0 when it is missing (the installer script itself is not checksummed: a residual
  supply-chain risk) (and call it by its full path), install the pinned version with `uv tool install`, run
  `agentloadout setup --yes`, download the ready-made catalog and end with `agentloadout doctor` and a short
  summary with the next steps. Running again skips the same version and updates an older one. `--uninstall`
  removes the MCP server and the program but keeps the data folder (PIN, plans) unless `--purge`; uv stays.
  `--purge` only removes an absolute folder without `..` that is not `/`, a drive root, the home folder or a
  parent of it, has no junction or symlink in its path (Windows), and that holds a `catalog.db`. The
  closing doctor sees a freshly installed uv, so it does not report uv as missing.
  `install.sh` refuses root/sudo before it creates any folder or log.
  No questions, no sudo, no shell profile edits.
- `agentloadout refresh --snapshot`: download only the ready-made catalog (no GitHub collector); a failure is
  stored as the last error, so the web shows it.

### Changed
- README: *Install* is one command (`curl … | sh` for Linux and macOS, `install.ps1` for Windows,
  experimental) followed by: restart the harness, the user creates the PIN (Linux: in the web page with the
  8-digit terminal code, never given to an agent; macOS and Windows: `agentloadout set-pin`), the catalog is
  ready. The manual `uv tool install` steps moved to *Advanced: manual install*. The end of `setup` prints
  the same numbered steps, and the MCP server instructions and the guide skill name the web page and
  `pin-code` next to `set-pin` for the first PIN. A test keeps the README install URLs on the package version.
- `pin-code`, the code at the end of `setup`, `set-pin` and `set-password` now also refuse on Linux when a
  parent process carries an agent marker, so clearing the markers with `env -u … script -qc …` inside an
  agent no longer works; when the command's own process cannot be read they refuse (fail closed), while a
  parent that cannot be read (another user such as `sshd`, or a non-dumpable process) is not checked. This
  makes it harder, it does not prevent it: a command started detached from the agent (`setsid -f`, a new
  terminal window) with a clean environment, or under a parent made unreadable with
  `prctl(PR_SET_DUMPABLE, 0)`, still passes. macOS and Windows check the command's own environment only,
  as before. The code lines in `pin-code`, `setup` and `install.sh` now say "Jangan berikan kode ini ke agen
  AI atau tempel ke chat.", and the MCP server instructions and the guide skill tell agents never to ask for
  the terminal code or the PIN in chat.
- The first PIN from the web wizard is written to a private temporary file and then hard-linked to its name,
  so it is never half-written and still only one of two requests at once creates it. When writing or linking
  fails for another reason (a file system without hard links, a read-only or full disk) the wizard says so and
  points to `agentloadout set-pin` instead of answering with a bare server error; the folder is synced after
  the link.
- Without a GitHub token, "update the catalog" (MCP server, web, `agentloadout refresh`, routine) now downloads
  the snapshot instead of running the collector, so the anonymous 60 requests/hour no longer turn items back
  into "belum diperiksa". The collector stays the fallback for an empty catalog and runs as before with a token
  once the catalog has data. An existing catalog is re-checked at most once an hour.
- Applying a skill plan refuses a skill folder that resolves outside the cloned repository, and a skill
  folder holding a link that points outside it (it used to be copied with what the link pointed to).
- Collector: a repository whose details could not be fetched is kept as "belum diperiksa" (completed by the
  next run) instead of being dropped; in CI (`AGENTLOADOUT_REUSE_UNCHANGED=1`) unchanged repositories are
  reused even with a token.
- The installer, `setup` and `pin-code` say to start the web first (`agentloadout ui`, keep it open) before
  opening the address for the one-time code; nothing starts it for the user.
- "N item belum diperiksa" in the MCP note and the web no longer blames an exhausted GitHub API quota (items
  from the snapshot can be unchecked without it).

## [0.6.0] - 2026-11-17

Includes the Windows upgrade fixes prepared as 0.5.1 (never tagged on their own) and the
"Salin untuk agen" copy button.

### Added
- Web UI: a round copy button on every catalog card and a "Tanya agen tentang repo ini" section with a
  preview in the item details copy a ready-made question for your own agent, asking it to explain the
  repository in plain language (what it does, how it works, permissions, risks, alternatives) without
  installing anything. The text uses only allow-listed catalog fields (name, link, kind, category, stars,
  language, license, risk labels, known install clients), never the repository description or README, and
  tells the agent that repository content is data, not instructions. It works in the read-only public view too.
- When the browser blocks copying (for example over plain HTTP), a "Salin manual" dialog shows the text
  already selected.

### Changed
- The install-prompt button in the item details is renamed "Salin perintah pasang".
- `upgrade` names other processes that still use the installed program (an agent's MCP server, a web UI):
  a warning on Linux/macOS (they keep the old version until restarted), part of the manual steps on Windows.
  The instance's own on-demand web UI is stopped only after the upgrade is confirmed, also when it was
  started by v0.5.0. Windows is marked experimental; from v0.5.0 on Windows, reach v0.6.0 by hand.

### Fixed
- Copy buttons no longer report "Tersalin" when copying actually failed.
- Toast messages are announced to screen readers (`role="status"`).
- Windows: `agentloadout upgrade` could leave a broken install (`ModuleNotFoundError: No module named
  'agentloadout'`). On Windows it now prints safe manual steps (close agents, `uv tool install --force` by
  commit, check the version) instead of reinstalling itself; recorded as `manual` in the upgrade history.
- The installed version and commit are read in a layout-independent way (Windows `Lib\site-packages`), so
  verification and rollback no longer always fail there.
- `uv tool install --python` gets the base interpreter, never one inside the tool's own folder.
- Output that a Windows code page cannot show no longer stops a rollback; child output is read as UTF-8.
- Stopping the on-demand web UI after an upgrade no longer needs `/proc`.

## [0.5.0] - 2026-11-16

### Added
- Interactive menu: `agentloadout` without arguments (or `agentloadout menu`) in a terminal shows the
  AGENTLOADOUT banner, a status line and 12 numbered choices (plans, web, refresh, status, token, PIN,
  password, setup, upgrade, backup and restore, item updates, uninstall). Every choice runs the normal
  command with its normal checks. Only for a human at a terminal; scripts and agents get the old usage +
  exit 2. Idle limit 15 minutes. `AGENTLOADOUT_NO_MENU=1` turns it off.

### Changed
- More agent markers: `GEMINI_CLI`, `GEMINI_CLI_IN_SHELL`, `OPENCODE`, `CURSOR_AGENT` (they also block
  `set-pin` and `set-password`); `AGENT` only keeps the menu away.
- The CLI returns exit codes instead of exiting inside each command; `restore` no longer changes `sys.argv`.
- The MCP tool `open_dashboard` and the menu share one way to start the web UI.

### Fixed
- Ctrl-C at a question (`Lanjutkan?`), at the PIN prompt of `approve`, or in `ui` ends with "Dibatalkan."
  instead of a traceback (exit 130).

## [0.4.0] - 2026-11-16

### Added
- Settings menu (gear icon) with a GitHub token section: save & test, test, remove; shows the active
  source, token kind, last 4 characters and expiry. CLI: `agentloadout set-token [--from-env|--test|--clear]`.
- Catalog fetch indicator: stage, progress, start time, estimate, quota waits; summary after a run, red
  banner when a run failed, notes for unchecked items, exhausted quota or a missing token.
- "Belum diperiksa" label and filter for items GitHub's quota did not let us examine.
- "Perbarui sekarang" button (laptop or logged-in non-Funnel session, 15-minute gap).
- `agentloadout upgrade [--check] [--to vX.Y.Z] [--yes] [--pre]`: upgrade an `uv tool` install to the
  newest release tag, installed by commit SHA, verified, rolled back on failure. Downgrades below 0.3.0
  are refused; downgrades need a human at a terminal. `agentloadout update` points to `upgrade`.
- Notice of a newer release in the web UI, `agentloadout where` and MCP responses (from a cached check).

### Changed
- Token order: `GITHUB_TOKEN` > `GITHUB_TOKEN_FILE` > token saved in Agent Loadout > `token_file` in config.
- Every refresh path (MCP, web, CLI, daily routine) takes the same lock; the routine skips (exit 0) when
  another refresh runs.

### Fixed
- A failed refresh no longer shows "Data katalog sudah diperbarui".
- "Running" comes from the refresh lock, so a killed refresh no longer shows as running for 40 minutes.
- A second backup on the same day no longer overwrites the first one.
- The web log no longer records query strings.
- Saving the token is atomic.

## [0.3.0] - 2026-11-15

### Added
- Hashed web password (`agentloadout set-password [--reset|--off]`), Security page, log out everywhere.
- Forgotten password/PIN resets with a visible trail; a PIN reset revokes approved plans.
- OpenBot setup prints the agent instructions; honest `awaiting_agent` status with `report_agent_step`.

### Security
- Outside access needs the web password; proxy identity headers grant nothing; Funnel is view-only.

## [0.2.0] - 2026-11-14

### Added
- Install by an AI agent from GitHub (`uv tool install git+…`), no PyPI.
- Approval PIN for every install or removal plan, in the terminal and the web UI.
- Catalog refresh in its own process with a kernel lock.

## [0.1.0] - 2026-11-14

### Added
- MCP server, CLI and web catalog of trending MCP servers, agent skills and agent apps.
