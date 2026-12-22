---
description: Bring a fresh git worktree (T3 Code thread checkout) up to parity with its main checkout — re-create the deploy-managed gitignored links (.env, .mcp.json, .claude/settings.local.json, ...), add the worktree to this machine's open VS Code workspace, run uv sync. Never overwrites, never commits.
argument-hint: [label — optional; defaults to the ticket key in the branch name or last commit]
---

# Init worktree

Run this once in every new worktree (T3 Code creates one per thread under
`~/.t3/worktrees/<repo>/<id>`, `git worktree add` by hand makes the same
thing). A worktree shares the repo's git dir — hooks, `.git/info/exclude`,
stashes all carry over — but none of the gitignored files that make a checkout
usable, because `deploy_configs.py` links those into the **main** checkout only.

Everything mechanical is `dotfiles/src/init_worktree.py` (stdlib-only, runs
with bare `python3` before the worktree has a venv). This command is the thin
wrapper: pick the label, run it, read the report back.

## Step 1 — where am I

```bash
git rev-parse --show-toplevel
git worktree list
```

The first line of `git worktree list` is the main checkout. If the current
directory IS the main checkout, stop and say so — there is nothing to init.

## Step 2 — pick the workspace label

The worktree appears in VS Code as `│ <repo> · <label>`, directly under the
main checkout's folder (matches the hand-kept layout of the host
`<host>.code-workspace` files in the credentials repos).

The usual case: T3 Code cut this worktree from master on a placeholder branch
(`t3code/<hash>`) and **the ticket does not exist yet** — it gets created from
inside the worktree later (the context's create-ticket command). So:

- `$ARGUMENTS` given → that is the label, verbatim.
- Otherwise the script looks for a ticket key (`ABC-123`) in the branch name,
  then in the subjects of commits this branch adds on top of master (never
  master's own tip — that is whichever ticket merged last, not ours).
- No ticket anywhere → pass a **two-to-four-word description of the task** from
  the thread's opening message as `--label` (e.g. `snapshot compare tool`).
  Only if the thread has not said what it is for yet, ask. Do not fall back to
  the bare directory name; `t3code-ff3b06a8` in the sidebar helps nobody.

Re-running later is safe and expected: once the ticket exists, run the command
again (or `--label ACME-1234`) and the entry is **relabeled in place**.

## Step 3 — run it

`dotfiles` is a sibling of the main checkout, so resolve it from there rather
than assuming `~/GitHub`:

```bash
MAIN=$(git worktree list --porcelain | head -1 | cut -d' ' -f2-)
python3 "$(dirname "$MAIN")/dotfiles/src/init_worktree.py" --label "<label>"
```

Add `--dry-run` first if anything about the worktree looks unusual (files
already present, unexpected main checkout). Flags: `--no-workspace`,
`--no-sync`, `--remove` (leaving, see Step 5).

What it does, in order (every step is idempotent, so re-running after the
ticket is created only relabels the workspace entry):

1. **Local-only links** — every gitignored symlink in the main checkout (the
   top level, `.claude/`, and deeper ones such as a monorepo's
   `apps/<name>/.env`) is re-created in the worktree with an
   **absolute** target (the main checkout's `.env` is a relative link into the
   sibling credentials repo, which would dangle from two directories away). A
   plain-file `.env` is copied. Existing paths are never overwritten: a
   different file or target is reported as `conflict` and left alone (exit 1).
   The one exception is a link whose target no longer exists (the main
   checkout's link moved to a new source since the worktree was set up): it
   holds nothing, so it is pointed at the new target and reported `relinked`.
   Remaining gitignored top-level files (OAuth tokens, `.pem` keys, reports)
   are printed as `not mirrored` — carry those by hand if the task needs them.
2. **VS Code workspace** — inserts the folder entry into each of this host's
   workspace files that lists the main checkout: `<repo_parent>/<host>.code-workspace`,
   the deploy-managed link next to the checkouts, and every one-context
   `<host>-<name>.code-workspace` beside it (one line per file). A file where
   the repo is absent or commented out is skipped, so the worktree lands only
   in the workspace of its own context. VS Code watches those
   files, so the folder shows up in the open window immediately with no
   reload. Idempotent by path. Each is a **tracked** credentials-repo file
   (`personal_credentials/vscode/...` or the client's), so this leaves that
   repo dirty on purpose.
3. **Sibling sources** — a repo whose `pyproject.toml` installs another checkout
   by relative path (`[tool.uv.sources] lib = { path = "../lib" }`) gets that
   same relative path linked beside the worktree to the main checkout's
   sibling, so `uv sync` resolves it from the worktree too. Never overwritten;
   a different target is a `conflict`. `--remove` drops the link with the last
   worktree of the repo that names it.
4. **`uv sync`** — when the worktree has a `uv.lock`; each worktree gets its own
   `.venv`.

## Step 4 — report

Print the script's table back compactly: what was linked/copied, what was
`not mirrored`, the sibling source links, the workspace status, the uv result. Call out any `conflict`
line explicitly — that is the one case that needs a human decision.

If the workspace line says `no workspace file`, this host has no
`<host>.code-workspace` variant deployed yet — see `dotfiles/docs/setup_vscode.md`.
`skipped, repo not in this workspace` is expected on any workspace that does
not hold this repo or has it commented out. If every line says it, the main
checkout is in no workspace on this host; add it by hand first.

## Step 5 — do NOT commit; leaving a worktree

- Never commit the workspace-file change. It is Jason's credentials repo; the
  entry is meant to be dropped again when the worktree goes.
- Teardown is its own command: **`/remove_worktree`**, run from inside the
  worktree as the last tool call of the turn. It drops the workspace entry
  again, removes the worktree, fast-forwards the main checkout and deletes
  the branch once its work is on the default branch and its remote branch is
  gone, refusing whenever the worktree holds work that exists nowhere else.
  Do not tear a worktree down by hand here.
