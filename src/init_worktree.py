#!/usr/bin/env python3
"""Bring a fresh git worktree up to parity with its main checkout.

T3 Code (and ``git worktree add`` by hand) gives every thread its own checkout
under ``~/.t3/worktrees/<repo>/<id>``. A worktree shares the repo's git dir -
hooks, ``.git/info/exclude``, stashes - but NOT the gitignored files that make a
checkout usable, and those are exactly the ones ``deploy_configs.py`` links into
the main checkout only (``.env``, ``.mcp.json``, ``.claude/settings.local.json``,
``configuration.json``, ...). This script closes that gap for one worktree:

    python3 ~/GitHub/dotfiles/src/init_worktree.py                 # from inside the worktree
    python3 ~/GitHub/dotfiles/src/init_worktree.py --label ACME-1234
    python3 ~/GitHub/dotfiles/src/init_worktree.py --remove        # leaving: tear this worktree down

1. **Local-only links.** Every symlink in the MAIN checkout that git ignores (the
   top level, ``.claude/``, and deeper ones such as a monorepo's
   ``apps/<name>/.env``) is re-created in the worktree, pointing
   at the same ABSOLUTE target (the main checkout's ``.env`` is a relative link
   into the sibling credentials repo, which would dangle from a worktree two
   directories away). A plain-file ``.env`` is copied instead. Nothing in the
   worktree is ever overwritten: a path that already exists with different
   content or a different target is reported as a conflict and left alone.
   The one exception is a link whose target no longer exists - the main
   checkout's link moved to a new source after this worktree was set up - which
   holds nothing and is pointed at the new target (``relinked``).
   Other gitignored files in the main checkout (tokens, keys, reports) are
   listed so you know they were NOT carried over - they are deliberately not
   copied around by a script.
2. **VS Code workspace.** Each of the host's workspace files next to the
   checkouts (the manifest-deployed links, see docs/setup_vscode.md) -
   ``<repo_parent>/<host>.code-workspace`` and every one-context
   ``<host>-<name>.code-workspace`` beside it - that lists the main checkout
   gets a folder entry for the worktree right after the main checkout's own
   entry, named ``│ <repo> · <label>`` to match the hand-kept layout. One
   where the repo is absent or commented out is skipped, the host-wide file
   included, and the host-wide file is also skipped whenever a one-context file
   lists the repo, so a worktree lands only in the workspace of its own context. VS Code
   watches the workspace file, so the folder appears in the open window with
   no reload. The file is JSONC with trailing commas, so this is a text
   insertion, not a JSON round-trip. Idempotent by path; a re-run with a new
   label renames the entry in place - T3 Code cuts worktrees from master on a
   placeholder branch and the ticket is created later from inside, so the
   usual sequence is init now, re-run once the ticket exists.
3. **Sibling sources.** A repo that installs another checkout by relative path
   (``[tool.uv.sources] lib = { path = "../lib", editable = true }``) resolves
   that path from wherever its ``pyproject.toml`` sits. Next to the main
   checkout it finds the real repo; next to a worktree under
   ``~/.t3/worktrees/<repo>/`` there is nothing, and ``uv sync`` fails. For
   every relative ``path`` source that lands outside the worktree, the same
   relative path is linked beside the worktree to the main checkout's sibling,
   so the unchanged ``pyproject.toml`` resolves. Same rules as the local-only
   links: never overwritten, a different target is a ``conflict``. ``--remove``
   drops the link once no other worktree of the repo beside it still needs it.
4. **``uv sync``** when the worktree has a ``uv.lock`` and ``uv`` is on PATH -
   a worktree gets its own ``.venv`` (``--no-sync`` to skip).

**Leaving** (``--remove``) is the whole teardown in one command, and it only
ever touches the one worktree it is run from (or pointed at with
``--worktree``). A thread runs it on itself as its LAST command: the script
steps out of the directory before deleting it. Settling has nothing to do with
it - settling never deletes a directory. When a NEW turn starts in that thread
T3 Code re-creates a missing worktree with ``git worktree add <path> <branch>``,
which works only while the branch exists: once the branch is deleted (below)
the re-create fails, T3 only logs it, and the turn starts in a folder that is
not there. A thread that is spoken to again after cleaning up while its
branch still exists simply runs the same command again at the end. The
teardown fetches every remote with ``--prune``, drops that worktree's
workspace entry, then runs ``git worktree remove --force`` on that exact
path from the main checkout, which deletes the directory and
everything that accumulated in it - the ``.venv``, the links above, caches,
and any file placed there by hand. There is no list of files to keep current:
the directory is the only place a worktree accumulates anything, and the
directory goes. The one thing a worktree puts outside itself, a sibling
source link (step 3), goes with the last worktree beside it that names it.
Before touching anything it refuses when the worktree holds work that exists
nowhere else: uncommitted tracked changes, untracked files git does not
ignore, a detached HEAD, or commits that are neither on the branch's upstream
nor already on the default branch. After the worktree goes, the main
checkout's default branch is fast-forwarded to its upstream (only when it is
checked out there and has no commits of its own), and then the branch is
deleted when its work is on the default branch and no remote branch is left
for it: a spent ``t3code/`` placeholder, or a ticket branch whose PR merged
and took its remote branch with it. A branch whose remote branch still exists
is left; it goes when that does. Other worktrees are never listed, inspected
or changed - the script never operates on a path it was not given.

Stdlib-only on purpose (like ``ticket_pr.py``): it runs with a bare
``python3`` from any repo in any context before that repo's venv exists.
Wrapped by the ``/init_worktree`` Claude command
(``application_configs/claude/commands/init_worktree.md``).
"""

import argparse
import glob
import os
import re
import shutil
import socket
import subprocess
import sys

TICKET_RE = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
# Where deploy-managed links live in a checkout: the root, .claude/ for settings.local.json,
# .claude/commands/ for slash commands and .claude/rules/ for a context's rules file. A repo that
# tracks commands of its own carries them into the worktree through git, and Claude Code then reads
# only those, so the linked ones have to be mirrored.
LINK_SCAN_DIRS = ("", ".claude", os.path.join(".claude", "commands"), os.path.join(".claude", "rules"))
# Project skills deploy as one file link per skill, .claude/skills/<name>/SKILL.md; each <name> is scanned too.
SKILLS_DIR = os.path.join(".claude", "skills")
# Ignored files that are noise, not config: never worth a "not mirrored" line.
REPORT_SKIP = {".DS_Store", "desktop.ini"}
# `[tool.uv.sources]` entries that install a checkout by path: `name = { path = "../lib", ... }`.
SOURCES_TABLE_RE = re.compile(r"^\[tool\.uv\.sources\][ \t]*\n(?P<body>(?:(?!^\[).*\n?)*)", re.MULTILINE)
SOURCE_PATH_RE = re.compile(
    r'^[ \t]*(?P<name>[A-Za-z0-9_.\-]+)[ \t]*=[ \t]*\{[^}\n]*\bpath[ \t]*=[ \t]*"(?P<path>[^"\n]+)"', re.MULTILINE
)
WORKSPACE_LABEL = "│ {repo} · {label}"
WORKSPACE_ENTRY = '{indent}{{\n{indent}  "name": "{name}",\n{indent}  "path": "{path}",\n{indent}}},\n'


# ---------------------------------------------------------------- git


def git(args, cwd):
    """Run a git command in cwd and return stripped stdout; raises on failure."""
    return subprocess.check_output(["git", *args], cwd=cwd, text=True, stderr=subprocess.DEVNULL).strip()


def worktree_root(path):
    """Top level of the checkout containing path."""
    return os.path.realpath(git(["rev-parse", "--show-toplevel"], path))


def main_checkout(path):
    """The repo's main working tree - first entry of `git worktree list`."""
    for line in git(["worktree", "list", "--porcelain"], path).splitlines():
        if line.startswith("worktree "):
            return os.path.realpath(line[len("worktree ") :])
    raise RuntimeError("git worktree list returned no worktrees")


def is_ignored(repo, relpath):
    """True when git ignores relpath in repo (so it is local-only, never tracked)."""
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--", relpath],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def unpushed_work(worktree):
    """Reasons this worktree must not be deleted yet: every way `worktree remove --force` could lose work.

    Returns a list of human-readable reasons; empty means the worktree is fully saved elsewhere.
    """
    reasons = []
    changed = git(["status", "--porcelain", "--untracked-files=all"], worktree)
    tracked = [line for line in changed.splitlines() if not line.startswith("??")]
    untracked = [line[3:] for line in changed.splitlines() if line.startswith("??")]
    if tracked:
        reasons.append(f"{len(tracked)} uncommitted change(s) to tracked files:\n    " + "\n    ".join(tracked))
    if untracked:
        reasons.append(f"{len(untracked)} untracked file(s) git does not ignore:\n    " + "\n    ".join(untracked))
    try:
        branch = git(["symbolic-ref", "--quiet", "--short", "HEAD"], worktree)
    except subprocess.CalledProcessError:
        reasons.append("HEAD is detached - check out or create a branch and push it first")
        return reasons
    base = default_branch(worktree)
    if base and is_ancestor("HEAD", base, worktree):
        return reasons  # every commit is already on the default branch; nothing here is unique
    if base and is_squash_merged(worktree, base):
        return reasons  # landed as one squashed commit; nothing here is unique either
    try:
        upstream = git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"], worktree)
    except subprocess.CalledProcessError:
        reasons.append(
            f"branch {branch} has commits not on {base or 'the default branch'} and no upstream - "
            f"push it first (git push -u origin {branch})"
        )
        return reasons
    ahead = git(["rev-list", "--count", f"{upstream}..HEAD"], worktree)
    if ahead != "0":
        reasons.append(f"branch {branch} has {ahead} commit(s) that {upstream} does not - push first")
    return reasons


def is_ancestor(commit, branch, repo):
    """True when every commit reachable from `commit` is also reachable from `branch`."""
    probe = subprocess.run(
        ["git", "merge-base", "--is-ancestor", commit, branch],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return probe.returncode == 0


def is_squash_merged(repo, base, ref="HEAD"):
    """True when this branch's whole diff is already on `base`, landed as a single squashed commit.

    Squash merging is the normal flow in some of these repos and not in others, so this is
    evidence per branch, never an assumption about the repo. After a squash merge the branch's
    commits are not ancestors of the default branch (the merge rewrote them into one) and the
    remote branch is usually deleted with the PR, so `@{upstream}` is gone too - a branch whose
    work is fully merged looks exactly like a branch that was never pushed. Building the
    synthetic squash of this branch and asking git whether that patch is already upstream tells
    the two apart. `commit-tree` leaves one unreferenced object behind, which gc collects.
    """
    try:
        merge_base = git(["merge-base", ref, base], repo)
        tree = git(["rev-parse", ref + "^{tree}"], repo)
        if tree == git(["rev-parse", merge_base + "^{tree}"], repo):
            return False  # the branch changes nothing; there is no squash to look for
        env = dict(os.environ, GIT_AUTHOR_NAME="squash probe", GIT_AUTHOR_EMAIL="probe@localhost")
        env.update(GIT_COMMITTER_NAME="squash probe", GIT_COMMITTER_EMAIL="probe@localhost")
        squashed = subprocess.check_output(
            ["git", "commit-tree", tree, "-p", merge_base, "-m", "squash probe"],
            cwd=repo,
            text=True,
            env=env,
            stderr=subprocess.DEVNULL,
        ).strip()
        return any(line.startswith("-") for line in git(["cherry", base, squashed], repo).splitlines())
    except subprocess.CalledProcessError:
        return False


def has_upstream(repo, branch):
    """True when `branch` still has an upstream that resolves - a deleted remote branch counts as none."""
    probe = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{branch}@{{upstream}}"],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return probe.returncode == 0


def fetch_remotes(main):
    """`git fetch --all --prune` in the main checkout; None on success, else why it failed.

    Run before any decision that reads remote-tracking refs: a merge on the host is invisible
    until fetched, and a remote branch deleted with its PR still looks live until pruned.
    """
    result = subprocess.run(["git", "fetch", "--all", "--prune", "--quiet"], cwd=main, capture_output=True, text=True)
    if result.returncode == 0:
        return None
    detail = (result.stderr.strip().splitlines() or ["git fetch failed"])[-1]
    return f"failed, deciding from the refs as last fetched ({detail})"


def update_main_checkout(main, dry_run=False):
    """Fast-forward the main checkout's default branch to its upstream, never anything else.

    Only when the main checkout has the default branch checked out and has no commits of its
    own on it: a main checkout on another branch, or ahead of its upstream, is left as it is and
    said so. Other threads leave uncommitted edits there; `merge --ff-only` carries them across
    and refuses only when the update would overwrite one, which is reported, not forced.
    """
    base = default_branch(main)
    if not base:
        return "left as is (no default branch found)"
    name = local_name(base)
    try:
        current = git(["symbolic-ref", "--quiet", "--short", "HEAD"], main)
    except subprocess.CalledProcessError:
        return f"left as is (HEAD is detached, not on {name})"
    if current != name:
        return f"left as is (on {current}, not {name})"
    try:
        upstream = git(["rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{name}@{{upstream}}"], main)
    except subprocess.CalledProcessError:
        return f"left as is ({name} has no upstream)"
    ahead = git(["rev-list", "--count", f"{upstream}..{name}"], main)
    behind = git(["rev-list", "--count", f"{name}..{upstream}"], main)
    if ahead != "0":
        return f"left as is ({name} has {ahead} commit(s) {upstream} does not)"
    if behind == "0":
        return f"up to date with {upstream}"
    if dry_run:
        return f"would fast-forward {name} by {behind} commit(s) to {upstream}"
    result = subprocess.run(
        ["git", "merge", "--ff-only", "--quiet", upstream], cwd=main, capture_output=True, text=True
    )
    if result.returncode != 0:
        detail = " ".join(result.stderr.split())
        return f"not fast-forwarded ({detail or 'git merge --ff-only failed'})"
    return f"fast-forwarded {name} by {behind} commit(s) to {git(['rev-parse', '--short', 'HEAD'], main)}"


def retire_branch(main, branch, dry_run=False):
    """Delete this worktree's branch once its worktree is gone and nothing on it exists only here.

    Deleted when its work is on the default branch (an ancestor, or landed as one squashed
    commit) and no remote branch is left for it to follow: a spent `t3code/` placeholder, or a
    ticket branch whose PR merged and took its remote branch with it. Left in place while its
    remote branch still exists (an open PR, or one merged without deleting its branch) and when
    its work is not on the default branch. Needs `fetch_remotes` first, so a merge and a
    deleted remote branch are both visible. The default branch itself is never deleted.
    """
    base = default_branch(main)
    if base and branch == local_name(base):
        return f"{branch} left in place (the default branch)"
    if has_upstream(main, branch):
        return f"{branch} left in place (its remote branch still exists; it goes when that does)"
    if not base or not (is_ancestor(branch, base, main) or is_squash_merged(main, base, ref=branch)):
        return f"{branch} left in place (no remote branch and not on {base or 'the default branch'} - check it)"
    if dry_run:
        return f"{branch} would be deleted (merged into {base}, no remote branch)"
    git(["branch", "-D", branch], main)
    return f"{branch} deleted (merged into {base}, no remote branch)"


def registered_worktrees(main):
    """Every worktree path the main checkout knows, realpath'd, main included."""
    paths = []
    for line in git(["worktree", "list", "--porcelain"], main).splitlines():
        if line.startswith("worktree "):
            paths.append(os.path.realpath(line[len("worktree ") :]))
    return paths


def remove_worktree(main, worktree, dry_run=False):
    """`git worktree remove --force` on exactly this worktree, from the main checkout.

    Refuses anything that is not a registered non-main worktree of `main`. Never enumerates or
    touches any other worktree: the one path given is the only path acted on.
    """
    if worktree == main:
        raise RuntimeError(f"{worktree} is the main checkout; refusing")
    if worktree not in registered_worktrees(main):
        raise RuntimeError(f"{worktree} is not a worktree of {main}; refusing")
    if dry_run:
        return "would remove"
    subprocess.check_call(["git", "worktree", "remove", "--force", worktree], cwd=main)
    return "removed" if not os.path.exists(worktree) else "removed from git, directory still present"


def teardown(main, worktree, dry_run=False, hostname=None):
    """Remove exactly this one worktree, bring the main checkout up to date, drop the spent branch.

    Returns ``(True, [(label, status), ...])`` on success, or ``(False, [reason, ...])`` when the
    worktree holds work that exists nowhere else - in which case nothing has been touched beyond
    the fetch, which only moves remote-tracking refs. A dry run does not fetch. The single path
    given is the only path acted on; callers that enumerate (sweep_worktrees.py) call this once
    per worktree they were told to remove.
    """
    fetched = None if dry_run else fetch_remotes(main)
    reasons = unpushed_work(worktree)
    if reasons:
        return False, reasons
    branch = git(["symbolic-ref", "--quiet", "--short", "HEAD"], worktree)
    sources = sibling_sources(worktree)  # read now: the pyproject goes with the directory
    lines = [("fetch", fetched)] if fetched else []
    statuses = update_workspace(main, worktree, None, remove=True, dry_run=dry_run, hostname=hostname)
    lines.extend(("workspace", status) for status in statuses)
    if os.path.realpath(os.getcwd()).startswith(worktree + os.sep) or os.path.realpath(os.getcwd()) == worktree:
        os.chdir(main)  # the cwd is about to be deleted
    lines.append(("worktree", remove_worktree(main, worktree, dry_run=dry_run)))
    lines.extend(("sibling", status) for status in remove_sibling_links(main, worktree, sources, dry_run=dry_run))
    # before the branch: when the default branch is the local one, a stale one makes a merged branch look unmerged
    lines.append(("main", update_main_checkout(main, dry_run=dry_run)))
    lines.append(("branch", retire_branch(main, branch, dry_run=dry_run)))
    return True, lines


def default_branch(repo):
    """The integration branch this worktree was cut from: origin/HEAD, else a local master/main."""
    try:
        ref = git(["symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"], repo)
        if ref:
            return ref
    except subprocess.CalledProcessError:
        pass
    for name in ("master", "main"):
        probe = subprocess.run(["git", "rev-parse", "--verify", "-q", name], cwd=repo, stdout=subprocess.DEVNULL)
        if probe.returncode == 0:
            return name
    return None


def local_name(base):
    """The local branch name of a default branch: `origin/master` -> `master`, `master` -> `master`."""
    return base.split("/", 1)[1] if base.startswith("origin/") else base


def derive_label(worktree):
    """
    Ticket key from the branch name, else from the subjects of commits this
    branch adds on top of the default branch, else None.

    T3 Code cuts worktrees from master on a placeholder branch (t3code/<hash>),
    and the ticket is created later from inside the worktree - so a fresh one
    usually has no ticket anywhere yet. Only commits AHEAD of the default
    branch are consulted: master's own tip carries whichever ticket merged
    last, which is not this worktree's.
    """
    try:
        branch = git(["branch", "--show-current"], worktree)
    except subprocess.CalledProcessError:
        branch = ""
    match = TICKET_RE.search(branch)
    if match:
        return match.group(0)
    base = default_branch(worktree)
    if base:
        try:
            subjects = git(["log", "--pretty=%s", f"{base}..HEAD"], worktree)
        except subprocess.CalledProcessError:
            subjects = ""
        match = TICKET_RE.search(subjects)
        if match:
            return match.group(0)
    return None


# ---------------------------------------------------------------- local-only files


def absolute_link_target(link_path):
    """Where a symlink points, made absolute relative to the link's own directory."""
    target = os.readlink(link_path)
    # Windows reads a link back with the \\?\ extended-length prefix it was never written with
    if os.name == "nt" and target.startswith("\\\\?\\"):
        target = "\\\\" + target[8:] if target[4:8].upper() == "UNC\\" else target[4:]
    if os.path.isabs(target):
        return os.path.normpath(target)
    return os.path.normpath(os.path.join(os.path.dirname(link_path), target))


def local_only_entries(main):
    """
    Gitignored things in the main checkout worth knowing about, as
    (relpath, kind, target) with kind in {"link", "env", "other"}.

    "link" is any ignored symlink in LINK_SCAN_DIRS or in a skill folder under
    SKILLS_DIR (target = absolute), "env" is a plain-file .env (target = its
    absolute path), "other" is every remaining ignored file in those
    directories - reported, never mirrored.
    """
    entries = []
    skills = os.path.join(main, SKILLS_DIR)
    skill_names = sorted(os.listdir(skills)) if os.path.isdir(skills) else []
    skill_dirs = [os.path.join(SKILLS_DIR, name) for name in skill_names]
    for scan_dir in (*LINK_SCAN_DIRS, *skill_dirs):
        directory = os.path.join(main, scan_dir)
        if not os.path.isdir(directory):
            continue
        for name in sorted(os.listdir(directory)):
            relpath = os.path.join(scan_dir, name) if scan_dir else name
            full = os.path.join(directory, name)
            if name in REPORT_SKIP or not is_ignored(main, relpath):
                continue
            if os.path.islink(full):
                entries.append((relpath, "link", absolute_link_target(full)))
            elif relpath == ".env" and os.path.isfile(full):
                entries.append((relpath, "env", full))
            elif os.path.isfile(full):
                entries.append((relpath, "other", full))
    # A monorepo's per-app links (apps/<name>/.env) sit below the scanned folders. git lists every
    # ignored path; --directory keeps an ignored folder (.venv/, node_modules/) as one line.
    # normpath because git prints forward slashes on Windows too, and the paths above do not have them.
    seen = {entry[0] for entry in entries}
    listed = git(["ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"], main)
    for relpath in sorted(os.path.normpath(path) for path in listed.split("\0") if path):
        full = os.path.join(main, relpath)
        if relpath not in seen and os.path.islink(full):
            entries.append((relpath, "link", absolute_link_target(full)))
    return entries


def _same_file_content(path_a, path_b):
    with open(path_a, "rb") as file_a, open(path_b, "rb") as file_b:
        return file_a.read() == file_b.read()


def mirror_entry(entry, worktree, dry_run=False):
    """
    Re-create one local-only entry in the worktree. Returns a status word.
    Never overwrites anything with content: the one thing replaced is a link
    whose target is gone (the main checkout's link was moved to a new source
    since this worktree was set up), which holds nothing to lose.
    """
    relpath, kind, target = entry
    if kind == "other":
        return "not mirrored"
    dest = os.path.join(worktree, relpath)
    relink = False
    if os.path.lexists(dest):
        if kind == "link":
            if os.path.islink(dest) and absolute_link_target(dest) == target:
                return "ok"
            if not (os.path.islink(dest) and not os.path.exists(dest)):
                return "conflict"
            relink = True
        elif os.path.isfile(dest) and not os.path.islink(dest) and _same_file_content(dest, target):
            return "ok"
        else:
            return "conflict"
    if dry_run:
        if kind == "link":
            return "would relink" if relink else "would link"
        return "would copy"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if kind == "env":
        shutil.copy2(target, dest)
        return "copied"
    if relink:
        os.remove(dest)
    try:
        os.symlink(target, dest, target_is_directory=os.path.isdir(target))
        return "relinked" if relink else "linked"
    except OSError:
        # Windows without Developer Mode cannot symlink; fall back to a copy so
        # the worktree still works (same fallback deploy_configs.py makes).
        if os.path.isfile(target):
            shutil.copy2(target, dest)
            return "copied (no symlink support)"
        raise


# ---------------------------------------------------------------- sibling sources


def sibling_sources(checkout):
    """
    The relative-path entries of ``[tool.uv.sources]`` in the checkout's
    pyproject.toml, as (name, relpath). Stdlib-only and regex on purpose: this
    runs before any venv exists, on Pythons without tomllib.
    """
    pyproject = os.path.join(checkout, "pyproject.toml")
    if not os.path.isfile(pyproject):
        return []
    with open(pyproject, encoding="utf-8") as file_handle:
        table = SOURCES_TABLE_RE.search(file_handle.read())
    if not table:
        return []
    found = []
    for match in SOURCE_PATH_RE.finditer(table.group("body")):
        if not os.path.isabs(match.group("path")):
            found.append((match.group("name"), match.group("path")))
    return found


def sibling_link(worktree, relpath):
    """Where a relative source path lands from the worktree, or None when it stays inside it (git carries it)."""
    dest = os.path.normpath(os.path.join(worktree, relpath))
    if dest == worktree or dest.startswith(worktree + os.sep):
        return None
    return dest


def mirror_sibling(main, worktree, source, dry_run=False):
    """Link one sibling source beside the worktree to the main checkout's sibling. Returns (dest, status)."""
    name, relpath = source
    dest = sibling_link(worktree, relpath)
    if dest is None:
        return os.path.normpath(os.path.join(worktree, relpath)), "inside the worktree, nothing to do"
    target = os.path.normpath(os.path.join(main, relpath))
    if not os.path.isdir(target):
        return dest, f"missing beside the main checkout too ({target})"
    if os.path.lexists(dest):
        if os.path.islink(dest) and absolute_link_target(dest) == target:
            return dest, "ok"
        return dest, "conflict"
    if dry_run:
        return dest, "would link"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.symlink(target, dest, target_is_directory=True)
    return dest, "linked"


def remove_sibling_links(main, worktree, sources, dry_run=False):
    """
    Drop the sibling links this worktree put outside itself, unless another
    registered worktree of the repo beside it still resolves to the same link.
    Called after the worktree is gone, with the sources read while it existed.
    """
    others = [path for path in registered_worktrees(main) if path not in (main, worktree)]
    statuses = []
    for _, relpath in sources:
        dest = sibling_link(worktree, relpath)
        if dest is None or not os.path.islink(dest):
            continue
        if any(sibling_link(other, relpath) == dest for other in others):
            statuses.append(f"{dest} kept (another worktree beside it still uses it)")
            continue
        if dry_run:
            statuses.append(f"{dest} would be removed")
            continue
        os.remove(dest)
        statuses.append(f"{dest} removed")
    return statuses


# ---------------------------------------------------------------- vs code workspace


def short_host_token(hostname):
    """Lowercase short (pre-dot) hostname - the token deploy_configs.py uses for {host}."""
    return (hostname or "").split(".")[0].lower()


def workspace_files(repo_parent, hostname=None):
    """
    The links deploy_configs.py puts next to the checkouts: <host>.code-workspace
    first, then every narrower <host>-<name>.code-workspace beside it.
    """
    token = short_host_token(hostname or socket.gethostname())
    pattern = os.path.join(glob.escape(repo_parent), f"{glob.escape(token)}-*.code-workspace")
    return [os.path.join(repo_parent, f"{token}.code-workspace")] + sorted(glob.glob(pattern))


def _folder_block_re(path):
    """Regex for one `{ "name": ..., "path": "<path>", },` block in the JSONC folders list."""
    return re.compile(
        r'(?P<indent>[ \t]*)\{\s*"name":\s*"[^"\n]*",\s*"path":\s*"' + re.escape(path) + r'",?\s*\},?[ \t]*\n',
    )


def add_workspace_folder(text, anchor_path, name, path):
    """
    Insert a folder entry for `path` right after the entry whose path is
    `anchor_path`. Returns (new_text, status): "present" when `path` is already
    listed under this name, "relabeled" when it is listed under another name
    (the ticket arrived after the first run), "no anchor" when the main
    checkout is not in the file, else "added".
    """
    existing = re.search(r'"name":\s*"(?P<name>[^"\n]*)",\s*"path":\s*"' + re.escape(path) + r'"', text)
    if existing:
        if existing.group("name") == name:
            return text, "present"
        return text[: existing.start("name")] + name + text[existing.end("name") :], "relabeled"
    match = _folder_block_re(anchor_path).search(text)
    if not match:
        return text, "no anchor"
    block = WORKSPACE_ENTRY.format(indent=match.group("indent"), name=name, path=path)
    return text[: match.end()] + block + text[match.end() :], "added"


def remove_workspace_folder(text, path):
    """Drop the folder entry for `path`. Returns (new_text, status) with status "removed" or "absent"."""
    match = _folder_block_re(path).search(text)
    if not match:
        return text, "absent"
    return text[: match.start()] + text[match.end() :], "removed"


def workspace_relpath(repo_parent, path):
    """Path as the workspace file wants it: relative to the file's directory, forward slashes."""
    return os.path.relpath(path, repo_parent).replace(os.sep, "/")


def update_workspace(main, worktree, label, remove=False, dry_run=False, hostname=None):
    """
    Add (or remove) the worktree's folder entry in each of this host's workspace
    files. Returns one status per file. The main checkout's own entry is the
    gate: a file where it is absent or commented out never gets the worktree,
    and the host-wide file is skipped whenever one of the narrower
    one-context files lists the repo, so the worktree lands in its context's
    window only. Removal clears every file.
    """
    repo_parent = os.path.dirname(main)
    ws_paths = workspace_files(repo_parent, hostname)
    wt_rel = workspace_relpath(repo_parent, worktree)
    main_rel = workspace_relpath(repo_parent, main)
    context_holds = any(
        os.path.isfile(path) and _folder_block_re(main_rel).search(open(path, encoding="utf-8").read())
        for path in ws_paths[1:]
    )
    statuses = []
    for index, ws_path in enumerate(ws_paths):
        if not os.path.isfile(ws_path):
            statuses.append(f"no workspace file at {ws_path}")
            continue
        with open(ws_path, encoding="utf-8") as file_handle:
            text = file_handle.read()
        if remove:
            new_text, status = remove_workspace_folder(text, wt_rel)
        elif index == 0 and context_holds and _folder_block_re(main_rel).search(text):
            new_text, status = text, "skipped, its context's workspace holds it"
        else:
            name = WORKSPACE_LABEL.format(repo=os.path.basename(main), label=label)
            new_text, status = add_workspace_folder(text, workspace_relpath(repo_parent, main), name, wt_rel)
            if status == "no anchor":
                status = "skipped, repo not in this workspace"
        if new_text != text and not dry_run:
            with open(ws_path, "w", encoding="utf-8") as file_handle:
                file_handle.write(new_text)
        elif new_text != text:
            status = f"would be {status}"
        statuses.append(f"{status} ({os.path.basename(ws_path)}: {wt_rel})")
    return statuses


# ---------------------------------------------------------------- uv


def sync_venv(worktree, dry_run=False):
    """Run `uv sync` in the worktree when it is a uv project. Returns a status."""
    if not os.path.isfile(os.path.join(worktree, "uv.lock")):
        return "skipped (no uv.lock)"
    if shutil.which("uv") is None:
        return "skipped (uv not on PATH)"
    if dry_run:
        return "would run uv sync"
    result = subprocess.run(["uv", "sync"], cwd=worktree)
    return "ok" if result.returncode == 0 else f"FAILED (exit {result.returncode})"


# ---------------------------------------------------------------- main


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--worktree", default=os.getcwd(), help="path inside the worktree (default: cwd)")
    parser.add_argument("--label", help="workspace folder label suffix (default: ticket key from the branch)")
    parser.add_argument(
        "--remove",
        action="store_true",
        help="leaving: drop the workspace entry and delete this one worktree (refuses unpushed work)",
    )
    parser.add_argument("--no-workspace", action="store_true", help="do not touch the VS Code workspace file")
    parser.add_argument("--no-sync", action="store_true", help="do not run uv sync")
    parser.add_argument("--dry-run", action="store_true", help="report what would happen, change nothing")
    parser.add_argument("--hostname", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    worktree = worktree_root(args.worktree)
    main = main_checkout(worktree)
    if worktree == main:
        print(f"{worktree} is the main checkout, not a worktree - nothing to do")
        return 2
    print(f"worktree: {worktree}\nmain:     {main}")

    if args.remove:
        ok, lines = teardown(main, worktree, dry_run=args.dry_run, hostname=args.hostname)
        if not ok:
            print("refusing to remove: this worktree holds work that exists nowhere else")
            for reason in lines:
                print("  -", reason)
            return 1
        for label, status in lines:
            print(f"{label + ':':<11}{status}")
        return 0

    conflicts = 0
    print("local-only files:")
    for entry in local_only_entries(main):
        status = mirror_entry(entry, worktree, dry_run=args.dry_run)
        conflicts += status == "conflict"
        target = entry[2] if entry[1] == "link" else ""
        print(f"  {status:<12} {entry[0]}{'  -> ' + target if target else ''}")

    sources = sibling_sources(worktree)
    if sources:
        print("sibling sources:")
        for source in sources:
            dest, status = mirror_sibling(main, worktree, source, dry_run=args.dry_run)
            conflicts += status == "conflict"
            print(f"  {status:<12} {source[0]}  {dest}")

    if not args.no_workspace:
        label = args.label or derive_label(worktree) or os.path.basename(worktree)
        if not args.label and label == os.path.basename(worktree):
            print(
                "no ticket in the branch or its commits yet - labelling with the directory name; "
                "re-run with --label once the ticket exists (or now, with a short description)"
            )
        for status in update_workspace(main, worktree, label, dry_run=args.dry_run, hostname=args.hostname):
            print("workspace:", status)
    if not args.no_sync:
        print("uv sync:", sync_venv(worktree, dry_run=args.dry_run))

    print("shared through the common git dir, nothing to do: hooks, .git/info/exclude, stashes")
    if conflicts:
        print(f"{conflicts} conflict(s): the worktree already has a different file there - left untouched")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
