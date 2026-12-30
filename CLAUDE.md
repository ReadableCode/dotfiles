# CLAUDE.md

Guidance for Claude Code (and other AI agents) working in this repository.

## What this repo is

Personal **dotfiles + cross-machine configuration management**. It stores app
configs, OS package lists, setup docs, and a set of Python/Go/shell utilities
used to sync configs and pull data from various devices and services. It targets
many environments: Linux, Windows (PowerShell/choco/winget), macOS (Homebrew),
WSL, Android (Termux), Raspberry Pi, and iPad/Pythonista.

There is no single "app" — it's a toolbox. Most entry points are individual
scripts under `src/` and `scripts/`.

This repo is cloned onto **every** machine, including work machines, so
anything needed at any job must live here (portable tooling like
`ticket_pr.py` is here on purpose); anything
context-specific lives in that context's sibling `*_credentials` repo (secrets,
inventory, declarations, client payloads) or, if it names Claude or guides an
agent, in that context's `<context>_dev` repo (`personal_dev` for the
personal context; each work context has its own), and recurring homelab jobs live in
that same `<context>_dev` repo. See
`docs/repo_philosophy.md` before proposing to move something out.

## Repository layout

| Path | Purpose |
|------|---------|
| `src/` | Python utilities: the deploy pipeline (`deploy_configs.py`, `deploy_map.py`, `claude_mcp.py`), the calendar / Gmail tools, the stdlib-only helpers the shells call at startup, and the data pullers. One paragraph per tool in **Tool index** below; shared helpers come from the `readable-utils` package, `src/utils/` holds only dotfiles-specific modules. |
| `scripts/` | Standalone shell / PowerShell / AHK scripts for install & maintenance tasks. |
| `application_configs/` | Source-of-truth dotfiles for bash, zsh, nvim, tmux, vscode, zed, git, claude, etc. |
| `app_lists/base_app_lists.yaml` | Package lists per manager (brew, cask, apt, dnf, flatpak, choco, winget, termux, msys2): what every machine of a platform gets. A context's own apps live in its `<context>_app_lists.yaml`, same format (see `app_lists.py`). |
| `app_lists/` | Prose notes for the installs a list cannot express (`linux_apps_non_apt.md`, `mac_apps_non_brew.md`). |
| `go_apps/` | Small Go tools: `git_puller` and the syncthing cleanup, both committing prebuilt binaries. |
| `docs/` | Setup/how-to docs (one per topic), indexed in `docs/README.md`. |
| `tests/` | pytest suite: one `tests/test_<tool>.py` per tool; `tests/test_utils/` holds shared helpers. |
| `pythonista/` | iOS Pythonista scripts. |

## Tool index (`src/`)

Each tool has a doc under `docs/` (the `repo_*` and `setup_*` families); this
is the one-paragraph orientation so an agent knows which file to open.

- **`deploy_configs.py`** — deploys configs from `deploy_manifest.yaml` plus
  overlay manifests (`<context>_manifest.yaml`) discovered in sibling
  `*_credentials` repos and in any sibling repo that opts in by declaring one
  named after its own directory (`<dirname>_manifest.yaml`), which is how a
  work context's `<context>_dev` repo gates agent tooling by a clone narrower than
  the credentials repo's. An entry marked `per_context_repo` expands at load
  time into one link per repo in that context's `<context>_repos.yaml` (the
  per-repo `.mcp.json`, `.env` and allow-list links, and the slash commands
  and skills). A command links into each checkout's `.claude/commands`, and
  into `~/.claude/commands` only when it is meant for threads in any repo
  (`docs/repo_deploy_configs.md`).
  A `method: system` entry is a root-owned copy outside the home
  (`/etc/nut/*.conf` on the UPS pis), placed through `sudo -n`, checked by
  content hash and owner/mode, with a `reload:` command run after a change;
  a `method: copy` entry is a user-owned copy; a `method: ingest` entry
  acts on fuji only: it copies the machine's own file or folder into the repo
  to be committed by hand, puts the saved copy on a machine the app has never
  run on, and touches neither when they differ and have never matched there
  (`UNSEEDED`, settled with `--seed` or `--record`). It is for T3 Code's
  settings and keybindings and the Stream Deck profiles, which their apps
  rewrite themselves: the personal overlay keeps those records in
  `personal_credentials/t3code/` and `personal_credentials/streamdeck/` and
  this repo holds no copy; everything else is a link. A removals line with `keep_copy: true` replaces a retired
  link with a regular file of the same content instead of deleting the path,
  taking the content from git history when the link's target is already gone.
  Manifest `hosts:` names must exist in the union
  of the `*_credentials` inventories (`<context>_hosts.json`). An overlay loads only where the
  machine's inventory record is in its context (its own inventory or the
  record's `contexts:` list); a checkout held for another reason, such as
  elitedesk hosting a client's git hub, deploys nothing. Doc:
  `docs/repo_deploy_configs.md`.
- **`deploy_map.py`** — redraws the fleet-wide deployment map (every entry x
  every machine, interactive page plus the same facts as diffable text) from
  those same plans on every deploy, into `generated/deploy_map.{html,txt}` in the personal
  credentials repo - only on host `fuji` (`MAP_HOST`, which is
  `deploy_configs.WORKTREE_HOST`, the one machine a deploy may leave with a
  dirty checkout; `on_drift: adopt` and `method: ingest` act there only for
  the same reason - any other machine writing tracked files blocks its own
  next pull).
  Its Claude tab lists every slash command and skill on fuji by context,
  with the file that defines each and where it is available.
  Template `templates/deploy_map.html`; both must stay context-agnostic
  because the rendered map names every machine and client at once.
- **`claude_mcp.py`** — generates one `data/mcp/<context>.mcp.json` per
  declaring context at the start of each deploy from every cloned sibling
  repo's `mcp_servers.yaml` / `<dirname>_mcp_servers.yaml` (same opt-in rule
  as overlay manifests; `--print` names every repo scanned). Each context's
  overlay then links its file into that context's checkouts as
  `<repo>/.mcp.json`, so a session registers only its own context's servers
  (one shared `~/.mcp.json` would load every context everywhere).
  Only contexts some loaded entry links get a file: a machine holding a
  context's declaration but not the overlay that consumes it generates
  nothing for it.
  `{repo_root}` / `{repo_parent}` tokens and `env_secrets` / `bearer_secret`
  var names resolve at generate time, which is why no per-host payload exists. Doc:
  `docs/setup_google_mcp.md`.
- **`google_mcp.py`** — stdio MCP server exposing one context's Google
  Calendar, Gmail (mailboxes from `<context>_googlemail.yaml`) and Drive
  (`<context>_googledrive.yaml`, token minted by its own `--auth`) to Claude
  Code with read/write scope. Exists because the hosted claude.ai connectors
  die under `CLAUDE_CODE_USE_BEDROCK=1`; a local stdio server is
  provider-independent. dotfiles holds the code but declares no instance -
  each context's credentials repo declares its own, pinned with `--context`
  (e.g. `acme_google`), so every registered server is labeled by context and
  reaches only that context's accounts. OAuth refresh is shared with the
  calendar board via `src/utils/google_oauth_tools.py`; nothing in that
  process may print to stdout or the JSON-RPC protocol breaks.
- **`mac_mcp.py`** - stdio MCP server over the local copies Mail.app,
  Calendar.app, Messages, Notes and Reminders keep on a Mac, so any account signed in to
  Internet Accounts is reachable without an OAuth app of our own (the fix for
  tenants that block consent). Read-only SQLite (`mode=ro`) for mail, texts,
  notes, reminders and calendars, recurring series expanded from their stored rules; calendar
  writes go through Calendar.app over AppleScript, and reminders are added through the
  `Add Reminder` shortcut (`application_configs/shortcuts/add_reminder.plist`). Same per-context pinning as
  the Google server: each credentials repo declares `<context>_mac` and lists
  its addresses in `<context>_macaccounts.yaml`. Needs Full Disk Access on the
  app launching Claude. Readers in `src/utils/macmcp_tools.py`. Doc:
  `docs/setup_mac_mcp.md`.
- **`outlook_web_mcp.py`** - stdio MCP server over one Exchange mailbox and
  calendar through the Outlook on the web tab signed in in a browser profile,
  for a tenant that blocks consent once the account is no longer in Mail.app.
  Runs JavaScript in the tab over AppleScript and calls the Outlook REST API
  with the page's own token, which never leaves the browser. Same tool names
  as the mac server's mail and calendar tools. Each context declares
  `<context>_outlook_web` and names the account in `<context>_outlookweb.yaml`,
  found in its credentials repo or in an overlay repo cloned beside it.
  Code in `src/utils/outlookweb_tools.py`. Doc: `docs/setup_outlook_web_mcp.md`.
- **`calendar_board.py`** — calendar TUI: Google Calendar and Outlook-on-the-web
  (Microsoft Graph) accounts as side-by-side day columns with attendance
  badges and cross-source overlap flags; sources from
  `<context>_calendarboard.yaml` in the same repos. Secret resolution in
  `src/utils/secret_tools.py`. Doc: `docs/setup_calendar_board.md`.
- **`gmail_filters.py`** — makes a Gmail account's filters match
  `<context>_credentials/<context>_gmail_filters.yaml` (file is the source of
  truth; `plan` / `apply` / `backfill`; refuses to run unless Gmail's profile
  matches the yaml's `account:`; never adds SPAM/TRASH, never deletes a label
  or a message; multi-label entries expand into several filters). Doc:
  `docs/repo_gmail_filters.md`.
- **`ssh_aliases.py`** — the single ssh/vnc alias generator for every shell:
  reads the `*_credentials` host inventories and prints alias definitions in
  the caller's syntax (`--format bash` / `--format powershell`), which
  `.shared_aliases` and `powershell_aliases.ps1` eval at startup. Stdlib-only
  so a bare `python3` runs it before any venv exists. Doc:
  `docs/repo_context_credentials.md`.
- **`updater_policy.py`** — same stdlib-only contract; resolves the current
  host's `updater` block (release ceiling, cadence, check scripts) from the
  inventories for `scripts/my_updater.sh`. Host entry only, no group/context
  defaults. Doc: `docs/setup_linux_workstation.md`.
- **`init_worktree.py`** — same contract; brings a fresh git worktree (T3
  Code makes one per thread under `~/.t3/worktrees/<repo>/`) up to parity
  with its main checkout: re-creates the deploy-managed gitignored links with
  absolute targets, adds a folder entry to each of this host's workspace files
  (`<host>.code-workspace` and every one-context `<host>-<name>.code-workspace`)
  that lists the repo, so a worktree lands only in its own context's window,
  runs `uv sync`. `--remove` is the teardown twin: it fetches, drops the
  workspace entry, removes that one worktree, fast-forwards the main
  checkout's default branch and deletes the branch once its work is on the
  default branch and its remote branch is gone, refusing whenever the
  worktree holds work that exists nowhere else.
  Wrapped by `/init_worktree` and `/remove_worktree`
  (`application_configs/claude/commands/`, deployed by the personal and dev
  overlays like every other user-level Claude file, so a client machine that
  must carry no Claude-named path never gets it). Doc:
  `docs/repo_init_worktree.md`.
- **`sweep_worktrees.py`** — the other half: the leftovers from threads that
  ended without tearing their worktree down. One row per directory under
  `~/.t3/worktrees` matched against T3's own thread state
  (`~/.t3/userdata/statev2.sqlite` through `t3_state.py`, opened read-only while the app runs):
  `settled` / `deleted` / `orphan` are candidates, `active` and `unsettled` are
  sent back to their own thread, `unknown` (no state db) is never a candidate.
  Removal is `init_worktree.teardown` called once per agreed path, so there is
  one teardown implementation and this tool has no delete of its own. Wrapped
  by `/sweep_worktrees`. Doc: `docs/repo_init_worktree.md`.
- **`t3_state.py`** — the one reader of T3 Code's private state
  (`~/.t3/userdata/statev2.sqlite`, read-only): each worktree's thread and
  its verdict (`active` / `unsettled` / `settled` / `deleted`), and the
  project whose workspace root is a folder. The older `state.sqlite` beside
  it is frozen, so nothing may read it. Used by `sweep_worktrees.py`, and run
  with a folder by `/spawn_thread_worker` to get that project's id in one
  line instead of listing every project.
- **`context_leak_check.py`** — refuses one context's identifiers inside
  another: derives each context's identifiers from its own credentials repo
  (so this file names none), forbids them in every other repo, and forbids
  any other context's in a work context's own two repos. In a client's own
  repository it also refuses the context's own-setup words
  (`<context>_own_setup.txt`) in the lines a branch adds, and in commit
  messages, PRs and tickets sent there. Also the pre-commit hook
  the overlays deploy into those checkouts. Doc:
  `docs/repo_context_credentials.md`, "Context leak check".
- **`app_removals.py`** — the app-list twin of `deploy_configs.py prune`:
  uninstalls the packages `app_removals.yaml` (plus each overlay repo's
  `<context>_app_removals.yaml`) says must not be installed, one prompt per
  package after the manager's own dry run. Deliberately an explicit committed
  list and not the negation of the app lists: those name what should be
  installed, so "absent from the brew list" would propose uninstalling every
  dependency nobody named. A package an app list still names is never a
  candidate, so re-adding beats a stale removal line. A `capability` entry
  retires a Windows optional feature, and `replaced_by:` holds a removal back
  until its replacement is installed. On Windows it also finds the same app
  installed twice (one winget id listed twice) and offers the copy no app
  list owns without any line, the way `clone_repos.py` offers a repo, and
  offers to reinstall through choco an app a choco list names that was
  installed another way (never a browser web app, never a package choco does
  not carry; a per-user copy is uninstalled without admin, and the taskbar
  pins the reinstall costs are offered back). Step 7
  of `refresh_machine.py`, `--packages` only, so myupdater and not every
  gitpullall. Doc: `docs/repo_app_removals.md`.
- **`app_lists.py`** — the one answer to "what should this machine have" per
  package manager: `app_lists/base_app_lists.yaml` plus each member overlay repo's
  `<context>_app_lists.yaml` (manager -> package names, one parser, same
  membership gate as the overlay manifests), so a client's cloud CLI and chat
  app install only on that client's machines. An entry can carry `hosts:`,
  and an apt entry `wsl: true`: on WSL only those apt entries apply. Every
  installer in `scripts/` gets its names from `--packages <manager>`, and
  `app_removals.py` protects the union.
  `--missing` lists what the lists name and the managers do not report
  installed, which myupdater prints in its closing summary. An app ignored
  at an installer's per-app question is written to
  `~/.dotfiles_ignored_apps` on that machine and never offered there again;
  each run that leaves one out names the file. `installmissing` offers those
  too, and a yes takes the app's line out of the file (`--unignore`). On
  Windows it also plans the
  upgrades (`--upgrades winget|choco`, read by `scripts/my_updater.ps1`): winget
  upgrades only what a winget list names, neither manager goes to a version
  already installed or touches an app `app_upgrade_holds.yaml` names, and
  `--elsewhere` keeps the choco installer from offering an app installed
  another way. Doc:
  `docs/repo_app_removals.md`, "Context app lists".
- **`clone_repos.py`** — offers to clone every repo the cloned contexts'
  `<context>_repos.yaml` files declare for this machine; run by gitpullall
  between the pull and the deploy, and on elitedesk by its declared
  crontab (`--yes`, no prompt) since nobody runs gitpullall there. The same
  run sets who commits in every existing checkout, from those files' git_user_*
  and `own_identity`; a machine's own git config never decides it.
- **`sync_python_envs.py`** - runs `uv sync --frozen` in every uv project under
  gitDir (a repo root, or an immediate subdirectory of one, holding a
  `uv.lock`), so each repo's own pinned formatters, linters and type checkers
  are installed and the editor runs those instead of bundled copies; run by
  gitpullall and myupdater right after the clone step, and by bootstrap;
  `--check` is its read-only probe.
  Repos without a `uv.lock` are skipped and the lock is never rewritten.
- **`refresh_machine.py`** - the one implementation of `pullrepos`,
  `gitpullall` and `myupdater` on every platform: pull every repo, upgrade OS
  packages with `--packages` (`scripts/my_updater.sh` or `my_updater.ps1`),
  clone, sync envs, deploy, prune, offer the `app_removals.py` uninstalls
  (`--packages` only), offer the app_lists installs (`--packages` only:
  one "go through them?" per package manager, then a question per app, and
  everything chosen installs after the last answer; `installmissing` is that
  offer alone with the ignored apps asked about too), and the AutoHotkey fix
  on Windows. The shells wrap it as
  `pullrepos` / `gitpullall` / `myupdater` / `installmissing`, one flag each. A step whose tool is missing offers to install it with
  `scripts/bootstrap.sh --only <tool>` (terminal only - an unattended run
  still just reports), so a tool has one installer and a fresh box can
  bring itself up. Both
  shell profiles only launch it, so its `--help` is the one description of the
  steps. `--check` is the read-only twin: it fetches every repo to report what
  is behind and asks each other tool for its own check, writing nothing. The
  steps stream as they run and a status page follows the last one, drawn by
  **`refresh_report.py`** from the report file (`$REFRESH_REPORT`) every step
  appends to, never from a step's output, so each tool keeps the real
  terminal and runs unchanged on its own. Stdlib-only; its step headers and tldr-style help page come from
  **`terminal_style.py`**, whose terminal-navy tokens copy
  `readable_utils.design_tokens` (a test keeps them equal). A help page lives
  in the tool that does the work, never in a shell alias. To apply pushed
  changes on another Linux or Mac machine, run
  `ssh <host> 'python3 ~/GitHub/dotfiles/src/refresh_machine.py </dev/null'`:
  with no terminal it skips every prompt. Never run its steps there one by one.
- **`vnc_connect.py`** — what the `vnc<host>` aliases actually run. Launches
  TigerVNC at `host::port` (the doubled colon matters: TigerVNC reads a single
  one as a display number) and, when the viewer is missing, offers to install
  just that package with the platform's own manager rather than failing with
  `command not found`. The app lists are not consulted: they gate what a
  refresh offers on its own, and a command someone typed may install the one
  thing it needs. The whole-list offer is `myupdater`'s. Stdlib-only like
  `ssh_aliases.py`, one file for every platform. TigerVNC and not the native
  client because wayvnc offers only VeNCrypt/RSA-AES/RA2 and macOS Screen
  Sharing speaks neither. Doc: `docs/setup_vnc_server.md`, "Clients".
  A host whose record carries an rdp `remote_desktop` block gets FreeRDP
  instead (`--rdp <name>`), its whole command line on stdin and the
  certificate pinned by fingerprint: GNOME on Wayland shares its live session
  only through gnome-remote-desktop, whose VNC side no viewer here can use.
- **`remote_desktop_credentials.py`** - step 5b of `refresh_machine.py`: on a
  host whose record has that block, writes the RDP username and password
  (from the context's env file) to the keyring through `grdctl`, the one part
  of gnome-remote-desktop no deployed file can hold. Its settings and
  certificate are manifest entries. `--check` is read-only. Doc:
  `docs/setup_vnc_server.md`, "GNOME session sharing".
- **`rustdesk_server.py`** - step 5d of `refresh_machine.py`: on a host whose
  record has a `rustdesk` block, ensures `direct-server` and
  `direct-access-port` under `[options]` in RustDesk's own `RustDesk2.toml`,
  leaving every other key alone. A tool and not a deployed link because
  RustDesk rewrites that file itself, beside its runtime state (`nat_type`,
  `serial`, `local-ip-addr`). Direct IP is the point: the phone connects
  straight to the host, so RustDesk's public ID and relay servers are never in
  the path. The permanent password is machine-local and in no repo, like
  `~/.vnc/passwd`. Only the host that answers declares the block, so the
  portable Macs stay clients. Stdlib only. `--check` is read-only. Doc:
  `docs/setup_rustdesk.md`.
- **`tailscale_routes.py`** - step 5c of `refresh_machine.py`, and the
  crontab line on a server with no refresh loop: on a host whose record has
  a `tailscale.advertise_routes` list, hands it to
  `scripts/tailscale_subnet_router.sh`, which advertises those routes with
  accept-routes off and changes nothing when they already match. Tailscale
  keeps routes only in its own state, so no deployed file can hold them; the
  plain-bash script is the one implementation, also copied to hosts with no
  checkout. Stdlib only. `--check` is read-only. Doc:
  `docs/setup_tailscale.md`, "Subnet routers".
- **`fleet_check.py`** - asks every ssh-reachable machine in the inventories the
  same read-only question at once (default `gitpullall --check`) and prints one
  row per host: ok, drift, unreachable, failed, or no command. Hosts and their
  ssh lines come from `ssh_aliases.py --format hosts`, so jumps, ports and users
  stay defined once; each host's full answer lands in `~/logs/fleet/`. Nothing
  is ever applied across the fleet, and the machine it runs on is skipped.
- **`chrome_bookmarks.py`** — saves the personal Chrome profile's bookmarks
  into `personal_credentials/bookmarks/` as an editable JSON plus the HTML to
  re-import through the Bookmark Manager and a dateless outline to read and diff, collapsing the duplicate folders
  Chrome Sync leaves when a device reconnects. Doc:
  `docs/repo_chrome_bookmarks.md`.
- **`shortcuts_export.py`** — saves every Shortcuts.app shortcut on this Mac
  into `personal_credentials/shortcuts/` as one XML plist each (the same dict
  a `.shortcut` file holds), read-only on the library at
  `~/Library/Shortcuts/Shortcuts.sqlite` (needs Full Disk Access on the app
  running it), and removes the plist of a shortcut no longer in the library.
  `--sign <plist> <out.shortcut>` turns one back into a file Shortcuts imports
  by double-click, through the system `shortcuts sign`.
- **`src/utils/`** — dotfiles-specific modules only: `inventory_tools`,
  `secret_tools`, `calendarboard_tools`, `google_oauth_tools`,
  `googlemcp_tools`, `macmcp_tools`, `mcp_tool_errors` (the one wrapper both
  stdio MCP servers register their tools through, so an anticipated failure's
  reason reaches the model), `mcpservers_tools`, `taskbar_tools`. Shared helpers come from the
  **`readable-utils`** package (github.com/ReadableCode/readable_utils), a uv
  git dependency pinned to a tag - no vendored copies. Homelab-only jobs
  (Bitwarden backup, Home Assistant/router pulls, log rotation) live in the
  sibling `personal_dev` repo, not here. The status board TUI lives in
  the sibling `status_board` repo.

Cron is **not** managed here. A host with scheduled jobs declares them in the
repo that owns that host's deploy, and that repo's deploy script installs the
file verbatim — see `homelab_deployments.md` in the private `personal_dev`
repo's `docs/`. This repo holds no crontab snapshots.

## Python environment & tooling

This project uses **uv** (Python 3.10, pinned in `.python-version`).

```bash
uv sync                      # install deps from pyproject.toml / uv.lock
uv run python src/<script>.py
```

Lint / format / type-check (all config in `pyproject.toml`):

```bash
uv run ruff format .         # the formatter; line-length 120
uv run ruff check --fix .    # lint + import sorting
uv run mypy .                # ignore_missing_imports = true
```

`ruff` is the formatter, the linter and the import sorter; there is no
`flake8`, `isort`, `.flake8` or `.isort.cfg`. The pre-push hook runs the
`--check` forms of these plus `pytest`; see `docs/howto_formatting.md`.

## Tests

One suite: **`tests/`** — fast unit tests, no external deps or credentials
(`testpaths` in `pyproject.toml`), so a plain run is always safe.

```bash
uv run pytest
```

Path setup lives in the repo-root `conftest.py`; don't re-add per-file
`sys.path` hacks.

## Conventions

- Keep platform-specific things in their existing buckets (e.g. a new package
  goes under the right key of `app_lists/base_app_lists.yaml`; a new config goes under
  `application_configs/<app>/`).
- **Config variant naming**: host-, platform-, and context-specific configs use
  the suffix scheme `<base>.<token>.<ext>` with a single lowercase token —
  e.g. `workspace.elitedesk.code-workspace` (host),
  `barrier_config.ryzenwhite.sgc` (host), `settings.mac.json` (platform),
  `settings.acme.json` (context tag for a client/company; compound tags use
  underscores inside the token, e.g. `settings.acme_cloud.json` — such
  company-tagged variants live in that client's `*_credentials` repo, not
  here).
  `src/deploy_configs.py` auto-resolves manifest `repo` paths in the order
  **exact hostname → platform → bare default** (hostname matching is
  case-insensitive on the short pre-dot name, so host `ENVY.LOCAL`
  matches token `envy`; platform tokens are `darwin`/`mac`, `linux`,
  `windows`). Context tags are never auto-resolved — they are deployed by
  hand or via a host-filtered manifest entry.
- **Every UI, TUI or web, follows the readablecode "terminal navy" design
  system** (sibling repo `style-terminal-navy`, `STYLE.md` is the spec):
  navy surfaces (bg `#0d1420`, cards `#121b2a`), monospace, lowercase
  labels, `//` section headers with the slashes in `#56d364`, green accent
  `#2ea043` / bright `#56d364`, amber highlights `#b8860b` / `#e3b341`,
  hairline borders, no shadows. Python TUIs take the tokens and the Textual
  theme from `readable_utils.design_tokens`; the stdlib-only tools in `src/`
  take them from `src/terminal_style.py`. Never a terminal-palette colour
  number: those are
  whatever the user's terminal profile says. Printable documents (notes,
  forms, anything meant for paper) are the exception: light background, dark
  text.
- A manifest or payload change takes effect only after
  `deploy_configs.py deploy`. When I ask for a change to work on this machine,
  that deploy is part of it; "no commits yet" never means no deploy is needed.
- `<context>_hosts.json` is `{"hosts": [...]}`, a list of records keyed by
  `name` (with `hostname`, `user`, `aliases`, `contexts`). Read one with
  `jq '.hosts[] | select(.name=="X")'`.
- Drive the running Hammerspoon with `hs -c '...' </dev/null` or
  `hs -s <<'EOF'`; with stdin left open the call never returns.
- New docs: add a `docs/<prefix>_<topic>.md`, one topic per file, using one
  of the existing prefix families (`repo_`, `setup_`, `howto_`, `plan_`) and
  add it to `docs/README.md`. A doc that describes the homelab itself (hosts,
  addresses, access, deployments, drives) goes in `personal_dev/docs/` as
  `homelab_<topic>.md`, never here: this repo is public.
- `docs/setup_*.md` read start to finish as the steps to set up a machine:
  say what is needed and when (install X if you want it and have N GB free),
  never a log of what happened on a machine and the change it led to. Machine
  names are fine; only client names are private.
- Match the style of nearby code; `uv run ruff format .` settles layout and line
  length (120), so match intent and naming rather than hand-wrapping.
- **Commit messages**: plain lowercase description of the change, matching the
  existing `git log` style ("update t3 setup", "improve deploy harnesses").
  No scope/app-name prefixes ("t3code:", "feat:", tool names): a prefix reads
  like the app branded the history.
- Don't commit secrets. `.env` and credential files are gitignored — keep them
  that way.

## Working in a Claude Code web/cloud session

- The container is ephemeral and starts from a fresh clone — commit and push
  anything worth keeping.
- Default workflow here: develop on a feature branch, commit, push that branch.
  Do **not** push to `master` and do **not** open a PR unless explicitly asked.
- Network access depends on the session's network policy; package installs or
  external API calls may be blocked.
