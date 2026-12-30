# Context Credentials Repos (`*_credentials`)

A **context** is one scope of work with its own accounts, machines and
repos: the personal context, or a work context (an employer or an
engagement). Every context is set up the same way, and every rule here is
written about one context at a time: its own repos, and what it may not
carry from any other.

The public dotfiles repo holds **all the logic** and none of the secrets. Each
context gets its own private repo named `<context>_credentials`, cloned
**next to** the dotfiles checkout (e.g. `~/GitHub/personal_credentials`,
`~/GitHub/acme_credentials`). Each one acts as that context's private dotfiles
repo. Nothing context-private (names, hostnames, configs, keys) ever lives in
the public repo — every tool
here discovers the private repos generically by globbing `../*_credentials`.

## What a credentials repo contains

For a repo named `acme_credentials` (context token `acme` = the directory name
minus the `_credentials` suffix):

| File | Purpose |
|------|---------|
| `acme_manifest.yaml` | Optional **overlay deploy manifest** — same entry schema as `deploy_manifest.yaml`, but its `repo:` paths are relative to `acme_credentials/`. Loaded automatically by `src/deploy_configs.py`; see [repo_deploy_configs.md](./repo_deploy_configs.md). |
| `acme_hosts.json` | Optional **host inventory** — same schema in every context. A host record may carry `contexts: [...]`, the other contexts that machine works in (a personal dev box that also does a client's work). The record is the one membership declaration: a context's overlay manifests load, its repos are offered by `clone_repos.py` and the map draws them on a machine only when that machine's record is in the context. A checkout that sits on a box for another reason (the git hub of a credentials repo) makes it no member (the personal one is `personal_hosts.json`; there is no bare `hosts.json` fallback). |
| `acme_app_lists.yaml` | Optional **context app list** - package manager to package names (`choco: [slack]`, `cask: [slack]`), the apps only this context's machines get. Read by `src/app_lists.py`, which every installer in `scripts/` asks; loaded only where the machine's record is in the context. See [repo_app_removals.md](./repo_app_removals.md), "Context app lists". |
| `acme_mcp_servers.yaml` | Optional **MCP server declaration** - URL and env var *names* only; the generator resolves values from this repo's env file at deploy time. Stays here even though the links that register it deploy from the dev repo (below), unless this repo also reaches machines that must carry nothing agent-related: then it is `acme_dev/acme_dev_mcp_servers.yaml` (generating `acme_dev.mcp.json`) with `env_file` pointing back across at this repo's env file. |
| config payloads | The actual private files the overlay manifest links into place (client `.env` files, `configuration.json`, workspace variants, shell / ssh fragments, ...). Never anything that names an agent: see the next section. |
| anything else | Credentials, keys, notes — the repo is private, so it can hold whatever that context needs. |

Both files are optional per repo; a repo contributes only what it declares.

### When an overlay must NOT follow the credentials clone

A credentials repo is cloned on every machine that needs that context's
secrets, the client's own machines included. Config that must reach only
*some* of them therefore cannot live in an overlay gated by that clone. Any
sibling repo can carry its own overlay by declaring `<dirname>_manifest.yaml`
(and/or `<dirname>_removals.yaml`) — full directory name, no suffix dropped —
so a repo like `acme_dev` that is cloned only on personal machines gates its
entries by its own presence. Secret payloads still stay in the credentials
repo; the narrower overlay just points `repo:` back across at them with a
matching `requires:`.

This is the **standard shape for every work context**, not an exception:
the credentials repo carries no path that names Claude
and no bot-guiding markdown, and its `<context>_dev` repo holds the
slash commands, project allow lists, user-level Claude and T3 settings, and the per-repo `.mcp.json` entry, whether or not that client
allows agents on its machines. Working notes that become a repo's `CLAUDE.md`
live in the credentials repo under a neutral filename
(`<repo>_working_notes.md`); the dev overlay supplies the destination name.
A credentials repo that also reaches machines that must carry nothing
agent-related goes one step further and holds no agent-facing text at all:
the working notes (`<context>_dev/claude/working_notes/`), the MCP
declaration and the `<context>_outlookweb.yaml` account file live in the
dev repo.
See `docs/repo_philosophy.md` for the full category table.

## How the dotfiles tools consume them

- **Deploy** — `deploy_configs.py` loads `deploy_manifest.yaml` plus every
  discovered `<context>_manifest.yaml` (sorted, entry names must be unique
  across all manifests). Overlay `repo:` paths resolve against the overlay's
  own root; `{repo_parent}` always expands to the dotfiles checkout's parent.
- **Host validation** — manifest `hosts:` filters are validated against the
  **union** of every `*_credentials` inventory, so personal manifests can
  target client boxes and vice versa without any cross-references in code. A
  machine with no credentials repos skips the check.
- **Blocking a host instead of listing them** — the union is only as wide as
  what *that* machine cloned, so a client-only machine can validate names from
  its own inventory and nothing else. When the machines that should get a repo
  span two inventories, an allow list can't express it: name the exception
  instead. `<context>_repos.yaml` entries take `exclude_hosts:`, checked before
  `hosts:` and winning over it, and deliberately **not** inventory-validated
  for exactly that reason. The case it exists for: `elitedesk` holds the git
  **origin** for several credentials repos under `~/GitHub`, which looks like a
  working checkout to `clone_repos.py`, so without it that box gets offered
  every repo the context declares.
- **Commit identity**: who commits in a checkout is declared, never left to a
  machine's own git config. In `<context>_repos.yaml`, `git_user_name` and
  `git_user_email` (usually under `defaults:`) are for repos the context owns.
  The top-level `own_identity:` block, with the same two fields, is for my own
  repos: every entry whose `git_user_*` is unset or blank, the entries of
  `dotfiles_repos.yaml`, and the credentials repos themselves. Each credentials
  repo that can be on a machine without the others declares it, and they must
  agree. `clone_repos.py` writes it into each checkout's local config on every
  `gitpullall`, existing clones included, replacing a different value.
- **Shell ssh aliases** — the shell startup files build ssh aliases from every
  `*_credentials` inventory they find, so cloning a client's credentials repo
  onto a machine is all it takes to get that client's hosts.

  There is **one implementation** of that, for every shell: `src/ssh_aliases.py`
  reads the inventories and prints ready-to-eval alias definitions in the
  caller's syntax (`--format bash` / `--format powershell`; `--format json` to
  inspect the set as data). `application_configs/bash/.shared_aliases` evals the
  bash output and `application_configs/powershell/powershell_aliases.ps1`
  invokes the PowerShell output, so jump resolution, port handling, user
  selection and vnc aliases cannot drift between the two the way the old
  hand-synced `_load_ssh_hosts` / `Import-SshHostAliases` twins could. The
  script is stdlib-only, so a bare `python3` runs it at shell startup before any
  venv exists; a machine without a usable Python simply gets no ssh aliases.

  An **alias name must be a bare word** (`^[A-Za-z0-9_][A-Za-z0-9_.-]*$`) —
  these definitions are `eval`'d, so anything else raises and the generator
  exits non-zero, leaving the shell with **no ssh aliases at all** rather than
  quietly dropping the one entry. That means a bad name in a client inventory
  also costs that machine its personal aliases: deliberate, so a broken
  inventory gets fixed instead of going unnoticed. An unreadable inventory
  *file* is the softer case — it warns and only costs that context.

  vnc aliases are **derived, never declared**: each `ssh<stem>` alias on a host
  whose `os` is `macos`, `windows` or `linux` gets a matching `vnc<stem>`, so
  `sshryzenwhite` implies `vncryzenwhite` and the two lists cannot drift apart.
  The `os` gate is what keeps an android tablet or a network switch from getting
  an alias that could never connect.

  They are emitted on **every** platform. A Mac reaching a host whose server
  Screen Sharing can negotiate with (every macOS target, and any host whose
  record says `vnc_screen_sharing`) gets `open vnc://`; everything else
  launches TigerVNC's `vncviewer` (macOS by its in-bundle path, Windows and
  Linux from `PATH`), because Screen Sharing cannot reach wayvnc, which every
  Pi runs. See `docs/setup_vnc_server.md`, "Clients".

  Two optional keys tune the target: `vnc_hostname` when screen sharing answers
  on a different address from ssh (a Tailscale name), and `vnc_port` when the
  server is not on 5900 — nukbuntu's headless Xtigervnc is on `:1`, so it
  declares `5901` and its alias carries it.

### Inventory `jump:` — hosts behind a VPN another machine holds

A host record may name another host in the **same inventory** that can reach
it:

```json
{
  "name": "acme-vm-01",
  "hostname": "10.99.0.101",
  "user": "svc",
  "aliases": ["sshacmevm"],
  "jump": "sshacme"
}
```

The generated alias then carries the hop — `ssh -J user@jump:port
user@target` — so a machine that is **not** on the VPN reaches the target
through the machine that is. The hop is resolved at shell-startup time and
dropped when the alias is built **on the jump machine itself**, which is
already inside the VPN.

This deliberately keeps the chain in the inventory rather than in any
machine's `~/.ssh/config`: nothing outside the repo constellation needs
editing, every machine that clones the credentials repo gets it on every
platform, and there is one source of truth to change when an address moves.
It is the same reasoning — and the same resulting argv — as
`build_ssh_argv` in the sibling `status_board` repo (see that repo's
README), which builds its own `-J` chain for `ssh_command` panels.

Requirements are the board's: non-interactive key auth to both hops, and
`AllowTcpForwarding` on the jump host's sshd (the default, and true of
Windows OpenSSH Server).

The one thing aliases cannot cover is a tool that addresses the target by
**raw IP** and shells out to ssh itself (an rsync job pulling a cache off
such a VM) — it never sees a shell alias. For that case the same hop is
mirrored in an ssh_config *fragment*: the base `~/.ssh/config` (dotfiles
`application_configs/ssh/config`, deployed by `personal_manifest.yaml` on
personal machines only) is nothing but `Include config.d/*.conf`, and each
overlay deploys its own `~/.ssh/config.d/<context>.conf` — a client's jump
fragment lives in `acme_credentials/ssh/` but deploys from the `acme_dev`
overlay, because the hop is wrong on the client's own machines. Keep a
fragment in sync with its inventory when an address moves; the inventory
stays the source of truth.

Deploying a client's configs on a machine therefore requires exactly two
clones: `dotfiles` and that client's `*_credentials` repo. Entries whose
destinations live inside other repo checkouts should use the manifest
`requires:` precondition so they follow the clones.

## Hosting: repo on a Linux host, cloned over ssh

A credentials repo does not need a git forge. The canonical copy is a
**normal working clone in a Linux machine's repos dir** — the same pattern as
`personal_credentials` — and every other machine clones straight from it over
ssh:

```bash
# the canonical copy lives on a Linux host, e.g.
#   /home/user/GitHub/acme_credentials   (a plain working repo, not bare)

# make pushes from clones update its working tree (refused if it is dirty)
git -C /home/user/GitHub/acme_credentials config receive.denyCurrentBranch updateInstead

# on each machine that needs it
git clone user@linux-host:/home/user/GitHub/acme_credentials ~/GitHub/acme_credentials
```

Do NOT host the canonical copy on a **Windows** machine. Windows OpenSSH's
default shell is `cmd.exe`, which breaks git's server-side transport (it does
not strip the single quotes git wraps around the repo path, and the ssh URL's
absolute `/C:/...` path form is rejected by Windows git). Fixing that needs
either admin rights (registry `DefaultShell` change) or wrapper shims —
neither is acceptable here. A client machine whose repos should live on its
own hardware but is Windows-only gets its canonical hosted on the homelab
Linux box instead; Windows machines work fine as clone *clients*.

When the origin is a **laptop** that is often asleep or off-network, that only
blocks `git pull`/`push` against it — existing clones keep working fully
offline, since every clone has the complete history. Sync when the laptop is
reachable; nothing else degrades.

## Context leak check

Two contexts must never reference each other, and no work context may be
named in any repo outside its own two. `src/context_leak_check.py` enforces it
without this public repo naming anyone: each context's identifiers are derived from
its own credentials repo (the context token and its spellings, every repo and
org in `<context>_repos.yaml`, every host name and address in
`<context>_hosts.json`, `JIRA_PROJECT=` ticket prefixes from its env files,
the dev repo whose manifest targets it, and an optional
`<context>_identifiers.txt` for display names and abbreviations). Derived names
shorter than four characters are dropped as noise; a short name listed by hand
is kept and matched case-sensitively, so a two-letter abbreviation catches the
abbreviation and not a lowercase variable that happens to share its letters.
A `!name` line in the same file drops a derived name instead, for a context
token that is also an ordinary word and would flag unrelated text everywhere.

A context can also keep a `<context>_own_setup.txt`: one word or phrase per
line about my own setup (how I reach their network, my machines, my tooling).
These identify no context. They are refused in what is added to the client's
own repositories, meaning the repos that context's file declares under an org
that is not mine: the lines a branch adds (its commits past the remote default
branch, staged and unstaged edits, new files), its commit messages, and PR and
ticket text sent there. A line already on their default branch is theirs and
is never flagged, since rewording it only draws attention to it. A checkout
with no `origin/HEAD` is refused, because what the branch adds cannot be told.
`--list` prints the words.

Then:

- the personal context's own repos (`personal_credentials`, LAN-hosted, and
  `personal_dev`, GitHub-private) may name anything — the exemption is
  theirs because they are private, not because they are personal;
- a work context's credentials or dev repo may not contain any other
  context's identifiers;
- every other repo, this one included, may not contain any work context's.
  dotfiles is public, so this is absolute: no context name, repo slug, ticket prefix or
  hostname anywhere in it, scratch notes and backlog entries included.

Run `uv run python src/context_leak_check.py` for the default sweep (dotfiles
plus every credentials and dev repo), `--all` to also report on every other
sibling, `--list` to see what it derived. The same script is the
**pre-commit hook** `application_configs/git/hooks/pre-commit.context-leak`,
deployed by the overlays into dotfiles, every public personal checkout, and
every checkout of each work context, that context's own repos included
(`.git/hooks/pre-commit`, untracked by git). The personal overlay hooks every
checkout its repos files declare except a listed set of private and
third-party repos, so a new repo is hooked by default. Beside it, the
**commit-msg hook** `application_configs/git/hooks/commit-msg.context-leak`
runs `--message` on the message being recorded (comment lines and anything
below the scissors line ignored), deployed to the same checkouts: a client
abbreviation once reached a public repo through a commit message alone.
Text that leaves through an API never meets a git hook, so `src/ticket_pr.py`
runs the same rules on every title, description, comment, review and ticket
summary before it sends one (`--dry-run` included): a PR or comment follows
the target repo's rules (its owner is the context that declares the repo or
its org), a Jira ticket the rules of the context whose ticket prefix it
carries, and an unclaimed key fails closed. A squash merge makes the PR title
a commit on the default branch, which is why the title is checked. The
pre-commit hook scans only the staged content, skipping binary files, and fails closed, then
runs the repo's own pre-commit framework checks when it has a
`.pre-commit-config.yaml`, so replacing the hook `pre-commit install` wrote
loses nothing. pre-commit clones hook repos into its own cache without the
checkout's `core.sshCommand`, so the hook fetches hook repos in the checkout's
own GitHub org over ssh with that same key; a private hook repo in a work org
otherwise failed anonymously over https. No token is involved. The checker runs on the interpreter in dotfiles' own `.venv`
(deploy is `uv run` there, so every machine with the hook has it); it never
takes `python3` from `PATH`, which on Windows is the Microsoft Store alias
that only prints an install prompt and killed every commit made from VS Code.
The framework is looked up in the repo's own `.venv` first
(each worktree carries one, built from its `uv.lock` by
`src/sync_python_envs.py`). A repo with no `uv.lock` (Pipfile, requirements,
no Python project) runs it through `uvx pre-commit` instead, from uv's tool
cache; never from `PATH`, where nothing installs it. A uv project whose venv
lacks the framework, or a machine without uv, refuses the commit rather than
skipping its linters. Nothing else guards this: as a rule in an agent memory
file rather than a hook, it let two leaks reach commits anyway.
