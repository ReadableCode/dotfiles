# Deploying Configs with the Manifest

All repo-path → system-path config mappings for the public dotfiles live in
one file at the repo root: [`deploy_manifest.yaml`](../deploy_manifest.yaml).
Sibling `*_credentials` repos can contribute **overlay manifests** with the
same schema (see below). One command deploys (or dry-runs, or health-checks)
every config for the current machine, so the setup docs carry no per-app
`ln -s` / `mklink` blocks.

## Commands

```bash
cd ~/GitHub/dotfiles

# Deploy every applicable entry for this machine (idempotent - a second
# run right after a first reports zero changes)
uv run python src/deploy_configs.py

# Read-only report: current health of every entry PLUS what deploy would do
# about anything unhealthy. Exits non-zero on drift, so it can run from cron.
uv run python src/deploy_configs.py status

# Remove managed links that no manifest entry wants any more. Dry run by
# default; --apply actually deletes. See "Removing an entry" below.
uv run python src/deploy_configs.py prune
uv run python src/deploy_configs.py prune --apply

# Redraw the fleet-wide deployment map without deploying anything.
# See "The deployment map" below; a deploy does this automatically.
uv run python src/deploy_configs.py map
```

`--status` and `--dry-run` are aliases of the single `status` command. Output
is an aligned, colored table when writing to a terminal (set `NO_COLOR` to
disable colors).

## Manifest entry schema

```yaml
- name: zshrc
  repo: application_configs/bash/.zshrc   # relative to the repo root
  dest:
    darwin: ~/.zshrc                      # omit a platform to skip it there
    linux: ~/.zshrc
    windows: ~/AppData/...                # only if the app is deployed on Windows
  hosts: [ENVY, ELITEDESK]                # optional: limit to specific hostnames
                                          # (overlay manifests only, see below)
  method: symlink | none | system | copy | ingest  # default symlink; system = root-owned copy,
  owner: root:nut                         #   see "Root-owned system files" below
  mode: "0640"                            #   (quoted octal, required for system)
  reload: systemctl restart nut-monitor   #   optional, run through sudo -n after a change
  on_drift: replace | adopt               # default replace; adopt acts on
                                          # WORKTREE_HOST only, see below
  refresh: none | relink                  # default none; relink re-creates the link
                                          # when a pull changed the repo file, see below
  generated: true                         # optional: the deploy itself produces the
                                          # source (data/mcp/*.mcp.json); may be absent
                                          # in a fresh clone until the first deploy
  per_context_repo: true | acme | [a, b]  # optional: one link per repo of a context,
  extra_repos: [acme_credentials]         #   see "One entry per repo of a context"
  exclude_repos: [some-repo]
  note: free text caveat
```

Every name in a `hosts:` filter must exist in the host inventory — the
**union** of every sibling `*_credentials` repo's inventory file
(`<context>_hosts.json`) — the single source of truth for machine names. Loading fails
loudly on an unknown name, so a typo or an invented hostname can't silently
deploy to (or skip) the wrong machines. Machines with no credentials repo (and
therefore no inventory) skip the check. The unit tests also check the real
manifests against the real inventories when present.

Because each machine only clones **its own** credentials repos, `hosts:`
filters are only allowed in **overlay manifests** — an overlay travels with
the inventory that knows its names, while a filter in the main
`deploy_manifest.yaml` would fail validation on any machine that clones a
different subset (e.g. a client laptop with only its own inventory). Loading
rejects a `hosts:` filter in the main manifest with an error saying which
overlay to move the entry to; an entry whose *file* lives in dotfiles can
still deploy host-filtered from an overlay by pointing `repo:` back across,
e.g. `repo: ../dotfiles/application_configs/claude/settings.json`.

### Which overlays load

Cloning a credentials repo puts its overlay on the machine, but the overlay
only loads where the machine's inventory record is in that context: the
context whose `<context>_hosts.json` lists it, plus any the record names
under `contexts: [...]` (a personal dev box that also works in a client's
context). An opt-in overlay named after a credentials context cloned here
belongs to it (`acme_dev` to `acme`, the fold the map draws); any other
follows the context whose repos file declares it. The same record gates `clone_repos.py`'s
offers and the map's Machine view, so one declaration answers "what lands
on this box" everywhere. The deploy prints every overlay it left out and
why, and takes back what such an overlay linked before the gate existed: a
symlink at one of its destinations that points into a checkout under gitDir
is pruned with the removals; a real file or directory there is left alone. The reason this exists: elitedesk holds a client's credentials repo
only as its git hub, and that checkout alone must not deploy the context's
shell shard there. A machine no inventory lists is not
gated (every cloned overlay loads), and neither is an opt-in overlay no
repos file declares.

Entries with `method: none` are inventory-only: they document apps that
intentionally do **not** use links (e.g. nvim on Windows via
`XDG_CONFIG_HOME`, the PowerShell profile via dot-sourcing), so the manifest
is a complete inventory of deployed configs, not just a link list.

That completeness is **enforced**, not aspirational: `tests/` asserts that
every tracked file under `application_configs/` is reachable from some loaded
manifest entry — see [Payload coverage](#payload-coverage) below.

### Root-owned system files (`method: system`)

Some configs live outside the home directory and are read by a daemon's own
service user: `/etc/nut/*.conf` on the UPS pis, read by upsd and the driver as
user `nut`, and the pis' `gitpullall` timer under `/etc/systemd/system`. A
link cannot do that job. The service user cannot follow a link into a `0700`
home, and dpkg treats the path as a conffile it may replace on upgrade. So a
`system` entry places a **copy**, owned by `owner` (default `root:root`) with
the quoted octal `mode`, through `sudo -n`. The repo file stays the truth:
`status` compares content hashes and owner/mode, and a deploy re-installs
whatever differs, backing up a diverging regular file to `data/config_backups`
first like it does for links. When the content changed (a first install or a
re-install, never a mode-only fix) the entry's `reload` command runs through
`sudo -n sh -c`, which is how a pulled change reaches the running daemon.

A deploy at a terminal with a `system` row to change asks for the sudo password
once, up front, so `gitpullall` on a new machine places these with no second
command. Without a terminal nothing prompts: on a machine without passwordless
sudo the row reports `NEEDS_SUDO` and is left alone, and every failed sudo step
reports and stops that entry. `sudo` is only ever invoked for `system` rows that apply on the
machine, so a host with no such entry never runs it (elitedesk mails every
failed sudo). `system` entries take no `on_drift`, `refresh` or `windows`
dest, and prune never removes them: a dropped entry leaves its file for
someone to delete by hand, since the file is not a link back into a checkout.

### User-owned copies (`method: copy`)

A few readers resolve links and refuse a target outside their own tree. T3
Code's project icon is the case: its asset server realpaths the icon file and
serves nothing that resolves outside the workspace, so an icon linked in from
another repo shows nothing (`apps/server/src/assets/AssetAccess.ts`,
`resolveCanonicalWorkspaceFile`). A `copy` entry places a plain file owned by
the current user, with no sudo and no owner or mode. `status` compares content
hashes and reports `DIVERGED` on any difference (or a link or other non-file at
the destination); deploy backs up a diverging regular file to
`data/config_backups`, removes a link, and copies the repo file over it, so a
pulled change reaches the copy on the next deploy. A directory in the way is
reported and left alone. `copy` entries take no `on_drift` or `refresh`, and
like `system` copies prune never removes them.

### Files ingested from one machine (`method: ingest`)

An `ingest` entry runs the other way. It acts on `WORKTREE_HOST` (fuji) alone:
each deploy reads the machine's own file at `dest` and writes it over the repo
copy when the two differ. The checkout is then dirty, to be reviewed with
`git diff` and committed by hand, like the deployment map. Every other machine
skips the entry (`SKIP_HOST`), so no other checkout is ever dirtied.

The repo copy must never be overwritten by an app's defaults, so the deploy
tells a machine whose copy is the real one from a machine that has not had the
saved copy yet:

| Status | When | What deploy does |
| --- | --- | --- |
| `OK` | the two match, or there is nothing on either side | nothing |
| `NOT_DEPLOYED` | a saved copy exists, the machine has none, and the app's folder does not exist | puts the saved copy on the machine, so the app's first launch finds it |
| `DIVERGED` | they differ, and they have matched on this machine before (or nothing is saved yet) | writes the machine's copy over the repo copy |
| `UNSEEDED` | they differ and have never matched on this machine, or the app has run without writing this file yet | nothing, and says so |

`UNSEEDED` is the app having run before its saved copy was there. Quit the
app, then pick a side by entry name:

```bash
uv run python src/deploy_configs.py --seed <name>     # the saved copy goes onto this machine; its own copy is backed up
uv run python src/deploy_configs.py --record <name>   # this machine's copy is saved over the repo copy
```

Bootstrap deploys before it installs apps, so on a new `WORKTREE_HOST` every
saved copy is in place before its app first runs. That a machine's copy has
matched the saved one is noted in `data/ingest_matched/<name>`, one empty file
per entry, machine-local.

It is for a file its app rewrites on its own, where a link turns the tracked
file dirty on every machine and a deployed copy fights the app. T3 Code's
`settings.json`, `client-settings.json` and `keybindings.json` are the case:
T3 writes them after an in-app change, after an app update and when a client
pushes its shared settings. Through a link it writes into the tracked file, and
on every machine but the one that commits it git then refuses the next pull of
that file. So each machine's T3 owns its own files, and the repo copy is a
record of how fuji is set up, put back onto fuji only where the app has
never run or with `--seed`. The entries are in
the personal overlay manifest and the record is `t3code/` in
`personal_credentials`, a private repo, because `settings.json` has a field
for a provider password and the copy is taken without anyone looking at it
first. An overlay entry's `repo:` resolves against its own repo, so that is
where an `ingest` entry in an overlay writes.

`dest` may be a folder. The repo copy is then a mirror of it: every file is
written the same way (JSON in the canonical form, anything else as it is), a
file the machine no longer has is removed from the repo copy, and `.DS_Store`
is left out. The Stream Deck profiles are the case: the app keeps them in
`ProfilesV3` and rewrites them on every key edit, and the record is
`streamdeck/ProfilesV3` in `personal_credentials`, whose `streamdeck/README.md`
has the steps to put them on a new Mac. A folder ingest is refused when its
repo path is a checkout's root, because it removes files.

A `.json` file is written in the canonical form (2-space indent, sorted keys,
trailing newline, array order untouched), so an app that minifies its saves
still diffs per key; a `.json` that does not parse, and any other file, is
copied as it is. `status` reports `DIVERGED` while the repo copy is behind the
machine's file. The machine's file is never written. `ingest` entries take no
`on_drift` or `refresh`, and an `ingest` entry does not count as wanting its
`dest`, so a removals line for a link an older deploy left there still applies.

Any other copy is still refused: a plain copy nothing hashes is how a config
drifts silently, and the symlink method never falls back to one.

## Overlay manifests from sibling repos

Private configs never live in this public repo — they live in sibling
credentials repos (see
[repo_context_credentials.md](./repo_context_credentials.md)). On every run,
`deploy_configs.py` loads `deploy_manifest.yaml` first and then discovers one
optional overlay per sibling **overlay repo** (sorted for determinism):
`<context>_manifest.yaml`. Overlay entries use the exact same schema; the only
difference is that their `repo:` paths resolve against **that overlay repo's
root**, not the dotfiles root. The `{repo_parent}` placeholder always expands
to the dotfiles checkout's parent (e.g. `~/GitHub`) no matter which manifest an
entry came from.

An overlay repo is either of:

- any directory matching `../*_credentials` — `<context>` is the directory name
  minus the suffix, so `acme_credentials` contributes `acme_manifest.yaml`;
- **any other sibling repo that opts in** by declaring a manifest named after
  itself — `<context>` is the full directory name, so `acme_dev` contributes
  `acme_dev_manifest.yaml`.

The opt-in form exists because a credentials repo travels to every machine that
needs that context's secrets — including the client's own machines. Config that
must reach *some* of those machines and not others cannot be gated by that
clone, so it lives in a repo with the narrower clone set and rides that repo's
own overlay instead. Entries there still point `repo:` back across at the
credentials repo (`repo: ../acme_credentials/<file>`, with a matching
`requires:`) when the payload itself is a secret that must stay private.

Entry `name`s must be unique across **all** loaded manifests — a duplicate
fails loudly naming both manifest files. The loaded set is printed as a
one-liner at the top of every run (e.g.
`manifests: deploy_manifest.yaml + 1 overlays (acme_manifest.yaml)`).
`--manifest <file>` loads only that single file (repo paths relative to the
dotfiles root) and skips overlay discovery — a test escape hatch.

### One entry per repo of a context

Some links belong in **every checkout of a context** rather than at one path:
a context's generated MCP registration (`<repo>/.mcp.json`) is the case today.
Writing those by hand means one entry per repo, kept in step with the clone
list forever. Instead an entry names the checkout with the `{context_repo}`
placeholder and asks the loader to expand it:

```yaml
- name: acme_repo_mcp
  repo: ../dotfiles/data/mcp/acme.mcp.json
  generated: true
  dest:
    darwin: "{repo_parent}/{context_repo}/.mcp.json"
    linux: "{repo_parent}/{context_repo}/.mcp.json"
    windows: "{repo_parent}/{context_repo}/.mcp.json"
  per_context_repo: true                    # this manifest's own context
  extra_repos: [acme_credentials]           # checkouts no repos file lists
  exclude_repos: [some-repo]                # must name listed repos, or loading fails
```

The repo list is the context's **`<context>_repos.yaml`** — the same file
`clone_repos.py` offers to clone from, so adding a repo to a context puts the
links in it on the next deploy with no manifest edit. The value substituted
is the **checkout directory**: an entry's `dir` when it has one, otherwise
its `name` (`exclude_repos` names the same thing). `true` means the
manifest's own context (`acme_credentials` → `acme`; the main manifest →
`dotfiles`, which has its own `dotfiles_repos.yaml`); a context name or a list
of names reads those files instead, which is how an opt-in overlay such as
`acme_dev` targets `acme`'s repos while keeping the entry out of the
credentials repo.

At load time the entry becomes one plain entry per repo, named
`<entry>__<repo>`, with `{context_repo}` replaced in `dest` and `requires` and
the checkout itself (`{repo_parent}/<repo>`) added to `requires` — so a repo
this machine never cloned is a `SKIP_REQUIRES`, never a folder created for it.
Deploy, status, prune and the map only ever see the expanded entries. Every
`dest` must contain the placeholder (otherwise all the repos' links would land
on one path), and an `exclude_repos` name that no context declares is an
error rather than a silent no-op.

A named context whose repo is not cloned on this machine (an `acme_dev`
overlay cloned before `acme_credentials`) contributes no repos and prints one
note per run, instead of failing the whole deploy: none of its checkouts
could be linked anyway. A context repo that is cloned but has no
`<context>_repos.yaml` still fails loading.

The links are untracked in the target repos: the global git ignore dotfiles
deploys (`application_configs/git/ignore`) lists `**/.mcp.json`.

Removals files accept the same keys, so a dropped per-repo link is removed
from every checkout it reached with one line. Add `link_only: true` to a
removal when the thing dropped was a link and a real file or directory now
sits at that path (the real directory that replaced a directory link): it
is then neither removed nor reported as drift. `keep_copy: true` is for a
link whose path must go on existing, see
[Removing an entry](#removing-an-entry-and-cleaning-up-its-links).

Slash commands are per repo, like skills: each context links its commands
**one file at a time** into `{repo_parent}/{context_repo}/.claude/commands/`
of every checkout of that context (`per_context_repo`), so a thread lists only
the commands of the repo it works in. A command whose only use is in one repo
links into that repo alone. The global git ignore's `**/.claude/commands/`
keeps the links out of `git status`; a repo that tracks commands of its own is
unaffected, and a new command it adds is committed once with `git add -f`;
stage tracked command files by name or with `git add -u`, since `git add
.claude/commands` (the folder) refuses an ignored path.
`src/init_worktree.py` mirrors the links into each thread worktree. Only a
command meant for threads in any repo (the worktree commands, a review across
every personal repo) links into `~/.claude/commands`. Per-context subfolders
under `~/.claude/commands` do not work: Claude Code namespaces those, so
`/acme_x` becomes `/acme:acme_x`. This needs T3 0.1.0 or later, whose `/` menu
lists a repo's own `.claude/commands` in that repo's threads (mechanism and
version in [t3_issues.md](t3_issues.md)); before it, T3 listed only
`~/.claude/commands`.

Sources marked **`generated: true`** are produced by the deploy itself —
`src/claude_mcp.py` writes `data/mcp/<context>.mcp.json` before the plan is
built — so they are absent in a fresh clone until the first deploy; `status`
reports them as `REPO_MISSING` until then, and the manifest tests do not
require them to exist. Generation is limited to the contexts some loaded
entry actually links: a machine that clones a context's declaring credentials
repo but not the dev overlay holding its `*_repo_mcp` entry gets no file for
that context, and a stale one is removed. That keeps a client's resolved
secrets out of this checkout on the client's own machines, where the
declaration is cloned but nothing consumes it.

### Host / platform variant files

A `repo` path is resolved against variant files named `<base>.<token>.<ext>`
(single lowercase token — the repo-wide convention, see `CLAUDE.md`), in this
order:

1. **Exact hostname** — `settings.envy.json`. The short (pre-dot) hostname is
   matched case-insensitively, so host `ENVY.LOCAL` matches token `envy`
   and `MacbookProM5` matches `macbookprom5`.
2. **Platform** — `settings.darwin.json` or `settings.mac.json` on macOS,
   `settings.linux.json`, `settings.windows.json`.
3. **Bare default** — `settings.json` itself.

If neither a matching variant nor the bare file exists but variants for
*other* hosts do (e.g. `workspace.<host>.code-workspace` with no bare
`workspace.code-workspace`), the entry is skipped as `SKIP_VARIANT` — so
adding a variant file for a new host needs **no manifest change**. Context
tags (e.g. `settings.acme.json`) are never auto-resolved.

`dest` values support two placeholders:

- `{host}` — the lowercase short hostname (same token as variant filenames).
- `{repo_parent}` — the directory containing the repo checkout (e.g.
  `~/GitHub`), used for the VS Code workspace links that must live next to
  the sibling project folders they reference.
- `{context_repo}` — only in `per_context_repo` entries: the name of the
  checkout each expansion targets (see above).

## How deployment behaves

- **Destination missing** → a symlink is created pointing at the repo file.
- **Destination is already the correct link** → no-op.
- **Destination is a wrong-target or dangling link** → the stale link is
  replaced.
- **Destination is a regular file and the repo file exists** → the repo is
  the source of truth: the system file is backed up to
  `data/config_backups/<repo-relative path>.<timestamp>` (gitignored, mtime
  preserved), then **replaced** by the link. Local edits survive only in the
  backup — they are never moved into the repo working tree. Once linked,
  editing the file at the system location edits the repo file, so changes
  show up in `git status` immediately.

  **`on_drift: adopt`** flips that one case, for configs an app rewrites via
  atomic rename (write temp file, rename over the path — Electron's default
  save, used by T3 Code; VS Code instead resolves the link and writes through
  it, which is why its settings never drift). Atomic rename silently replaces
  the deployed link with a plain file holding the in-app edit, and under
  `replace` the next deploy would revert that edit to the repo copy. With
  `adopt`, when the system file is the **newer** diverging side its content is
  first copied over the repo file — dirtying the working tree so the edit
  shows up in `git status`/`git diff` to be committed or reverted, exactly
  like an edit made through a live link — and then re-linked. Deploy never
  commits. The timestamped backup still happens first, and when the **repo**
  copy is the newer side (an orphaned hard link after `git pull` on a
  no-symlink machine still holding pre-pull content) it wins as usual, so
  `adopt` cannot resurrect stale content over a pulled update.

  **`refresh: relink`** covers the opposite failure, the one a symlink hides.
  A symlink is always current on disk, so a `git pull` that rewrites the repo
  file changes what the destination reads with no drift for deploy to fix —
  `deployconfigs` reports `0 changed`. That is correct for a config read on
  demand, and wrong for one an app loaded into memory at startup and watches
  by **destination path**: writing new bytes into the repo file fires no event
  on that path, so the running app keeps serving the pre-pull copy. T3 Code's
  `settings.json` is the case that named this: the fleet pulled a corrected
  value, every machine's file was right on disk, and every running server kept
  reporting the old one until its link was re-created. With
  `refresh: relink`, deploy re-creates a correct link whose own mtime predates
  the repo file it points at (status calls that `STALE_LINK`), which is the
  path event the app is waiting for. Self-limiting: the fresh link is newer
  than the repo file, so the next deploy is a no-op. Hard-link machines never
  need it — a pull orphans the hard link and the existing `NOT_A_LINK` path
  re-links it, which is why this only ever bit symlink machines.

  **Adoption happens on one machine only**: `WORKTREE_HOST` in
  `src/deploy_configs.py` (fuji, the same host that regenerates the deploy
  map, for the same reason - it is the one checkout a deploy may dirty).
  Everywhere else an `adopt` entry deploys as `replace`: the app's rewrite is
  backed up and the repo copy re-linked, and `status` says so under the
  entry. Adopting on every machine deadlocks pulls: T3 Code rewrites its
  settings after every app update, so each machine adopts its own copy, and
  once fuji's adoption is committed git refuses to pull that file over the
  uncommitted adoption on every other machine until someone reverts it by
  hand. So in-app settings changes are made on fuji (or in the repo
  file); a change made in the app elsewhere lasts until that machine's next
  deploy. An `adopt` entry still leaves the other machines with a dirty
  checkout whenever the app writes through a live link, which is why T3's own
  files are `method: ingest` entries. No entry sets `adopt` or
  `refresh: relink`.

  Adopted `.json` payloads land in a **canonical form** — 2-space indent,
  sorted keys, trailing newline (array order untouched) — produced by reading
  and re-serializing the app's file, never by running a formatter over it. So
  the app's minified one-line saves diff per-key in the worktree, and the app
  re-minifying *unchanged* settings compares equal after normalization and is
  treated as format-only drift (normal quiet re-link), not an edit. A `.json`
  that fails to parse is adopted verbatim.
- **Destination is a regular file and the repo file does not exist** →
  first-time capture: the system file is the only copy, so it is moved into
  the repo and linked (requires `ingest_system_if_exists=True`; the CLI path
  skips it and reports).
- **Windows**: `os.symlink` works without admin when Developer Mode is
  enabled (Settings → System → For developers). If symlinks are denied
  (locked-down work machines), deploy falls back to a **hard link** — no
  admin needed on the same NTFS volume. An existing correct hard link (same
  inode as the repo file) counts as deployed and is left alone. A copy is
  **never** used — a copy has no tie to the repo at all and silently drifts.
  The hard-link caveat: `git pull` replaces file inodes, orphaning the link —
  `status` catches that (inode stops matching → `NOT_A_LINK`) and a
  re-deploy re-links it, so run `status`/deploy after pulling on those
  machines. See
  [howto_symlinks_and_hardlinks.md](./howto_symlinks_and_hardlinks.md).

## Status classifications

| Status | Meaning |
|--------|---------|
| `OK` | Symlink resolves to the repo file, or a hard link shares its inode. |
| `NOT_DEPLOYED` | Destination missing. |
| `BROKEN_LINK` | Destination is a dangling symlink. |
| `WRONG_TARGET` | Destination is a link resolving somewhere else. |
| `STALE_LINK` | `refresh: relink` entries only: the link is correct but older than the repo file it points at, so an app that cached the file still holds the pre-pull content. Deploy re-creates the link to fire the path event. |
| `DIVERGED` | `method: copy`: the copy differs from the repo file. `method: ingest`: the repo copy differs from the machine's file, and deploy writes the machine's file over it. `method: system`: the root-owned copy's content differs from the repo file, or a link or directory sits where the copy belongs. Deploy backs up a regular file, installs the repo file over it and runs the reload. |
| `WRONG_MODE` | `method: system` only: content matches but owner or mode differ. Deploy chowns and chmods in place, no reload. |
| `NEEDS_SUDO` | `method: system` only: the copy is unreadable and `sudo -n` cannot read it either. Nothing is checked or changed. |
| `NOT_A_LINK` | Regular file where a link was expected — an unmanaged file, an orphaned hard link (git replaced the inode on pull), or an app's atomic-rename save; the detail says whether its content matches the repo copy or diverges. Deploy backs it up, then replaces it with a link to the repo version — except under `on_drift: adopt`, where a newer diverging system file is first adopted into the repo working tree. |

Unhealthy rows get a second dimmed line explaining what is wrong and what
`deploy` would do about it. A one-line summary prints last (e.g.
`drift detected: 1 not_a_link, 8 ok`) and the exit code is `0` only when
everything is `OK`.

## Running it automatically

`gitpullall`, `myupdater` and `pullrepos` all run `src/refresh_machine.py`;
the commands in `.shared_aliases` and `powershell_aliases.ps1` only launch it,
and `refresh_machine.py --help` lists every step. In order: the pull
(git_puller over every sibling repo, **all** of them, since the deploy reads
overlay manifests, host inventories and payload files from the
`*_credentials` repos, not just dotfiles; `pullrepos` is this step alone), the
OS package update (`myupdater` only; packages run before the deploy so anything
an upgrade clobbers gets re-linked), `clone_repos.py`, `sync_python_envs.py`
(`uv sync --frozen` in every repo root or immediate subdirectory holding a
`uv.lock`, so each repo's own pinned tools are installed; a project that fails
to sync is reported and never stops the rest), the deploy, then
`prune --apply`. Every step runs even when an earlier one fails. A repo that
cannot be pulled (local WIP, auth) is warned about but never blocks the run:
the deploy proceeds from that repo's current, possibly stale, checkout.

The steps stream to the terminal as they always did, and a status page follows
the last one: every step with its outcome and time, then the repos that moved
(`old -> new`, commits, files) or could not be pulled, the packages that
changed version (`old -> new`), the configs linked, replaced or pruned, and
the apps installed, removed or still missing. Nothing on that page is read from
a step's output: each tool appends one tab-separated line per thing it did to
the file `$REFRESH_REPORT` names (`src/refresh_report.py` lists the kinds), so
every step keeps the real terminal and behaves exactly as when run by hand,
where the variable is unset and nothing is written. The package versions come
from the same listing taken before and after the upgrades (`brew list
--versions`, `rpm -qa`, `dpkg-query`; on Windows the plan's installed and
available versions), never from parsing a manager's output. The page fits the
terminal: a long list is cut at its share of the screen and says how many rows
are above in the log.

`gitpullall --check` is the read-only twin of the whole chain: it fetches
every repo to report which are behind, then asks each tool for its own check
(`clone_repos.py --list`, `sync_python_envs.py --check`, `deploy_configs.py
status --problems`, and prune's dry run). It writes nothing and exits 1 when
anything reported drift.

To run it from cron (add via `crontab -e` on the machine — cron jobs are
managed per-host, see `homelab_deployments.md` in the private `personal_dev`
repo's `docs/` for how the homelab manages its entries):

```cron
# Daily dotfiles drift check at 08:00; only emails/logs on failure output
0 8 * * * cd ~/GitHub/dotfiles && uv run python src/deploy_configs.py status >> ~/GitHub/dotfiles/logs/deploy_status.log 2>&1
```

## Adding a new config

1. Put the file under `application_configs/<app>/`.
2. Add an entry to `deploy_manifest.yaml` with a `dest` for each platform it
   applies to.
3. `uv run python src/deploy_configs.py status`, then deploy.

If the destination already has a live config file, deploy backs it up and
replaces it with a link to the repo version (see behavior above) — so make
sure any local edits worth keeping are in the repo file *before* deploying,
or fish them out of `data/config_backups/` afterwards.

## Payload coverage

A file stored under `application_configs/` that no entry names is the exact
drift this system exists to prevent: it is invisible to `deploy`, `status`,
the drift cron and the map, so a machine missing it still looks healthy. The
suite therefore fails when a tracked payload is reachable from no loaded
entry. Three lists in `tests/test_deploy_configs.py` define the escape
hatches, and each is checked back the other way so it cannot go stale:

| List | For | Also asserted |
| --- | --- | --- |
| `MANIFEST_FREE_PAYLOADS` | Files that are legitimately not configs — today just `hammerspoon/window_layouts.json`, which `init.lua` *writes* | Fails if an entry later starts deploying one |
| `OVERLAY_OWNED_PAYLOADS` | Public payloads whose entry has to live in an overlay because it needs a `hosts:` filter | On a machine where that overlay **is** cloned, the entry must really resolve to the file |
| — | Both lists | Every path named must still exist |

So the options for a new payload are: give it an entry, give it a
`method: none` entry with a `note:` saying how it really reaches machines, or
delete it. "Store it and copy it by hand" is not one of them — that is how a
payload ends up on exactly one machine, reproduced by copy-pasting a heredoc
out of a doc.

Coverage understands the same resolution the deployer does: a variant file
(`keybindings.mac.json`, `zshrc_local.envy`) counts for the entry that names
its bare path, and a directory entry covers everything inside it. Context tags
(`settings.acme.json`) deliberately do **not** count, because the resolver
never picks them up.


## The deployment map

Every deploy also redraws a **map of the whole fleet**: what each manifest
entry is, which machines it reaches, and the exact path it lands on. It is
built by `src/deploy_map.py` from the same `load_manifests()` + `build_plan()`
the deployer runs — executed once per machine in the host inventories — so it
can never drift from the manifests the way a hand-kept diagram would.

Two files are written, side by side:

| File | What it is |
| --- | --- |
| `deploy_map.html` | One self-contained page (no network, no build step), views: **Disk** (default), **Fleet**, **Matrix**, **Destinations**, **Machine** and **Claude** — see below. Open it straight from the repo. |
| `deploy_map.txt` | The same facts as plain text (`format_text`), the half you read in `git diff`. Each entry is a block: its manifest, source, note, filters, destinations, then one line per matrix action listing the machines (`apply ~/.zshrc: Envy Pi`, `skip_platform: Tower`). Then each machine's contexts and missing checkouts, each repo's clone state per machine, each prune candidate with its machines, and the Claude tab's commands and skills by context. A new link is a couple of added lines in one place. |

The map also applies the **clone gate**: an entry from an overlay manifest
counts on a machine only if that overlay's repo would be cloned there, so a
client laptop shows none of the other contexts' entries even though every
manifest is loaded on the machine that draws the map.

The page has a **Machine** tab: pick one host and it shows every repo the
contexts declare, with the ones `clone_repos.py` would not put there dimmed
(the reason is the hover text: not in the repos file's `hosts`, named in
`exclude_hosts`, or declared by a context the machine is not in), and that
machine's deployments with `requires:` evaluated against that clone set. It
is the one view where an absent checkout is a real skip; the fleet views
assume every checkout exists. A machine is in its own inventory's context
and in any context its inventory record lists under `contexts`, the same
rule the deploy and `clone_repos.py` gate on (see "Which overlays load"), so
the Machine view never shows more than would land. A `hosts:` filter naming
a machine is not membership; the entry stays skipped until the record lists
the context.

The views answer different questions:

- **Disk** — *where does this file on disk come from?* Source files on the
  left, the places they land on the right, clustered by the kind of place
  (`~`, `~/.claude`, and inside a checkout: claude files / secrets / other)
  rather than by machine. Two things make it a disk view rather than a fleet
  one: `{host}` stays symbolic, so `~/GitHub/{host}.code-workspace` is one node
  instead of one per machine; and sources are keyed by the **resolved file**,
  so an overlay entry pointing at `../dotfiles/...` shares a node with the
  dotfiles entry that owns it. A dashed square marks a **folder link** — a
  manifest entry whose source is a directory — and its card lists what is
  inside that directory right now, which is how you check that, say, a repo's
  Claude memories really are riding along with the link.
- **Fleet** — the original constellation: which machine receives which entry.
- **Matrix** — the entry × machine grid, colour-coded with *why* each empty
  cell is empty.
- **Destinations** — the filesystem tree the links land in, as deployed
  (per-machine paths expanded).
- **Claude** — *where did I define that command?* Every slash command and
  skill on the machine that draws the map (fuji), one section per context in
  that machine's context order (each listed even when it has none), one card
  per repo whose files define them, commands and skills apart inside each
  card, with its own commands / skills pills. A row
  names the file to edit, the manifest entry that links it, and where it is
  available: **every session** for a link into `~/.claude/commands` or
  `~/.claude/skills`, or the checkouts whose own `.claude` folder holds it.
  Two sources feed it: the manifest entries applied on fuji whose destination
  Claude reads, and what a checkout fuji clones commits in its own `.claude`
  folder with no entry (only threads in that checkout see those). A row sits
  under the context of the repo holding its file: a `<context>_<gate>` repo
  under that context even when another context's repos file declares it, any
  other repo under the context whose repos file declares it.

Every view shares the context and category pills on the toolbar. Each group
has an **all** pill: with all on, clicking a pill shows only that one, later
clicks add or remove pills, and removing the last one (or picking every pill
by hand) is all again.

An entry's context is the context that owns its manifest's repo: a
`<context>_<gate>` overlay folds into that context, and any other overlay
repo into the context whose repos file declares it, so a dev repo named
differently from its client still sits with that client.

Both files land in the **personal credentials repo**, and only when the deploy
runs on **fuji** (`MAP_HOST` in `src/deploy_map.py`) with that repo cloned:

```
~/GitHub/personal_credentials/generated/deploy_map.{html,txt}
```

Both gates are the point. The map names every machine and every context at
once, so it must never appear in a client's repo — and it must never appear in
this public one. A work machine holding only a client's credentials repo
silently skips the step (`map: personal_credentials is not cloned here -
skipped`). And every machine except fuji skips it too (`map: only fuji
regenerates the map - skipped`): the files are tracked in the personal
credentials repo, so any other clone regenerating them leaves that checkout
dirty and its next `gitpullall` aborts on the uncommitted changes. Nothing is
committed automatically; the files just change in that repo on fuji, and
`git diff` there is the review.

The map is written to be a **pure function of the manifests**, so a diff always
means the fleet actually changed:

- No timestamps, no "generated on <host>" line.
- Paths are folded back to `~`, with forward slashes, so regenerating from
  Windows and from macOS produces the same file.
- `requires:` preconditions are treated as met (`build_plan(...,
  assume_requires=True)`). A machine that is missing a checkout would really
  report `skip_requires`, but the map would then change shape depending on
  which machine happened to redraw it. Platform blocks, `hosts:` filters and
  per-host variant files *are* evaluated for real, per machine.
- Nothing is keyed by position. A matrix cell holds its destination path, not
  an index into `dests` (an index renumbered every later cell when one path
  was added), and per-host `counts` follow the `ACTIONS` order.
- The text file writes every fact once, on a line that names what it is
  about. The page's JSON holds each link several times (per entry, per
  machine, per zone, in the path tree), so a diff of it was dozens of hunks
  with no context; that is why there is no `deploy_map.json` any more. The
  per-machine totals the page shows are left out of the text, since every new
  link would change one line per machine it lands on.
- The JSON the page embeds keeps a container on one line up to
  `JSON_LINE_WIDTH` characters and opens up one child per line past that, so
  the page has no giant line.
- The personal credentials repo's `.gitattributes` marks `deploy_map.html` as
  `-diff`, so `git diff` shows the change once, in the text file.

Colours and clusters come from the data, not from a hardcoded list: the
dotfiles manifest is always the first (shared) cluster, and every other context
takes the next palette slot in alphabetical order. An overlay named
`<context>_<gate>` folds into `<context>` when that credentials repo is also
cloned, so one context stays one circle.

`--no-map` skips the redraw for a single deploy; `deploy_configs.py map`
redraws without deploying. Drawing the map is best effort — if it fails, it
prints a warning and the deploy result still stands.

## Removing an entry (and cleaning up its links)

Deploy is manifest-driven: it only ever inspects destinations that a *current*
entry names. So deleting an entry does **not** remove the link it created — the
tool simply stops looking at it, and what is left behind differs per platform:

| Platform | Link type | Left behind after the source file is deleted |
| --- | --- | --- |
| macOS / Linux | symlink | A dangling symlink — visibly broken, but nothing removes it. |
| Windows (admin / Developer Mode) | symlink | Same dangling symlink. |
| Windows (unprivileged) | **hard link** | A **real file holding the old content**. It looks valid, and a hard link has no readable target, so nothing can tell it came from deploy. |

Cleanup is therefore an explicit, committed **list of files that must not
exist**, not something inferred from the filesystem or remembered per machine.
Per-machine state would be useless here: the machine that deletes the manifest
entry is almost never the only machine holding the link, and it has no way to
reach into the others. A committed list travels with the repo, so every machine
cleans itself up on its next prune.

The list lives in a **removals file**:

- `deploy_removals.yaml` in dotfiles, and/or
- `<context>_removals.yaml` in any sibling overlay repo (discovered exactly like
  `<context>_manifest.yaml` — `*_credentials` repos, plus any sibling that opts
  in by declaring one — so a client's dead paths stay in that client's private
  repo).

Entries use the same `dest` / `requires` / `hosts` schema as a manifest entry
but carry **no `repo:` key** — the source file is already gone. `requires` still
gates on the checkout existing, so a repo a machine never cloned has no link to
prune.

So the workflow is:

1. Delete the entry from the manifest.
2. Add its `dest` to the relevant removals file.
3. `prune` (dry run) to see what would go, then `prune --apply` — or just
   deploy, which applies the removals **before** it links anything, so a
   removed link never sits where a new entry needs a real directory.

The line then stays. Nothing records which machines have pruned, and on a
machine where the path is already gone it is a no-op, so the removals files
are the standing list of what must not exist rather than a queue to drain.
A line goes only when a live manifest entry wants the
path again, and prune already defers to that.

**Retiring a link but keeping the file.** An entry with `keep_copy: true`
names a path that has to go on existing, because an app reads it, while the
link there must stop pointing into a checkout. Prune replaces the link with a
regular file holding what the link resolved to (`UNLINKED`; `WOULD UNLINK` in
a dry run). The copy is written beside the path and renamed over it, so the
path is never missing, and the file the link pointed at is not touched. A hard
link, the Windows fallback, is separated from the repo file the same way. Once
the path is a regular file nothing else shares, the entry has done its work:
it is neither a prune candidate nor reported by `status`.

The target can be deleted in the same commit that adds the removal. A machine
pulls before it prunes, so its link is then already dangling; prune asks the
checkout the link pointed into for the content git last held at that path
(HEAD's copy, or the copy from just before the commit that deleted it) and
writes that. It is what the link showed, so no machine has to refresh before
the file can go. Only a dangling link whose target was never committed has
nothing to keep and is removed.

The committed content wins even when a file sits at the deleted target again.
A running app that finds its settings gone does not wait: T3's servers saved a
fresh, nearly empty `settings.json` straight back through the dangling link
within two minutes of the pull, re-creating the deleted file as an untracked
one, and a plain copy of the link's target then handed T3 that file. So when
the checkout no longer tracks the target's path, prune takes the last
committed content and removes the file that was written back. T3 Code's three
files are retired this way, so T3 keeps its settings and stops writing into a
checkout.

**Retiring a whole checkout.** An entry with `directory: true` names a clone
under gitDir that no repos file declares any more. Prune removes it only when
nothing in it would be lost: it is a git checkout, the tree is clean, it has a
remote, no commit is missing from that remote, it holds no stash, and it holds
no gitignored files of its own (a `data/` folder, an export, a token file).
Links, environments and caches (`.venv`, `node_modules`, `__pycache__` and the
like) do not count: any clone regenerates them. A checkout that fails a guard
is left in place and printed as `SKIP` with the reason, so whoever runs the
refresh can move the files out and let the next run remove it. Prune never
asks before it removes.

Without that flag `prune` never touches a real directory. It removes a file only if a removals entry
names it, cleans up a directory left empty behind a removed file (e.g. a skill
folder), and **ignores any dest a live manifest entry still wants** — so
re-adding an entry beats a stale removals line instead of the two fighting.
It also refuses any path **inside a linked directory**: a removals line naming
a file under a folder the manifest links whole (a commands dir, a memory dir)
would resolve through the link and delete the repo file behind it, so such a
line is reported and left alone rather than trusted.
Running it twice is a no-op; already-gone paths are just reported as absent.

Pruning is deliberately a separate command: deleting files should never be a
side effect of a routine deploy. `status` still *reports* anything the removals
list still finds on disk (and exits non-zero for it) so a cron drift check
notices.

It is a separate *command*, not a separate *chore*: `gitpullall` runs
`prune --apply` as its own step after the deploy, so pulling is all any machine
needs to act on a removals line. Nothing else invokes prune implicitly;
`deploy_configs.py` with no subcommand still never deletes.
