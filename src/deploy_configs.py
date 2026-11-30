# %%
# Imports #

import argparse
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import time

import yaml
from readable_utils.host_tools import get_uppercase_hostname

import refresh_report
from config import grandparent_dir, parent_dir
from utils.inventory_tools import (
    CREDENTIALS_SUFFIX,
    credentials_context,
    find_credentials_dirs,
    find_overlay_dirs,
    host_member_contexts,
    load_inventory_hostnames,
    load_union_inventory_hostnames,
    overlay_context,
)

# The ONE machine whose repo working tree a deploy may dirty: deploy_map.py
# regenerates the fleet map there (its MAP_HOST is this constant), on_drift:
# adopt copies an app's rewrite into the worktree only there, and a method:
# ingest entry copies that machine's file into the repo only there. Every
# other machine treats the repo copy as the truth and never gets a dirty
# checkout from a deploy. Adopting everywhere deadlocks pulls: T3 Code
# rewrites its settings on every update, so each machine adopts its own copy,
# and once one adoption is committed git refuses to pull that file over the
# uncommitted adoption on every other machine until a human reverts it by
# hand.
WORKTREE_HOST = "fuji"

# %%
# Variables #

# No .env is read here on purpose. This script consumes no secrets (NO_COLOR is
# the only variable it looks at, straight from the real environment), and the
# suite imports this module and calls main() directly, so any load_dotenv() of
# the deployed personal.env would put real credentials in the pytest process.

system = platform.system()

REPO_ROOT = parent_dir
MANIFEST_PATH = os.path.join(REPO_ROOT, "deploy_manifest.yaml")
BACKUP_ROOT = os.path.join(REPO_ROOT, "data", "config_backups")
# One empty file per ingest entry whose copy on this machine has matched the
# saved one at least once (see "Ingested files"). Machine-local, under the
# gitignored data/.
INGEST_MATCHED_DIR = os.path.join("data", "ingest_matched")


PLATFORM_KEYS = {"Darwin": "darwin", "Linux": "linux", "Windows": "windows"}

# Filename tokens accepted per platform when resolving <base>.<token>.<ext>
# variant files ("mac" is an alias kept for settings.mac.json)
PLATFORM_FILE_TOKENS = {"darwin": ("darwin", "mac"), "linux": ("linux",), "windows": ("windows",)}

# Statuses that mean "this entry needs no attention"
HEALTHY_STATUSES = {"OK"}

# method: system entries place a root-owned COPY (never a link) outside the
# home directory through passwordless sudo: a service user such as nut cannot
# follow a link into a 0700 home, and dpkg treats the path as its own conffile.
# Drift is caught by content hash and by owner/mode, so unlike the copies the
# symlink method refuses, these cannot drift silently. Tests blank the prefix
# to exercise the same path without privilege.
SUDO_PREFIX = ("sudo", "-n")
SYSTEM_ENTRY_KEYS = ("owner", "mode", "reload")
SYSTEM_DEFAULT_OWNER = "root:root"

# %%
# Output formatting #

_COLOR_CODES = {
    "green": "32",
    "red": "31",
    "yellow": "33",
    "cyan": "36",
    "bold": "1",
    "dim": "2",
}

STATUS_COLORS = {
    "OK": "green",
    "NOT_DEPLOYED": "yellow",
    "BROKEN_LINK": "red",
    "WRONG_TARGET": "red",
    "NOT_A_LINK": "red",
    "STALE_LINK": "yellow",
    "REPO_MISSING": "red",
    "DIVERGED": "red",
    "UNSEEDED": "red",
    "WRONG_MODE": "yellow",
    "NEEDS_SUDO": "red",
    "NONE": "dim",
    "SKIP_HOST": "dim",
    "SKIP_PLATFORM": "dim",
    "SKIP_VARIANT": "dim",
    "SKIP_REQUIRES": "dim",
}


def use_color():
    """Color when writing to a real terminal and NO_COLOR is not set."""
    return sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(text, color):
    if not use_color() or color not in _COLOR_CODES:
        return text
    return f"\033[{_COLOR_CODES[color]}m{text}\033[0m"


def status_line(status, name, text, name_width=22):
    """One aligned report row: colored STATUS column, entry name, free text."""
    label = paint(f"{status:<14}", STATUS_COLORS.get(status))
    return f"{label}{name:<{name_width}}  {text}".rstrip()


def _term_width():
    try:
        return min(shutil.get_terminal_size().columns, 100)
    except (OSError, ValueError):
        return 80


def print_section(title, count, color):
    """Section divider: a colored '-- Title (n) ----' rule across the terminal.

    ASCII only: Windows consoles default to cp1252, which cannot encode box
    drawing characters, and printing one raised UnicodeEncodeError before the
    report finished. Keep every character written to stdout in this file ASCII.
    """
    prefix = f"-- {title} ({count}) "
    print(paint(prefix + "-" * max(1, _term_width() - len(prefix)), color))


def fit_text(text, width):
    """Truncate prose to width with an ellipsis (paths are never passed through this)."""
    if width < 10 or len(text) <= width:
        return text
    return text[: width - 3].rstrip() + "..."


def _info_detail(row, platform_key):
    """Explanation text for rows that are skipped by design."""
    if row["action"] == "none":
        note = " ".join(row["note"].split())
        if len(note) > 90:
            note = note[:90].rstrip() + "... (see manifest note)"
        return f"no link by design{': ' + note if note else ''}"
    if row["action"] == "skip_host":
        if row["method"] == "ingest":
            return f"ingested from {WORKTREE_HOST} only; nothing is deployed"
        return "not for this host"
    if row["action"] == "skip_variant":
        return f"no {os.path.basename(row['repo'])} variant for this host"
    if row["action"] == "skip_requires":
        return f"requires {row['requires']} - not present on this machine (repo not cloned here?)"
    return f"no dest for {platform_key}"


# %%
# Helpers #


def get_platform_key(system_name=None):
    """Map platform.system() to the keys used in deploy_manifest.yaml dest blocks."""
    system_name = system_name or system
    return PLATFORM_KEYS.get(system_name, system_name.lower())


def _file_hash(path):
    hasher = hashlib.sha256()
    with open(path, "rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def create_link(repo_path, system_path):
    """
    Create a symlink at system_path pointing back at repo_path.

    On Windows, symlinks need admin rights (or Developer Mode); when denied,
    fall back to a HARD link - never a copy (copies have no tie to the repo at
    all and silently drift). The hard-link caveat: git replaces file inodes on
    checkout/pull, orphaning the link; status catches that (the inode no longer
    matches -> NOT_A_LINK) and a re-deploy re-links it.
    """
    parent = os.path.dirname(system_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        os.symlink(repo_path, system_path)
        return "symlinked"
    except OSError:
        # os.link cannot hard-link directories, so the Windows fallback is files-only
        if system == "Windows" and not os.path.isdir(repo_path):
            os.link(repo_path, system_path)
            print(
                "  symlink denied - created a hard link instead; after git pull, "
                "run status/deploy to catch and fix orphaned hard links"
            )
            return "hardlinked"
        raise


def is_hard_link_to(repo_path, system_path):
    """True when system_path is a regular file sharing repo_path's inode (a hard link)."""
    if os.path.islink(system_path) or not (os.path.isfile(system_path) and os.path.isfile(repo_path)):
        return False
    try:
        return os.path.samefile(system_path, repo_path)
    except OSError:
        return False


def is_deployed(repo_path, system_path):
    """True when system_path is already a correct symlink (or existing hard link) to repo_path."""
    if os.path.islink(system_path):
        return os.path.exists(system_path) and os.path.realpath(system_path) == os.path.realpath(repo_path)
    # an existing correct hard link is left alone - do not churn it
    return is_hard_link_to(repo_path, system_path)


def link_is_stale(repo_path, system_path):
    """
    True when the destination is a correct SYMLINK older than the repo file it
    points at - the signature of a git pull that changed the content under a
    link deploy never had to touch.

    Only entries carrying refresh: relink care. A symlink is always current on
    disk, so nothing is broken; what goes stale is a running app that read the
    file into memory and watches the DESTINATION path for changes (T3 Code's
    settings.json). Writing new bytes into the repo file fires no event on the
    path, so the app keeps serving the pre-pull copy until something re-creates
    the link. Hard links share the repo inode and never go stale this way - a
    pull orphans them instead, which classify_entry already reports.
    """
    if not os.path.islink(system_path) or not os.path.isfile(repo_path):
        return False
    try:
        return os.path.getmtime(repo_path) > os.lstat(system_path).st_mtime
    except OSError:
        return False


def _backup_path(repo_path, backup_root=None, repo_root=None):
    """<backup_root>/<repo-relative path>.<timestamp>, parent created."""
    backup_root = backup_root or BACKUP_ROOT
    repo_root = repo_root or REPO_ROOT
    relative_path = os.path.relpath(os.path.abspath(repo_path), repo_root)
    if relative_path.startswith(".."):
        relative_path = os.path.basename(repo_path)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(backup_root, f"{relative_path}.{timestamp}")
    os.makedirs(os.path.dirname(backup_path), exist_ok=True)
    return backup_path


def backup_system_file(system_path, repo_path, backup_root=None, repo_root=None):
    """
    Copy system_path (file or directory) to <backup_root>/<repo-relative path>.<timestamp>.

    Backups live under data/config_backups (data/ is gitignored) so they never
    appear as clutter next to tracked configs.
    """
    backup_path = _backup_path(repo_path, backup_root, repo_root)
    if os.path.isdir(system_path):
        shutil.copytree(system_path, backup_path, symlinks=True)
    else:
        shutil.copy2(system_path, backup_path)
    return backup_path


def normalized_json(path):
    """
    The file's content re-serialized to the canonical repo form - 2-space
    indent, sorted keys, trailing newline (array order untouched) - or None
    when the file is not valid JSON. Reads and re-serializes; no formatter
    ever runs against the app's own file.
    """
    try:
        with open(path, "r", encoding="utf-8") as file_handle:
            data = json.load(file_handle)
    except (ValueError, UnicodeDecodeError):
        return None
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def drift_is_newer_local_edit(repo_path, system_path):
    """
    True when the destination is a plain file whose content diverges from the
    repo copy AND is the newer of the two sides - the signature of an app that
    saved its settings via atomic rename (write temp file, rename over the
    path), replacing the deployed link with a real file holding the user's
    edit. The mtime check keeps the other NOT_A_LINK cause - an orphaned hard
    link still holding PRE-pull content while the repo side pulled ahead - on
    the replace path, where the repo copy must win.

    For .json payloads the comparison is on normalized content, so an app
    re-minifying unchanged settings over the canonical pretty repo copy is
    format-only drift, not an edit.
    """
    if os.path.isdir(system_path) or not os.path.isfile(repo_path):
        return False
    if _file_hash(system_path) == _file_hash(repo_path):
        return False
    if repo_path.endswith(".json"):
        system_normalized = normalized_json(system_path)
        if system_normalized is not None and system_normalized == normalized_json(repo_path):
            return False
    return os.path.getmtime(system_path) > os.path.getmtime(repo_path)


def adopt_system_file(system_path, repo_path):
    """
    Copy the system file's content over the repo copy, dirtying the repo
    working tree so the edit shows up in git status/diff to be committed or
    reverted by the user - deploy never commits. A .json payload lands in the
    canonical form (see normalized_json), so the app's minified one-line saves
    diff per-key; anything else (including a .json that fails to parse) is
    copied verbatim. Either way the edit's mtime is preserved on the repo
    file, so the same edit compares equal instead of re-adopting forever.
    """
    if repo_path.endswith(".json"):
        normalized = normalized_json(system_path)
        if normalized is not None:
            with open(repo_path, "w", encoding="utf-8") as file_handle:
                file_handle.write(normalized)
            shutil.copystat(system_path, repo_path)
            return
    shutil.copy2(system_path, repo_path)


# %%
# Removals #


def discover_removals():
    """
    Locate every removals file: an optional deploy_removals.yaml in dotfiles plus,
    for each sibling overlay repo, an optional ``<context>_removals.yaml``
    (see find_overlay_dirs - every ``*_credentials`` repo, plus any sibling that
    opts in by declaring one of these files).

    A removals file is the committed list of destinations that must NOT exist any
    more. It is deliberately shared state, not machine state: the machine that
    deletes a manifest entry is almost never the only machine holding the link it
    created, so the list has to travel with the repo for every other machine to
    clean itself up on its next prune.
    """
    files = []
    base = os.path.join(REPO_ROOT, "deploy_removals.yaml")
    if os.path.exists(base):
        files.append(base)
    for overlay_dir in member_overlay_dirs()[0]:
        overlay = os.path.join(overlay_dir, f"{overlay_context(overlay_dir)}_removals.yaml")
        if os.path.exists(overlay):
            files.append(overlay)
    return files


def load_removals():
    """Parse every discovered removals file into entries with 'name' and 'dest' (no 'repo' - the source is gone)."""
    entries = []
    seen: dict = {}
    for path in discover_removals():
        with open(path, "r", encoding="utf-8") as handle:
            parsed = yaml.safe_load(handle) or []
        if not isinstance(parsed, list):
            raise ValueError(f"Removals file {path} must be a YAML list of entries")
        for entry in parsed:
            if not isinstance(entry, dict) or "name" not in entry or "dest" not in entry:
                raise ValueError(f"Removal entry must be a mapping with 'name' and 'dest' keys: {entry}")
            for flag in ("link_only", "keep_copy"):
                if flag in entry and not isinstance(entry[flag], bool):
                    raise ValueError(f"Removal entry {entry['name']} has non-boolean {flag}: {entry[flag]}")
            if entry.get("keep_copy") and entry.get("directory"):
                raise ValueError(
                    f"Removal entry {entry['name']} sets both keep_copy and directory; keep_copy is for one linked file"
                )
            _validate_context_repo_keys(entry, path, allow_literal_token=True)
        # a removals file expands per_context_repo exactly like a manifest, so a
        # per-repo link that was retired is retired in every checkout it reached
        for entry in expand_context_repo_entries(parsed, os.path.dirname(path)):
            if entry["name"] in seen:
                raise ValueError(
                    f"Duplicate removal entry name '{entry['name']}' in {path} "
                    f"(already defined in {seen[entry['name']]})"
                )
            seen[entry["name"]] = path
            entries.append(entry)
    return entries


# %%
# Deploy #


def deploy_config(
    repo_path,
    system_path,
    ingest_system_if_exists=False,
    replace_system_if_exists=True,
    backup_root=None,
    repo_root=None,
    on_drift="replace",
    refresh="none",
):
    """
    Keep the real file in the repo and place a symlink at system_path.

    The repo is the source of truth: when both versions exist, the system file
    is backed up (timestamped copy, mtime preserved) and replaced by the link -
    it is never moved into the repo working tree. Ingestion only happens when
    the repo file does not exist yet (first-time capture of a config).

    on_drift="adopt" (for configs an app rewrites in place via atomic rename,
    e.g. T3 Code's settings) flips that one case: when the system file is the
    NEWER diverging side, its content is first copied over the repo file -
    dirtying the working tree for the user to git diff / commit / revert -
    before re-linking. The repo copy still wins when IT is the newer side
    (an orphaned hard link after git pull). build_plan only passes "adopt"
    through on WORKTREE_HOST; everywhere else the entry arrives here as
    "replace".

    refresh="relink" re-creates a correct-but-stale symlink (see
    link_is_stale) so the app watching the destination path sees an event and
    re-reads the pulled content. Self-limiting: the fresh link is newer than
    the repo file, so the next deploy is a no-op again.

    Idempotent: a destination that is already a correct symlink - or an
    existing hard link sharing the repo file's inode - is a no-op.
    """
    repo_path = os.path.abspath(os.path.expanduser(repo_path))
    system_path = os.path.abspath(os.path.expanduser(system_path))

    if is_deployed(repo_path, system_path):
        if refresh == "relink" and link_is_stale(repo_path, system_path):
            os.remove(system_path)
            action = create_link(repo_path, system_path)
            print(f"  repo file changed since the link was made - re-{action} {system_path}\n         -> {repo_path}")
            return "relinked"
        print(f"  already deployed: {system_path}")
        return "noop"

    # A wrong-target or dangling link at the destination is just a pointer - drop it
    if os.path.islink(system_path):
        os.remove(system_path)
        print(f"  removed stale link at {system_path}")

    repo_exists = os.path.exists(repo_path)
    system_exists = os.path.exists(system_path)

    if repo_exists and not system_exists:
        action = create_link(repo_path, system_path)
        print(f"  {action} {system_path}\n         -> {repo_path}")
        return action
    if not repo_exists and system_exists:
        return _ingest_system_file(repo_path, system_path, ingest_system_if_exists)
    if repo_exists and system_exists:
        return _replace_system_file(repo_path, system_path, replace_system_if_exists, backup_root, repo_root, on_drift)
    print(f"  nothing to deploy: neither {repo_path} nor {system_path} exists")
    return "missing"


def _ingest_system_file(repo_path, system_path, ingest_system_if_exists):
    if not ingest_system_if_exists:
        print(f"  repo file missing; skipping ingestion of existing system file {system_path}")
        return "skipped"
    os.makedirs(os.path.dirname(repo_path), exist_ok=True)
    shutil.move(system_path, repo_path)
    print(f"  moved {system_path} into repo at {repo_path}")
    action = create_link(repo_path, system_path)
    print(f"  {action} {system_path}\n         -> {repo_path}")
    return "ingested"


def _replace_system_file(repo_path, system_path, replace_system_if_exists, backup_root, repo_root, on_drift="replace"):
    if not replace_system_if_exists:
        print(f"  both versions exist; skipping replacement of {system_path} - no changes made")
        return "skipped"
    backup_path = backup_system_file(system_path, repo_path, backup_root=backup_root, repo_root=repo_root)
    print(f"  backed up {system_path}\n         -> {backup_path}")
    adopting = on_drift == "adopt" and drift_is_newer_local_edit(repo_path, system_path)
    if adopting:
        adopt_system_file(system_path, repo_path)
        print(
            "  adopted the newer system edits into the repo file - the worktree is now dirty; "
            "git diff to review, then commit or revert"
        )
    if os.path.isdir(system_path):
        force_rmtree(system_path)
    else:
        force_remove_file(system_path)
    if not adopting:
        print("  replaced system version with the repo version (local edits live only in the backup)")
    action = create_link(repo_path, system_path)
    print(f"  {action} {system_path}\n         -> {repo_path}")
    return "adopted" if adopting else "replaced"


# %%
# System files #

# A method: system entry is a root-owned file outside the home directory
# (/etc/nut/upsmon.conf on the UPS pis is the case that named it). It is a
# copy, installed and kept current through `sudo -n`, because a link cannot do
# the job there: the daemon reading the file runs as its own service user,
# which cannot follow a link into a 0700 home, and a package upgrade treats the
# path as a conffile it may replace. The repo file is still the truth: status
# compares content hashes and owner/mode, deploy re-installs whatever differs
# and then runs the entry's reload command, so a pulled change reaches the
# running daemon on the next deploy. A deploy at a terminal with a system row
# to change asks for the sudo password once, up front; every step after that is
# still sudo -n. Without a terminal nothing prompts: without passwordless sudo
# the row reports NEEDS_SUDO and is left alone.


def file_owner_and_mode(path):
    """("user:group", "0640") of path, from its stat - readable or not."""
    return _owner_and_mode(os.stat(path))


def _owner_and_mode(info):
    """("user:group", "0640") of a stat result."""
    import grp
    import pwd

    try:
        user = pwd.getpwuid(info.st_uid).pw_name
    except KeyError:
        user = str(info.st_uid)
    try:
        group = grp.getgrgid(info.st_gid).gr_name
    except KeyError:
        group = str(info.st_gid)
    return f"{user}:{group}", f"{stat.S_IMODE(info.st_mode):04o}"


def _privileged(argv):
    """Run argv through SUDO_PREFIX. Returns (ok, output); never prompts (sudo -n)."""
    try:
        completed = subprocess.run(list(SUDO_PREFIX) + list(argv), capture_output=True, text=True, check=False)
    except OSError as error:
        return False, str(error)
    output = (completed.stdout + completed.stderr).strip()
    return completed.returncode == 0, output


def unlock_sudo_at_terminal(run=subprocess.call):
    """Ask for the sudo password once when a person is at the terminal, so the sudo -n steps after it can run."""
    if sys.stdin.isatty() and not _privileged(("true",))[0]:
        run(["sudo", "-v"])


def system_file_info(path):
    """
    (kind, "user:group", "0640") of path without following a link, kind being
    "link", "file" or "other"; None when nothing is there; "unreadable" when
    neither this user nor sudo -n can look.

    A root-only parent directory (/etc/sudoers.d is 0750 root) hides even a
    file's existence from the current user, and os.path.lexists reports that as
    missing, so a denied lstat asks sudo -n instead.
    """
    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except PermissionError:
        return _privileged_file_info(path)
    kind = "link" if stat.S_ISLNK(info.st_mode) else "file" if stat.S_ISREG(info.st_mode) else "other"
    return (kind, *_owner_and_mode(info))


def _privileged_file_info(path):
    """system_file_info through sudo -n stat, which does not follow links on either platform."""
    fmt = ("-f", "%HT|%Su:%Sg|%Lp") if system == "Darwin" else ("-c", "%F|%U:%G|%a")
    ok, output = _privileged(("stat",) + fmt + (path,))
    if ok and output.count("|") >= 2:
        kind_text, owner, mode = output.rsplit("|", 2)
        kind_text = kind_text.lower()
        kind = "link" if "link" in kind_text else "file" if "regular" in kind_text else "other"
        return kind, owner, f"{int(mode, 8):04o}"
    # stat failing while sudo itself works means the path is not there
    return None if _privileged(("true",))[0] else "unreadable"


def system_file_hash(path):
    """sha256 of a file the current user may not be able to read; None when sudo cannot read it either."""
    try:
        return _file_hash(path)
    except PermissionError:
        pass
    hasher = ("shasum", "-a", "256") if system == "Darwin" else ("sha256sum",)
    ok, output = _privileged(hasher + (path,))
    if not ok or not output:
        return None
    return output.split()[0]


def classify_system_entry(repo_path, system_path, owner, mode):
    """Health of one root-owned copy. Returns (status, detail) like classify_entry."""
    unreadable = "destination is unreadable and sudo -n cannot read it either; nothing can be checked here"
    if not os.path.exists(repo_path):
        return "REPO_MISSING", f"repo file {repo_path} does not exist"
    info = system_file_info(system_path)
    if info is None:
        return "NOT_DEPLOYED", "destination missing"
    if info == "unreadable":
        return "NEEDS_SUDO", unreadable
    kind, actual_owner, actual_mode = info
    if kind == "link":
        try:
            target = f" -> {os.readlink(system_path)}"
        except OSError:
            target = ""
        return "DIVERGED", f"destination is a link{target}; a system entry must be a real file"
    if kind != "file":
        return "DIVERGED", "destination is not a regular file"
    digest = system_file_hash(system_path)
    if digest is None:
        return "NEEDS_SUDO", unreadable
    if digest != _file_hash(repo_path):
        return "DIVERGED", "content differs from the repo file"
    if (actual_owner, actual_mode) != (owner, mode):
        return "WRONG_MODE", f"is {actual_owner} {actual_mode}; entry wants {owner} {mode}"
    return "OK", "root-owned copy matches the repo file"


def deploy_system_file(repo_path, system_path, owner, mode, reload=None, backup_root=None, repo_root=None):
    """
    Install repo_path at system_path as a copy owned by owner with mode, through
    sudo -n, and run reload afterwards when the content changed.

    A diverging regular file is backed up first (through sudo, then handed to the
    current user) so the pre-deploy content survives like it does for links.
    A wrong owner or mode on matching content is fixed in place without a
    reload - the daemon already holds the right bytes. Idempotent: OK is a
    no-op, and every sudo failure reports and leaves the destination alone.
    """
    repo_path = os.path.abspath(os.path.expanduser(repo_path))
    system_path = os.path.abspath(os.path.expanduser(system_path))
    status, detail = classify_system_entry(repo_path, system_path, owner, mode)
    if status == "OK":
        print(f"  already deployed: {system_path}")
        return "noop"
    if status == "REPO_MISSING":
        print(f"  nothing to deploy: {detail}")
        return "missing"
    if status == "NEEDS_SUDO":
        print(f"  skipped: {detail}")
        return "skipped"
    if status == "WRONG_MODE":
        for argv in (("chown", owner, system_path), ("chmod", mode, system_path)):
            ok, output = _privileged(argv)
            if not ok:
                print(f"  sudo -n {' '.join(argv)} failed: {output or 'no output'}")
                return "skipped"
        print(f"  set {owner} {mode} on {system_path} ({detail})")
        return "fixed_mode"
    info = system_file_info(system_path)
    kind = info[0] if isinstance(info, tuple) else None
    if kind == "file":
        backup_path = _backup_path(repo_path, backup_root, repo_root)
        for argv in (("cp", "-p", system_path, backup_path), ("chown", f"{os.getuid()}:{os.getgid()}", backup_path)):
            ok, output = _privileged(argv)
            if not ok:
                print(f"  sudo -n {' '.join(argv)} failed: {output or 'no output'}")
                return "skipped"
        print(f"  backed up {system_path}\n         -> {backup_path}")
    user, group = owner.split(":", 1)
    # mkdir -p rather than install -D: BSD install (macOS) has no -D
    steps = [("mkdir", "-p", os.path.dirname(system_path))]
    if kind == "link":
        steps.append(("rm", "-f", system_path))
    steps.append(("install", "-o", user, "-g", group, "-m", mode, repo_path, system_path))
    for argv in steps:
        ok, output = _privileged(argv)
        if not ok:
            print(f"  sudo -n {' '.join(argv)} failed: {output or 'no output'}")
            return "skipped"
    print(f"  installed {system_path} ({owner} {mode})\n         <- {repo_path}")
    if reload:
        ok, output = _privileged(("sh", "-c", reload))
        if not ok:
            print(f"  reload failed: {reload}\n         {output or 'no output'}")
            return "reload_failed"
        print(f"  reloaded: {reload}")
    return "installed"


# %%
# Copied files #

# A method: copy entry is a plain file owned by the current user, kept equal to
# the repo file by content hash, for a reader that resolves links and refuses a
# target outside its own tree. T3 Code's project icon is the case that named
# it: the asset server realpaths the icon and serves nothing that resolves
# outside the workspace, so a link into another repo shows no icon. No sudo,
# no owner or mode; drift is a content difference, and deploy backs up a
# diverging regular file before copying the repo file over it.


def classify_copy_entry(repo_path, dest):
    """Health of one user-owned copy. Returns (status, detail) like classify_entry."""
    if not os.path.exists(repo_path):
        return "REPO_MISSING", f"repo file {repo_path} does not exist"
    if not os.path.lexists(dest):
        return "NOT_DEPLOYED", "destination missing"
    if os.path.islink(dest):
        return "DIVERGED", f"destination is a link -> {os.readlink(dest)}; a copy entry must be a real file"
    if not os.path.isfile(dest):
        return "DIVERGED", "destination is not a regular file"
    if _file_hash(dest) != _file_hash(repo_path):
        return "DIVERGED", "content differs from the repo file"
    return "OK", "copy matches the repo file"


def deploy_copy_file(repo_path, dest, backup_root=None, repo_root=None):
    """
    Copy repo_path to dest. A diverging regular file is backed up first, a link
    is replaced, and a directory in the way is reported and left alone.
    Idempotent: a matching copy is a no-op.
    """
    repo_path = os.path.abspath(os.path.expanduser(repo_path))
    dest = os.path.abspath(os.path.expanduser(dest))
    status, detail = classify_copy_entry(repo_path, dest)
    if status == "OK":
        print(f"  already deployed: {dest}")
        return "noop"
    if status == "REPO_MISSING":
        print(f"  nothing to deploy: {detail}")
        return "missing"
    if os.path.isdir(dest) and not os.path.islink(dest):
        print(f"  skipped: {dest} is a directory; remove it by hand if the copy belongs there")
        return "skipped"
    if os.path.islink(dest):
        os.remove(dest)
    elif os.path.lexists(dest):
        backup_path = backup_system_file(dest, repo_path, backup_root, repo_root)
        print(f"  backed up {dest}\n         -> {backup_path}")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(repo_path, dest)
    print(f"  copied {dest}\n         <- {repo_path}")
    return "copied"


# %%
# Ingested files #

# A method: ingest entry runs the other way: on WORKTREE_HOST the machine's
# own file is copied into the repo on every deploy, to be committed by hand
# like the deployment map. The saved copy goes onto that machine only where
# the app has never run, or when --seed asks for it. It is for a file its app
# rewrites on its own and syncs between its own clients, where a link makes
# every machine's checkout dirty and a deployed copy fights the app (T3 Code's
# settings and keybindings are the case that named it). The repo copy is a
# record of how that one machine is set up; no other machine reads it. A .json
# file lands in the canonical form (see normalized_json) so an app that
# minifies its saves still diffs per key.
#
# The machine path may be a folder (Stream Deck's ProfilesV3). The repo copy is
# then a mirror of it: every file written the same way, and a file the machine
# no longer has removed, so the record never keeps a page the app deleted.

# Finder's bookkeeping, never part of a folder's record.
INGEST_IGNORED_NAMES = (".DS_Store",)


def ingested_content(system_path):
    """The bytes the repo copy of a machine file should hold: canonical JSON when it parses, else the file as it is."""
    if system_path.endswith(".json"):
        normalized = normalized_json(system_path)
        if normalized is not None:
            return normalized.encode("utf-8")
    with open(system_path, "rb") as file_handle:
        return file_handle.read()


def _folder_files(root):
    """Relative paths of the files under a folder, sorted, without Finder's bookkeeping."""
    found = []
    for folder, _, names in os.walk(root):
        for name in names:
            if name not in INGEST_IGNORED_NAMES:
                found.append(os.path.relpath(os.path.join(folder, name), root))
    return sorted(found)


def ingest_folder_changes(repo_path, system_path):
    """
    What a folder ingest would do, as (to_write, to_remove) lists of relative
    paths: a file is written when the repo copy lacks it or holds other bytes,
    and removed when the machine's folder no longer has it.
    """
    machine_files = _folder_files(system_path)
    to_write = []
    for relative in machine_files:
        repo_file = os.path.join(repo_path, relative)
        if os.path.isfile(repo_file):
            with open(repo_file, "rb") as file_handle:
                if file_handle.read() == ingested_content(os.path.join(system_path, relative)):
                    continue
        to_write.append(relative)
    to_remove = sorted(set(_folder_files(repo_path)) - set(machine_files))
    return to_write, to_remove


def _ingest_folder_refusal(repo_path):
    """Why a folder cannot be mirrored into this repo path, or None when it can."""
    if os.path.isfile(repo_path):
        return "the machine path is a folder and the repo copy is a file"
    if os.path.exists(os.path.join(repo_path, ".git")):
        return "the repo path is a checkout's root; a folder ingest removes files, so it needs a folder of its own"
    return None


def _classify_ingest_folder(repo_path, system_path):
    to_write, to_remove = ingest_folder_changes(repo_path, system_path)
    if not to_write and not to_remove:
        return "OK", "repo copy matches the machine's folder"
    return (
        "DIVERGED",
        f"repo copy differs from the machine's folder ({len(to_write)} to write, {len(to_remove)} to remove)",
    )


def _ingest_machine_folder(repo_path, system_path):
    """Make the repo folder a mirror of the machine's folder. The machine's folder is only read."""
    refusal = _ingest_folder_refusal(repo_path)
    if refusal:
        print(f"  skipped: {refusal}")
        return "skipped"
    to_write, to_remove = ingest_folder_changes(repo_path, system_path)
    for relative in to_write:
        repo_file = os.path.join(repo_path, relative)
        os.makedirs(os.path.dirname(repo_file), exist_ok=True)
        with open(repo_file, "wb") as file_handle:
            file_handle.write(ingested_content(os.path.join(system_path, relative)))
    for relative in to_remove:
        os.remove(os.path.join(repo_path, relative))
    for folder, _, _ in os.walk(repo_path, topdown=False):
        if folder != repo_path and not os.listdir(folder):
            os.rmdir(folder)
    print(f"  ingested {system_path}\n         -> {repo_path}")
    print(f"  {len(to_write)} written, {len(to_remove)} removed")
    print("  the worktree is now dirty: git diff to review, then commit")
    return "ingested"


def classify_ingest_entry(repo_path, system_path, marker=None):
    """
    How the machine's copy and the saved one stand. Returns (status, detail) like classify_entry.

    With a marker path the entry is guarded, which is how every manifest entry
    runs: OK, DIVERGED (the machine's copy is recorded), NOT_DEPLOYED (the saved
    copy is put on a machine the app has never run on) or UNSEEDED (both exist,
    differ and have never matched here, so neither is touched). Without one the
    saved copy simply follows the machine.
    """
    matched_before = marker is not None and os.path.exists(marker)
    unguarded = marker is None or matched_before or not os.path.exists(repo_path)
    if not os.path.exists(system_path):
        if unguarded:
            return "OK", "the machine has no such file; nothing to ingest"
        if not os.path.isdir(os.path.dirname(system_path)):
            return "NOT_DEPLOYED", "this machine has no copy and the app has never run here"
        return "UNSEEDED", "the app has run here without the saved copy and has not written this one yet"
    if os.path.isdir(system_path):
        if _ingest_folder_refusal(repo_path):
            return "DIVERGED", _ingest_folder_refusal(repo_path)
        status, detail = _classify_ingest_folder(repo_path, system_path)
    elif is_deployed(repo_path, system_path):
        return "OK", "the machine's file is still a link to the repo file"
    else:
        status, detail = "DIVERGED", "repo copy differs from the machine's file"
        if os.path.isfile(repo_path):
            with open(repo_path, "rb") as file_handle:
                if file_handle.read() == ingested_content(system_path):
                    status, detail = "OK", "repo copy matches the machine's file"
    if status == "DIVERGED" and not unguarded:
        return "UNSEEDED", "this machine's copy has never matched the saved one"
    return status, detail


def mark_ingest_matched(marker):
    """Note that this machine's copy of an ingest entry has matched the saved one."""
    if marker:
        os.makedirs(os.path.dirname(marker), exist_ok=True)
        with open(marker, "a", encoding="utf-8"):
            pass


def seed_machine_copy(repo_path, system_path, marker=None):
    """
    Put the saved copy on the machine, file or folder. A copy the machine
    already has is backed up to data/config_backups first.
    """
    if os.path.lexists(system_path):
        backup_path = backup_system_file(system_path, repo_path)
        print(f"  backed up {system_path}\n         -> {backup_path}")
        if os.path.isdir(system_path) and not os.path.islink(system_path):
            shutil.rmtree(system_path)
        else:
            os.remove(system_path)
    os.makedirs(os.path.dirname(system_path), exist_ok=True)
    if os.path.isdir(repo_path):
        shutil.copytree(repo_path, system_path)
    else:
        shutil.copyfile(repo_path, system_path)
    mark_ingest_matched(marker)
    print(f"  seeded {system_path}\n         <- {repo_path}")
    return "seeded"


def ingest_machine_file(repo_path, system_path, marker=None, decided=None, force=None, name=None):
    """
    Bring one ingest entry into line. A machine copy that differs is written
    over the repo copy (a folder is mirrored file by file), leaving the
    machine's copy alone; the worktree turns dirty for the user to review and
    commit, and deploy never commits. A machine the app has never run on gets
    the saved copy instead. Idempotent: matching copies are a no-op.

    decided is the status worked out before any entry was touched, so seeding
    one file of an app's folder does not make its sibling look like the app had
    already run. force is "seed" or "record", the two ways out of UNSEEDED.
    """
    repo_path = os.path.abspath(os.path.expanduser(repo_path))
    system_path = os.path.abspath(os.path.expanduser(system_path))
    status = decided or classify_ingest_entry(repo_path, system_path, marker)[0]
    if force == "seed":
        if not os.path.exists(repo_path):
            print("  skipped: there is no saved copy to put on this machine")
            return "skipped"
        return seed_machine_copy(repo_path, system_path, marker)
    if force == "record":
        if not os.path.exists(system_path):
            print("  skipped: this machine has no copy to record")
            return "skipped"
        status = classify_ingest_entry(repo_path, system_path)[0]
    if status == "OK":
        if os.path.exists(system_path) and os.path.exists(repo_path):
            mark_ingest_matched(marker)
        print("  nothing to ingest: the saved copy already matches")
        return "noop"
    if status == "NOT_DEPLOYED":
        return seed_machine_copy(repo_path, system_path, marker)
    if status == "UNSEEDED":
        label = name or "<entry>"
        if not os.path.exists(system_path):
            print("  left alone: the app has run here without the saved copy and has not written this one yet.")
            print(f"  Quit the app, then run deploy with --seed {label} to put the saved copy here.")
            return "skipped"
        print("  left alone: this machine's copy has never matched the saved one.")
        print(f"  Quit the app, then run deploy with --seed {label} to put the saved copy here,")
        print(f"  or with --record {label} to save this machine's copy over the saved one.")
        return "skipped"
    if os.path.isdir(system_path):
        result = _ingest_machine_folder(repo_path, system_path)
    else:
        os.makedirs(os.path.dirname(repo_path), exist_ok=True)
        with open(repo_path, "wb") as file_handle:
            file_handle.write(ingested_content(system_path))
        print(f"  ingested {system_path}\n         -> {repo_path}")
        print("  the worktree is now dirty: git diff to review, then commit")
        result = "ingested"
    if result == "ingested":
        mark_ingest_matched(marker)
    return result


# %%
# Manifest #


def overlay_owner_context(overlay_dir, overlay_root=None):
    """
    The context an overlay repo belongs to: a ``*_credentials`` repo is its
    own context; an opt-in overlay named ``<context>_<gate>`` after a
    credentials context cloned here belongs to that context (the fold the
    map draws, ``acme_dev`` -> ``acme``); any other opt-in overlay belongs to
    the context whose repos file declares it. ``None`` when nothing here
    claims it, which leaves that overlay ungated.
    """
    root = overlay_root or grandparent_dir
    dirname = os.path.basename(os.path.normpath(overlay_dir))
    if dirname.endswith(CREDENTIALS_SUFFIX):
        return credentials_context(overlay_dir)
    contexts = [credentials_context(path) for path in find_credentials_dirs(root)]
    for context in sorted(contexts, key=len, reverse=True):
        if dirname.startswith(f"{context}_"):
            return context
    for credentials_dir in find_credentials_dirs(root):
        context = credentials_context(credentials_dir)
        if not os.path.exists(os.path.join(credentials_dir, f"{context}_repos.yaml")):
            continue
        names, _ = load_context_repo_names(context, root)
        if dirname in names:
            return context
    return None


def member_overlay_dirs(hostname=None, overlay_root=None):
    """
    Split the cloned overlay repos into ``(loaded, skipped)``: the ones whose
    context this machine is in, and ``[(overlay_dir, context), ...]`` for the
    ones it is not. Membership is the machine's inventory record
    (inventory_tools.record_contexts), so a checkout that is on the box for
    another reason - elitedesk holds a client's credentials repo only as its
    git hub - contributes nothing. A machine no inventory lists loads every
    overlay it has cloned; an opt-in overlay no repos file declares does too.
    """
    root = overlay_root or grandparent_dir
    member = host_member_contexts(hostname or get_uppercase_hostname(), root)
    loaded, skipped = [], []
    for overlay_dir in find_overlay_dirs(root):
        owner = overlay_owner_context(overlay_dir, root)
        if member is not None and owner is not None and owner not in member:
            skipped.append((overlay_dir, owner))
        else:
            loaded.append(overlay_dir)
    return loaded, skipped


def discover_manifests():
    """
    Locate every manifest to load: the main deploy_manifest.yaml (repo paths
    relative to REPO_ROOT) plus, for each sibling overlay repo this machine is
    a member of (member_overlay_dirs), an optional overlay manifest named
    ``<context>_manifest.yaml`` whose repo paths are relative to that overlay
    repo's root. Overlay repos are every ``*_credentials`` repo plus any
    sibling that opts in by declaring such a file (see find_overlay_dirs).
    Returns a list of (manifest_path, base_dir) pairs, overlays sorted for
    determinism.
    """
    manifests = [(os.path.join(REPO_ROOT, "deploy_manifest.yaml"), REPO_ROOT)]
    for overlay_dir in member_overlay_dirs()[0]:
        overlay = os.path.join(overlay_dir, f"{overlay_context(overlay_dir)}_manifest.yaml")
        if os.path.exists(overlay):
            manifests.append((overlay, overlay_dir))
    return manifests


def load_manifests(manifest_path=None, inventory_path=None):
    """
    Load the main manifest plus every discovered overlay manifest, returning
    (entries, manifest_paths). Each entry is stamped with the internal keys
    ``_base_dir`` (its manifest's repo root, which build_plan joins ``repo``
    against) and ``_manifest`` (for error messages). Entry names must be
    unique across ALL loaded manifests.

    Passing manifest_path (the --manifest test escape hatch) loads only that
    single file, repo paths relative to the dotfiles REPO_ROOT, skipping
    overlay discovery.

    ``hosts`` filters are only allowed in overlay manifests: only an overlay
    travels with the inventory that knows its names, so a filter in the main
    manifest would fail host validation on any machine that clones a
    different subset of credentials repos.
    """
    located = [(manifest_path, REPO_ROOT)] if manifest_path else discover_manifests()
    main_manifest = None if manifest_path else located[0][0]
    entries = []
    seen: dict = {}
    for path, base_dir in located:
        for entry in expand_context_repo_entries(_parse_manifest_file(path), base_dir):
            if path == main_manifest and entry.get("hosts"):
                raise ValueError(
                    f"Manifest entry '{entry['name']}' in {path} uses a hosts filter; hosts "
                    "filters are only allowed in overlay manifests (move the entry to the "
                    "relevant <context>_manifest.yaml, which travels with the clones that "
                    "know those machine names)"
                )
            if entry["name"] in seen:
                raise ValueError(
                    f"Duplicate manifest entry name '{entry['name']}' in {path} "
                    f"(already defined in {seen[entry['name']]})"
                )
            seen[entry["name"]] = path
            entry["_base_dir"] = base_dir
            entry["_manifest"] = path
            entries.append(entry)
    validate_manifest_hosts(entries, inventory_path)
    return entries, [path for path, _ in located]


def load_manifest(manifest_path=None, inventory_path=None):
    """Load and validate a single manifest file (no overlay discovery), returning its entry dicts."""
    entries = expand_context_repo_entries(_parse_manifest_file(manifest_path or MANIFEST_PATH), REPO_ROOT)
    validate_manifest_hosts(entries, inventory_path)
    return entries


def _parse_manifest_file(manifest_path):
    """Parse one manifest file and validate the entry schema, returning a list of entry dicts."""
    with open(manifest_path, "r", encoding="utf-8") as file_handle:
        entries = yaml.safe_load(file_handle) or []
    if not isinstance(entries, list):
        raise ValueError(f"Manifest {manifest_path} must be a YAML list of entries")
    for entry in entries:
        if not isinstance(entry, dict) or "name" not in entry or "repo" not in entry:
            raise ValueError(f"Manifest entry must be a mapping with 'name' and 'repo' keys: {entry}")
        method = entry.get("method", "symlink")
        if method not in ("symlink", "none", "system", "copy", "ingest"):
            raise ValueError(f"Manifest entry {entry['name']} has invalid method: {method}")
        _validate_system_keys(entry)
        if method in ("copy", "ingest") and (
            entry.get("on_drift", "replace") != "replace" or entry.get("refresh", "none") != "none"
        ):
            raise ValueError(
                f"Manifest entry {entry['name']} is method: {method}, which takes neither on_drift nor refresh"
            )
        on_drift = entry.get("on_drift", "replace")
        if on_drift not in ("replace", "adopt"):
            raise ValueError(
                f"Manifest entry {entry['name']} has invalid on_drift: {on_drift} (use 'replace' or 'adopt')"
            )
        refresh = entry.get("refresh", "none")
        if refresh not in ("none", "relink"):
            raise ValueError(f"Manifest entry {entry['name']} has invalid refresh: {refresh} (use 'none' or 'relink')")
        requires = entry.get("requires")
        if requires is not None:
            paths = requires if isinstance(requires, list) else [requires]
            if not paths or any(not isinstance(path, str) or not path.strip() for path in paths):
                raise ValueError(
                    f"Manifest entry {entry['name']} has invalid requires "
                    f"(must be a non-empty path or list of paths): {requires}"
                )
        if "generated" in entry and not isinstance(entry["generated"], bool):
            raise ValueError(f"Manifest entry {entry['name']} has non-boolean generated: {entry['generated']}")
        _validate_context_repo_keys(entry, manifest_path)
    return entries


def _validate_system_keys(entry):
    """owner / mode / reload belong to method: system, which needs a quoted octal mode and posix dests only."""
    name = entry["name"]
    present = [key for key in SYSTEM_ENTRY_KEYS if key in entry]
    if entry.get("method", "symlink") != "system":
        if present:
            raise ValueError(f"Manifest entry {name} has {', '.join(present)}, which only method: system takes")
        return
    mode = entry.get("mode")
    if not isinstance(mode, str) or not re.fullmatch(r"0[0-7]{3}", mode):
        raise ValueError(f'Manifest entry {name} needs mode as a quoted octal string such as "0640" (got {mode!r})')
    owner = entry.get("owner", SYSTEM_DEFAULT_OWNER)
    if not isinstance(owner, str) or not re.fullmatch(r"[A-Za-z_][\w.-]*:[A-Za-z_][\w.-]*", owner):
        raise ValueError(f"Manifest entry {name} has invalid owner: {owner!r} (use user:group)")
    reload = entry.get("reload")
    if reload is not None and (not isinstance(reload, str) or not reload.strip()):
        raise ValueError(f"Manifest entry {name} has invalid reload: {reload!r} (a shell command, run through sudo -n)")
    if entry.get("on_drift", "replace") != "replace" or entry.get("refresh", "none") != "none":
        raise ValueError(f"Manifest entry {name} is method: system, which takes neither on_drift nor refresh")
    if "windows" in (entry.get("dest") or {}):
        raise ValueError(f"Manifest entry {name} is method: system, which has no windows dest (sudo and owners)")


# %%
# Per-repo expansion #

# One entry, one link per repo of a context: the entry's dest names the checkout
# with {context_repo}, and the loader expands it over every repo the context's
# <context>_repos.yaml declares (the same list clone_repos.py offers to clone),
# so adding a repo to a context needs no manifest edit. The expansion happens at
# load time, so deploy, status, prune and the map only ever see plain entries.
CONTEXT_REPO_TOKEN = "{context_repo}"
CONTEXT_REPO_KEYS = ("per_context_repo", "extra_repos", "exclude_repos")


def _is_name_list(value):
    return isinstance(value, list) and bool(value) and all(isinstance(item, str) and item.strip() for item in value)


def _validate_context_repo_keys(entry, manifest_path, allow_literal_token=False):
    """
    Schema check for per_context_repo / extra_repos / exclude_repos and the
    {context_repo} token. allow_literal_token is for removals files: a removal
    may name the placeholder literally, because that is the path an older
    deploy that knew no placeholder actually wrote.
    """
    spec = entry.get("per_context_repo")
    for key in ("extra_repos", "exclude_repos"):
        value = entry.get(key)
        if value is None:
            continue
        if spec is None:
            raise ValueError(f"Manifest entry {entry['name']} in {manifest_path} sets {key} without per_context_repo")
        if not _is_name_list(value):
            raise ValueError(
                f"Manifest entry {entry['name']} in {manifest_path} has invalid {key} "
                f"(must be a non-empty list of repo names): {value}"
            )
    if spec is None:
        if not allow_literal_token and any(
            CONTEXT_REPO_TOKEN in str(path) for path in (entry.get("dest") or {}).values()
        ):
            raise ValueError(
                f"Manifest entry {entry['name']} in {manifest_path} uses {CONTEXT_REPO_TOKEN} in its dest "
                "without per_context_repo"
            )
        return
    if spec is not True and not (isinstance(spec, str) and spec.strip()) and not _is_name_list(spec):
        raise ValueError(
            f"Manifest entry {entry['name']} in {manifest_path} has invalid per_context_repo "
            f"(must be true, a context name or a list of context names): {spec}"
        )
    dests = entry.get("dest") or {}
    if not dests or any(CONTEXT_REPO_TOKEN not in str(path) for path in dests.values()):
        raise ValueError(
            f"Manifest entry {entry['name']} in {manifest_path} uses per_context_repo but every dest "
            f"must contain {CONTEXT_REPO_TOKEN} (otherwise each repo's link would land on one path)"
        )


def find_repos_config(context, overlay_root=None):
    """
    The ``<context>_repos.yaml`` for a context: dotfiles' own file for the
    ``dotfiles`` context, otherwise the sibling overlay repo whose context token
    matches (``acme_credentials`` -> ``acme``, ``acme_dev`` -> ``acme_dev``).
    """
    overlay_root = overlay_root or grandparent_dir
    for directory in [REPO_ROOT] + find_overlay_dirs(overlay_root):
        if overlay_context(directory) != context:
            continue
        path = os.path.join(directory, f"{context}_repos.yaml")
        if os.path.exists(path):
            return path
    raise ValueError(f"No {context}_repos.yaml found for context '{context}' under {overlay_root}")


def load_context_repo_names(context, overlay_root=None):
    """
    Checkout directory names a context declares, in file order. Returns
    (names, config_path).

    An entry's ``dir`` wins over its ``name`` when set - that is the folder
    clone_repos.py actually creates under gitDir (a repo cloned under a
    clearer local name), so it is the only value {context_repo} can usefully
    expand to. Substituting ``name`` there builds destinations under a folder
    that never exists, so every link for such a repo silently skips as
    SKIP_REQUIRES.
    """
    path = find_repos_config(context, overlay_root)
    with open(path, "r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    names = []
    for repo in data.get("repos") or []:
        if not isinstance(repo, dict) or not repo.get("name"):
            raise ValueError(f"Repos entry without a name in {path}: {repo}")
        names.append(str(repo.get("dir") or repo["name"]))
    return names, path


def context_repo_cloned(context, overlay_root=None):
    """
    Whether the repo that holds a context's ``<context>_repos.yaml`` is cloned
    here: dotfiles itself, a ``<context>_credentials`` repo, or an opt-in
    overlay named after the context.
    """
    overlay_root = overlay_root or grandparent_dir
    return any(overlay_context(directory) == context for directory in [REPO_ROOT] + find_overlay_dirs(overlay_root))


_NOTED_ABSENT_CONTEXTS: set = set()


def note_absent_context(entry_name, context):
    """Say once per run that a per-repo entry skips a context whose repos file is not on this machine."""
    if context in _NOTED_ABSENT_CONTEXTS:
        return
    _NOTED_ABSENT_CONTEXTS.add(context)
    print(
        f"note: {entry_name} and any other per-repo entry skip the {context} repos: "
        f"{context}_credentials is not cloned here, so its {context}_repos.yaml cannot be read",
        file=sys.stderr,
    )


def expand_context_repo_entries(entries, base_dir, overlay_root=None):
    """
    Replace every ``per_context_repo`` entry with one plain entry per repo.

    ``per_context_repo: true`` means the manifest's own context; a name or a
    list of names reads those contexts' repos files instead (an opt-in overlay
    such as ``acme_dev`` targets ``acme``'s repos that way). ``extra_repos``
    appends checkouts no repos file lists (typically the credentials repo
    itself); ``exclude_repos`` drops names, and must name only repos that were
    listed, so a typo fails instead of silently excluding nothing. Names here
    are checkout directories (an entry's ``dir`` when it has one).

    Each expansion is named ``<entry>__<repo>``, has {context_repo} replaced in
    dest and requires, and gates on the checkout existing - a repo this machine
    never cloned is a clean skip, never a folder created for it.

    A context whose repos file lives in a repo not cloned here (a dev overlay
    cloned before its credentials repo) contributes no repos, with one note,
    rather than failing the whole deploy: its checkouts would all skip anyway.
    A cloned context repo that lacks the file still raises.
    """
    expanded = []
    for entry in entries:
        spec = entry.get("per_context_repo")
        if spec is None:
            expanded.append(entry)
            continue
        if spec is True:
            contexts = [overlay_context(base_dir)]
        else:
            contexts = [spec] if isinstance(spec, str) else list(spec)
        names: list = []
        absent = [context for context in contexts if not context_repo_cloned(context, overlay_root)]
        for context in absent:
            note_absent_context(entry["name"], context)
        for context in contexts:
            if context in absent:
                continue
            names.extend(name for name in load_context_repo_names(context, overlay_root)[0] if name not in names)
        names.extend(name for name in entry.get("extra_repos") or [] if name not in names)
        excluded = list(entry.get("exclude_repos") or [])
        # an absent context's repos are unknown here, so an exclusion naming one cannot be checked
        unknown = [name for name in excluded if name not in names] if not absent else []
        if unknown:
            raise ValueError(
                f"Manifest entry {entry['name']} excludes repos none of its contexts "
                f"({', '.join(contexts)}) declare: {', '.join(unknown)}"
            )
        template = {key: value for key, value in entry.items() if key not in CONTEXT_REPO_KEYS}
        for name in names:
            if name in excluded:
                continue
            clone = dict(template)
            clone["name"] = f"{entry['name']}__{name}"
            clone["dest"] = {
                platform: str(path).replace(CONTEXT_REPO_TOKEN, name) for platform, path in entry["dest"].items()
            }
            requires = entry.get("requires")
            requires = [requires] if isinstance(requires, str) else list(requires or [])
            requires = [path.replace(CONTEXT_REPO_TOKEN, name) for path in requires]
            checkout = f"{{repo_parent}}/{name}"
            if checkout not in requires:
                requires.insert(0, checkout)
            clone["requires"] = requires
            clone["_context_repo"] = name
            clone["_expanded_from"] = entry["name"]
            expanded.append(clone)
    return expanded


def validate_manifest_hosts(entries, inventory_path=None):
    """
    Raise if any manifest hosts entry names a machine missing from the host
    inventories - the single source of truth for machine names - so a typo or
    invented hostname fails loudly instead of silently deploying to (or
    skipping) the wrong machines.

    By default the check runs against the UNION of every sibling
    ``*_credentials`` repo's inventory (``<context>_hosts.json``); machines with no inventory at all (no
    credentials repos cloned) skip it. Passing inventory_path validates
    against that single file instead (tests).
    """
    if inventory_path is not None:
        if not os.path.exists(inventory_path):
            return
        known_hosts = load_inventory_hostnames(inventory_path)
        source = inventory_path
    else:
        known_hosts, inventory_paths = load_union_inventory_hostnames(grandparent_dir)
        if not inventory_paths:
            return
        source = ", ".join(inventory_paths)
    unknown = [
        f"{entry['name']}: {host}"
        for entry in entries
        for host in entry.get("hosts") or []
        if str(host).split(".")[0].upper() not in known_hosts
    ]
    if unknown:
        raise ValueError(
            f"Manifest hosts not found in inventory {source} "
            f"(fix the manifest name or add the machine to the inventory): {', '.join(unknown)}"
        )


def short_host_token(hostname):
    """Lowercase short (pre-dot) hostname - the token used in variant filenames."""
    return (hostname or "").split(".")[0].lower()


def _variant_path(repo_path, token):
    """<dir>/<base><ext> -> <dir>/<base>.<token><ext> per the variant naming convention."""
    directory, filename = os.path.split(repo_path)
    base, ext = os.path.splitext(filename)
    return os.path.join(directory, f"{base}.{token}{ext}")


def _any_variant_exists(repo_path):
    """True when at least one <base>.<token><ext> sibling of repo_path exists."""
    directory, filename = os.path.split(repo_path)
    base, ext = os.path.splitext(filename)
    pattern = os.path.join(glob.escape(directory), f"{glob.escape(base)}.*{ext}")
    return bool(glob.glob(pattern))


def resolve_repo_variant(repo_path, hostname, platform_key):
    """
    Resolve a manifest repo path to its per-host / per-platform variant file,
    named <base>.<token>.<ext> with a lowercase token (see CLAUDE.md conventions).

    Resolution order: exact hostname (short pre-dot name, case-insensitive) ->
    platform -> bare default. Returns (path, applies):
    - (variant_path, True) when a host or platform variant exists;
    - (repo_path, True) when the bare file exists, or when nothing related
      exists at all (so a bad manifest path still surfaces as REPO_MISSING);
    - (repo_path, False) when only variants for *other* hosts exist - the
      entry simply does not apply to this machine.
    """
    host_token = short_host_token(hostname)
    tokens = ([host_token] if host_token else []) + list(PLATFORM_FILE_TOKENS.get(platform_key, (platform_key,)))
    for token in tokens:
        candidate = _variant_path(repo_path, token)
        if os.path.exists(candidate):
            return candidate, True
    if os.path.exists(repo_path) or not _any_variant_exists(repo_path):
        return repo_path, True
    return repo_path, False


def expand_path(raw_path, hostname="", repo_root=None):
    """
    Expand ~ and the two manifest placeholders: {host} becomes the lowercase
    short hostname (same token as variant filenames) and {repo_parent} the
    directory containing the DOTFILES checkout (e.g. ~/GitHub) - always, even
    for entries loaded from an overlay manifest.

    Returns a path in the platform's native separators. Manifest dest strings
    are written with forward slashes, so on Windows an expanded ~ produced
    mixed separators ("C:\\Users\\jason\\GitHub/load-log/.env") that leaked into
    the status report. normpath is a no-op on POSIX.
    """
    raw_path = raw_path.replace("{host}", short_host_token(hostname))
    raw_path = raw_path.replace("{repo_parent}", os.path.dirname(repo_root or REPO_ROOT))
    return os.path.normpath(os.path.expanduser(raw_path))


def resolve_dest(entry, platform_key, hostname="", repo_root=None):
    """Return the expanded destination path for this platform, or None if not applicable."""
    dest = entry.get("dest") or {}
    raw_dest = dest.get(platform_key)
    if not raw_dest:
        return None
    return expand_path(raw_dest, hostname, repo_root)


def adopts_here(hostname):
    """True on the one machine whose worktree a deploy may dirty (WORKTREE_HOST)."""
    return short_host_token(hostname) == WORKTREE_HOST


def host_allowed(entry, hostname):
    """Apply the optional hosts filter, matching full or short (pre-dot) hostname."""
    hosts = entry.get("hosts")
    if not hosts:
        return True
    hostname = (hostname or "").upper()
    short_hostname = hostname.split(".")[0]
    return any(str(host).upper() in (hostname, short_hostname) for host in hosts)


def build_plan(entries, platform_key, hostname, repo_root=None, assume_requires=False):
    """
    Turn manifest entries into plan rows: apply / none / skip_host / skip_platform / skip_requires / skip_variant.

    assume_requires treats every ``requires`` precondition as met. Deploying
    never uses it - a missing checkout must still skip. deploy_map.py does, so
    the fleet-wide map it draws does not change shape depending on which repos
    the machine that regenerated it happens to have cloned.
    """
    repo_root = repo_root or REPO_ROOT
    plan = []
    for entry in entries:
        row = {
            "name": entry["name"],
            # each entry's repo path resolves against its own manifest's repo root
            # (overlay entries live in their *_credentials repo, not in dotfiles).
            # normpath because manifest repo values use forward slashes, which
            # os.path.join leaves untouched inside the joined segment.
            "repo": os.path.normpath(os.path.join(entry.get("_base_dir") or repo_root, entry["repo"])),
            "method": entry.get("method", "symlink"),
            # adopt only ever happens on WORKTREE_HOST; elsewhere the entry
            # deploys as replace and status says where adoption lives.
            "on_drift": entry.get("on_drift", "replace") if adopts_here(hostname) else "replace",
            # where an ingest entry notes that this machine's copy has matched the saved one
            "marker": os.path.join(repo_root, INGEST_MATCHED_DIR, entry["name"]),
            "adopt_elsewhere": entry.get("on_drift", "replace") == "adopt" and not adopts_here(hostname),
            # relink entries: an app caches this file, so a pull that changes it
            # needs the link re-created for the app to notice (see link_is_stale)
            "refresh": entry.get("refresh", "none"),
            # method: system rows: who owns the installed copy, its mode, and the
            # command that makes the daemon re-read it after a change
            "owner": entry.get("owner", SYSTEM_DEFAULT_OWNER),
            "mode": entry.get("mode"),
            "reload": entry.get("reload"),
            "note": entry.get("note", ""),
            "requires": None,
            "dest": None,
            "action": "apply",
        }
        if row["method"] == "none":
            row["action"] = "none"
        elif not host_allowed(entry, hostname) or (row["method"] == "ingest" and not adopts_here(hostname)):
            # an ingest entry writes the repo copy, so it runs on WORKTREE_HOST alone
            row["action"] = "skip_host"
        else:
            row["dest"] = resolve_dest(entry, platform_key, hostname, repo_root)
            if row["dest"] is None:
                row["action"] = "skip_platform"
            elif not requires_satisfied(entry, row, hostname, repo_root, assume_requires):
                row["action"] = "skip_requires"
            else:
                row["repo"], applies = resolve_repo_variant(row["repo"], hostname, platform_key)
                if not applies:
                    row["action"] = "skip_variant"
        plan.append(row)
    return plan


def requires_satisfied(entry, row, hostname, repo_root, assume_requires=False):
    """
    Apply the optional requires precondition: a path or list of paths
    (placeholder-expanded) that must ALL already exist for the entry to
    deploy on this machine (assume_requires skips the existence check - see
    build_plan).

    Use it for dests inside sibling repo checkouts: without it, deploying on a
    machine that never cloned the repo would silently create the repo's folder
    (and break a later git clone into it). List both the dest repo and the
    source (credentials) repo so the entry follows the clones, not a host
    whitelist. Configs that OWN their destination dir (~/.config/nvim,
    ~/.claude, ...) should NOT set requires - creating those dirs is wanted.
    """
    requires = entry.get("requires")
    if not requires or assume_requires:
        return True
    paths = requires if isinstance(requires, list) else [requires]
    expanded = [expand_path(path, hostname, repo_root) for path in paths]
    missing = [path for path in expanded if not os.path.exists(path)]
    row["requires"] = ", ".join(missing or expanded)
    return not missing


# %%
# Status #


def classify_entry(repo_path, system_path, refresh="none"):
    """Classify the deployment health of one destination. Returns (status, detail)."""
    if not os.path.exists(repo_path):
        return "REPO_MISSING", f"repo file {repo_path} does not exist"
    if not os.path.lexists(system_path):
        return "NOT_DEPLOYED", "destination missing"
    if os.path.islink(system_path):
        if not os.path.exists(system_path):
            return "BROKEN_LINK", f"dangling link -> {os.readlink(system_path)}"
        if os.path.realpath(system_path) == os.path.realpath(repo_path):
            if refresh == "relink" and link_is_stale(repo_path, system_path):
                return (
                    "STALE_LINK",
                    "link resolves to repo file but predates its content; the app still holds the old copy",
                )
            return "OK", "link resolves to repo file"
        return "WRONG_TARGET", f"link resolves to {os.path.realpath(system_path)}"
    if os.path.isdir(system_path):
        return "NOT_A_LINK", "destination is a real directory; deploy would back it up and replace it with a link"
    if is_hard_link_to(repo_path, system_path):
        return "OK", "hard link shares the repo file's inode"
    if _file_hash(system_path) == _file_hash(repo_path):
        return "NOT_A_LINK", "regular file; content matches repo (orphaned hard link or not yet linked)"
    return "NOT_A_LINK", "regular file; content diverges from repo (orphaned hard link after git pull?)"


def classify_row(row):
    """classify_entry or its system, copy or ingest twin, whichever the row's method needs."""
    if row["method"] == "system":
        return classify_system_entry(row["repo"], row["dest"], row["owner"], row["mode"])
    if row["method"] == "copy":
        return classify_copy_entry(row["repo"], row["dest"])
    if row["method"] == "ingest":
        return classify_ingest_entry(row["repo"], row["dest"], row.get("marker"))
    return classify_entry(row["repo"], row["dest"], row.get("refresh", "none"))


def planned_action(status, on_drift="replace", method="symlink"):
    """Human description of what deploy would do for a given status."""
    if method == "system":
        return {
            "OK": "no action needed",
            "NOT_DEPLOYED": "deploy would install the repo file as a root-owned copy (sudo -n) and run the reload",
            "DIVERGED": "deploy would back up the system file to data/config_backups, install the repo file over it "
            "(sudo -n) and run the reload",
            "WRONG_MODE": "deploy would chown/chmod the copy to the entry's owner and mode (sudo -n), no reload",
            "NEEDS_SUDO": "nothing: passwordless sudo is not available here, so the entry is left alone",
            "REPO_MISSING": "nothing to deploy (repo file missing)",
        }.get(status, "unknown")
    if method == "copy":
        return {
            "OK": "no action needed",
            "NOT_DEPLOYED": "deploy would copy the repo file to the destination",
            "DIVERGED": "deploy would back up a diverging file to data/config_backups (a link is just removed), "
            "then copy the repo file over it",
            "REPO_MISSING": "nothing to deploy (repo file missing)",
        }.get(status, "unknown")
    if method == "ingest":
        return {
            "OK": "no action needed",
            "DIVERGED": "deploy would write the machine's file over the repo copy and leave the worktree dirty "
            "(git diff to review, then commit); the machine's file is not touched",
            "NOT_DEPLOYED": "deploy would put the saved copy on this machine, before the app first runs",
            "UNSEEDED": "deploy leaves both alone. Quit the app, then run deploy with --seed <name> to put the "
            "saved copy here, or, when this machine has a copy, with --record <name> to save it over the saved one",
        }.get(status, "unknown")
    if status == "NOT_A_LINK" and on_drift == "adopt":
        return (
            "deploy would back up the system file, adopt its content into the repo working tree if it is "
            "the newer diverging side (git diff to review), then replace it with a link to the repo version"
        )
    descriptions = {
        "OK": "no action needed",
        "NOT_DEPLOYED": "deploy would create symlink at destination",
        "BROKEN_LINK": "deploy would remove the stale link and create symlink",
        "WRONG_TARGET": "deploy would remove the stale link and create symlink",
        "NOT_A_LINK": "deploy would back up the system file to data/config_backups, then replace it with a link "
        "to the repo version",
        "STALE_LINK": "deploy would re-create the link so the app re-reads the pulled content",
        "REPO_MISSING": "nothing to deploy (repo file missing)",
    }
    return descriptions.get(status, "unknown")


def print_unhealthy_row(status, row, detail, name_width):
    """One needs-attention entry: status line, detail, what deploy would do, and where adoption lives."""
    print("  " + status_line(status, row["name"], row["dest"], name_width))
    print(paint(f"      {detail}", "dim"))
    action = planned_action(status, row.get("on_drift", "replace"), row["method"]).replace("<name>", row["name"])
    print(paint(f"      -> {action}", "dim"))
    if status == "NOT_A_LINK" and row.get("adopt_elsewhere"):
        print(
            paint(
                f"         (on_drift: adopt entries adopt only on {WORKTREE_HOST}; here the repo copy "
                "wins and the app's rewrite lives on in the backup)",
                "dim",
            )
        )


def run_status(plan, platform_key, prune_candidates=None, problems_only=False):
    """
    Combined health report + dry run, grouped into sections (least interesting
    first, problems last so they stay on screen): not applicable -> healthy ->
    needs attention. Read-only; exits non-zero when anything needs attention
    (cron-able drift check). problems_only skips the not-applicable and
    healthy inventories so TUIs and cron mails carry signal, not a census;
    the summary line still prints either way.
    """
    name_width = max([len(row["name"]) for row in plan] + [4])
    info, healthy, unhealthy = [], [], []
    for row in plan:
        if row["action"] != "apply":
            info.append((row["action"].upper(), row, _info_detail(row, platform_key)))
            continue
        status, detail = classify_row(row)
        (healthy if status in HEALTHY_STATUSES else unhealthy).append((status, row, detail))

    if info and not problems_only:
        detail_width = _term_width() - 18 - name_width
        print_section("Not applicable on this machine", len(info), "dim")
        for status, row, detail in info:
            print("  " + status_line(status, row["name"], fit_text(detail, detail_width), name_width))
        print()
    if healthy and not problems_only:
        print_section("Healthy", len(healthy), "green")
        for status, row, _ in healthy:
            print("  " + status_line(status, row["name"], row["dest"], name_width))
        print()
    if unhealthy:
        print_section("Needs attention", len(unhealthy), "red")
        for status, row, detail in unhealthy:
            print_unhealthy_row(status, row, detail, name_width)
        print()

    orphans = [(dest, reason) for dest, reason, _, _ in (prune_candidates or []) if os.path.lexists(dest)]
    if orphans:
        print_section("Orphaned - no manifest entry wants these", len(orphans), "yellow")
        for dest, reason in orphans:
            print(f"  {dest}")
            print(paint(f"      {reason}", "dim"))
            print(paint("      -> run 'deploy_configs.py prune --apply' to remove", "dim"))
        print()

    status_counts: dict = {}
    for status, _, _ in healthy + unhealthy:
        status_counts[status] = status_counts.get(status, 0) + 1
    summary = ", ".join(f"{count} {status.lower()}" for status, count in sorted(status_counts.items()))
    if not summary:
        print("no applicable entries")
    elif unhealthy:
        print(paint(f"drift detected: {summary} - run deploy to fix", "red"))
    elif orphans:
        print(paint(f"{summary}; {len(orphans)} orphaned - run prune to remove", "yellow"))
    else:
        print(paint(f"all healthy: {summary}", "green"))
    return 1 if (unhealthy or orphans) else 0


def run_deploy(plan, seed=(), record=()):
    """
    Deploy every applicable manifest entry; correct deployments are no-ops.

    Only the entries that need work are printed, each with what deploy_config
    does to it. Already-correct entries (classify_entry "OK" - the same check
    deploy_config no-ops on) and entries not applicable on this machine are only
    counted in the summary line: gitpullall and myupdater run this on every
    pull, and a full census there buries the changes. The status command is
    where every entry is listed.
    """
    info = [row for row in plan if row["action"] != "apply"]
    apply_rows = [row for row in plan if row["action"] == "apply"]
    ingest_names = {row["name"] for row in apply_rows if row["method"] == "ingest"}
    unknown = sorted((set(seed) | set(record)) - ingest_names)
    if unknown:
        print(
            paint(f"--seed and --record take an ingest entry that applies here; not one: {', '.join(unknown)}", "red")
        )
        return 2
    both = sorted(set(seed) & set(record))
    if both:
        print(paint(f"--seed and --record are opposite directions; pick one for: {', '.join(both)}", "red"))
        return 2
    forced = {name: "seed" for name in seed}
    forced.update({name: "record" for name in record})
    # every status is worked out before anything is touched
    decided = {id(row): classify_row(row)[0] for row in apply_rows}
    healthy = [row for row in apply_rows if decided[id(row)] == "OK" and row["name"] not in forced]
    work = [row for row in apply_rows if row not in healthy]
    counts = {"changed": 0, "noop": len(healthy), "skipped": 0}
    for row in healthy:
        if row["method"] == "ingest" and os.path.exists(row["dest"]) and os.path.exists(row["repo"]):
            mark_ingest_matched(row.get("marker"))

    if work:
        print_section("Changes", len(work), "cyan")
        if any(row["method"] == "system" for row in work):
            unlock_sudo_at_terminal()
        for row in work:
            print("  " + paint(row["name"], "bold"))
            if row["method"] == "system":
                result = deploy_system_file(row["repo"], row["dest"], row["owner"], row["mode"], reload=row["reload"])
            elif row["method"] == "copy":
                result = deploy_copy_file(row["repo"], row["dest"])
            elif row["method"] == "ingest":
                result = ingest_machine_file(
                    row["repo"],
                    row["dest"],
                    marker=row.get("marker"),
                    decided=decided[id(row)],
                    force=forced.get(row["name"]),
                    name=row["name"],
                )
            else:
                result = deploy_config(
                    row["repo"],
                    row["dest"],
                    on_drift=row.get("on_drift", "replace"),
                    refresh=row.get("refresh", "none"),
                )
            if result == "noop":
                counts["noop"] += 1
            elif result in ("skipped", "missing", "reload_failed"):
                counts["skipped"] += 1
                refresh_report.record("deploy.skipped", row["name"], f"{result.replace('_', ' ')} {row['dest']}")
            else:
                counts["changed"] += 1
                refresh_report.record("deploy.changed", row["name"], f"{result} {row['dest']}")
        print()

    print(
        paint(
            f"Deploy complete: {counts['changed']} changed, {counts['noop']} already deployed, "
            f"{counts['skipped']} skipped, {len(info)} not applicable here",
            "green" if not counts["skipped"] else "yellow",
        )
    )
    refresh_report.record("deploy.count", "already deployed", counts["noop"])
    refresh_report.record("deploy.count", "not applicable", len(info))
    return 0


# %%
# Prune #


def unloaded_overlay_entries(hostname):
    """
    The entries of every cloned overlay this machine is not a member of
    (member_overlay_dirs), stamped the way load_manifests stamps entries.
    Nothing deploys from them; build_prune_candidates uses them to take back
    the links such an overlay made before the membership gate existed.
    """
    entries = []
    for overlay_dir, _ in member_overlay_dirs(hostname)[1]:
        overlay = os.path.join(overlay_dir, f"{overlay_context(overlay_dir)}_manifest.yaml")
        if not os.path.exists(overlay):
            continue
        for entry in expand_context_repo_entries(_parse_manifest_file(overlay), overlay_dir):
            entry["_base_dir"] = overlay_dir
            entry["_manifest"] = overlay
            entries.append(entry)
    return entries


def link_points_into(path, root):
    """Whether the symlink at path resolves to somewhere under root (dangling links included)."""
    target = os.path.realpath(path)
    return target.startswith(os.path.realpath(root) + os.sep)


def wanted_dests(plan):
    """
    The destinations some entry of this plan links or copies to. An ingest row
    is left out: its machine path is the app's own file, never a link, so it
    never keeps a retired link at that path alive.
    """
    return {row["dest"] for row in plan if row["action"] == "apply" and row["dest"] and row["method"] != "ingest"}


def is_shared_file(path):
    """True for a symlink, or a regular file some other name hard-links: writing it writes somewhere else too."""
    if os.path.islink(path):
        return True
    return os.path.isfile(path) and os.stat(path).st_nlink > 1


def build_prune_candidates(entries, platform_key, hostname, repo_root=None, assume_requires=False):
    """
    Every destination the removals files say must not exist, plus every
    symlink an overlay this machine is not a member of left behind, as sorted
    (dest, reason, allow_directory, keep_copy). allow_directory reflects the
    entry's opt-in ``directory: true`` key - without it a real directory is
    never touched. keep_copy reflects ``keep_copy: true``: the link goes and
    the path stays, as a regular file holding what the link resolved to.

    A destination that some manifest entry still wants is never a candidate, so
    re-adding an entry silently wins over a stale removals line instead of the
    two fighting each other.
    """
    repo_root = repo_root or REPO_ROOT
    wanted = wanted_dests(build_plan(entries, platform_key, hostname, repo_root, assume_requires))
    candidates: dict = {}
    for entry in load_removals():
        if not host_allowed(entry, hostname):
            continue
        dest = resolve_dest(entry, platform_key, hostname, repo_root)
        # requires gates on the checkout existing, same as a manifest entry: a repo
        # this machine never cloned has no link to prune.
        if not dest or dest in wanted or not requires_satisfied(entry, {}, hostname, repo_root, assume_requires):
            continue
        # link_only: the thing retired at this path was a LINK. A real directory
        # or file there now is something else (typically the real directory that
        # replaced the link) and is neither removed nor reported as drift.
        if entry.get("link_only") and os.path.lexists(dest) and not os.path.islink(dest):
            continue
        # keep_copy: the path is meant to stay, as the app's own file. Once it
        # is a regular file nothing else shares, the entry has done its work.
        if entry.get("keep_copy") and os.path.lexists(dest) and not is_shared_file(dest):
            continue
        candidates.setdefault(
            dest, (f"removals:{entry['name']}", bool(entry.get("directory")), bool(entry.get("keep_copy")))
        )
    # An overlay this machine is not in may have linked its entries here before
    # the membership gate existed (a client's shell shard on the box that hosts
    # that credentials repo's git hub). A symlink at one of its destinations that
    # points into a checkout under gitDir is the deploy's own work and is taken
    # back; a real file or directory there is something else and is left alone.
    for row in build_plan(unloaded_overlay_entries(hostname), platform_key, hostname, repo_root, assume_requires):
        dest = row["dest"]
        if row["action"] != "apply" or not dest or dest in wanted or not os.path.islink(dest):
            continue
        if not link_points_into(dest, grandparent_dir):
            continue
        candidates.setdefault(dest, (f"unloaded overlay:{row['name']}", False, False))
    return sorted((dest, *rest) for dest, rest in candidates.items())


def force_rmtree(path):
    """
    shutil.rmtree that survives Windows read-only files. Git marks everything
    under .git/objects read-only, and os.unlink on a read-only file raises
    WinError 5, so a plain rmtree dies partway through a checkout and leaves a
    gutted .git behind. Clear the attribute and retry the failed operation.
    """

    def on_error(func, target, _exc_info):
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            raise
        func(target)

    shutil.rmtree(path, onerror=on_error)


def force_remove_file(path):
    """os.remove that survives a read-only file, same reason as force_rmtree."""
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.remove(path)


def committed_content(file_path):
    """
    What git holds for a file inside a checkout, as (content, retired).
    HEAD's copy with retired False while the path is still tracked; the copy
    from just before the commit that deleted it with retired True once it is
    gone from HEAD; (None, False) when the path is in no checkout or was never
    committed.
    """
    top = os.path.dirname(file_path)
    while not os.path.exists(os.path.join(top, ".git")):
        parent = os.path.dirname(top)
        if parent == top:
            return None, False
        top = parent
    relative = os.path.relpath(file_path, top).replace(os.sep, "/")

    def git(*args):
        try:
            return subprocess.run(["git", "-C", top, *args], capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            return None

    # cat-file blob, not show: a path that was a directory has no content to
    # keep, and show would hand back its listing
    content = git("cat-file", "blob", f"HEAD:{relative}")
    if content is not None:
        return content, False
    deleted_by = (git("rev-list", "-1", "HEAD", "--", relative) or b"").decode().strip()
    if deleted_by:
        content = git("cat-file", "blob", f"{deleted_by}^:{relative}")
    return content, content is not None


def link_content(path):
    """
    What a keep_copy removal leaves at a linked path, as (content, where,
    stray). Normally the bytes the link resolves to. When the link's target
    is a path its checkout has deleted (the pull that brings the removal is
    usually the one that deletes the target), the content is the last one git
    held for it, which is what the link showed before the pull. That holds
    even when a file is there again: a running app that finds its settings
    gone saves a fresh, mostly empty file straight back through the dangling
    link, and that file is neither the app's settings nor the repo's. It is
    returned as stray, to be removed with the link. content is None when
    there is nothing to keep.
    """
    target = os.path.realpath(path)
    committed, retired = committed_content(target)
    if retired:
        stray = target if os.path.isfile(target) else None
        return committed, "the last committed content of its deleted target", stray
    if os.path.isfile(target):
        with open(target, "rb") as file_handle:
            return file_handle.read(), "a copy", None
    return committed, "the committed content of its missing target", None


def replace_link_with_copy(path):
    """
    Turn a symlink (or a hard link) into a regular file of its own, holding
    what link_content finds for it. The file is written beside the path and
    renamed over it, so the path never goes missing under an app that is
    reading it. A live target is not touched; a stray one (see link_content)
    is removed once the path no longer leads to it. A dangling link with
    nothing to recover is removed. Returns link_content's "where", or None
    when the link was removed.
    """
    content, where, stray = link_content(path)
    if content is None:
        os.remove(path)
        return None
    temporary = f"{path}.unlinking"
    try:
        with open(temporary, "wb") as file_handle:
            file_handle.write(content)
        os.replace(temporary, path)
    finally:
        if os.path.lexists(temporary):
            os.remove(temporary)
    if stray:
        os.remove(stray)
    return where


def inside_linked_directory(path):
    """
    Whether any ancestor of path (below the home folder) is a symlink. A
    removals line that names a file under a directory the manifest links whole
    (a commands dir, a memory dir) would resolve through the link and delete
    the REPO file behind it, so prune refuses those rather than trusting the
    list. The walk stops at the home folder: everything deploy manages lives
    below it, and platform-level links above it (macOS /var -> /private/var)
    are not ours to reason about.
    """
    home = os.path.normpath(os.path.expanduser("~"))
    parent = os.path.dirname(os.path.normpath(path))
    while parent.startswith(home + os.sep):
        if os.path.islink(parent):
            return True
        parent = os.path.dirname(parent)
    return False


def remove_empty_parents(dest):
    """
    Remove the directories a pruned path leaves empty behind it, walking up
    until one is not empty. A skill-style dir holds nothing but its removed
    file; a placeholder that an older deploy took literally leaves a whole
    empty chain ({context_repo}/.claude/). Stops at the home folder and at the
    clone root, which are never removed even when empty.
    """
    stop = {os.path.normpath(os.path.expanduser("~")), os.path.normpath(grandparent_dir)}
    parent = os.path.dirname(os.path.normpath(dest))
    while parent and parent not in stop:
        try:
            os.rmdir(parent)
        except OSError:
            return
        parent = os.path.dirname(parent)


def classify_prune_target(dest, allow_directory=False):
    """(removable, description) for a prune candidate that exists on disk."""
    if inside_linked_directory(dest):
        return False, "inside a linked directory - left in place (removing it would delete the link's source)"
    if os.path.islink(dest):
        return True, "symlink"
    if os.path.isdir(dest):
        if allow_directory:
            return classify_repo_directory(dest)
        # never rmtree without the entry's explicit directory: true opt-in - a
        # real directory here usually means something other than a deployed file
        return False, "real directory - left in place"
    if os.path.isfile(dest):
        # A hard link is indistinguishable from a regular file once its source is
        # gone, so the removals list is the authority that it was ours.
        return True, "hard link / regular file"
    return False, "special file - left in place"


def classify_repo_directory(dest):
    """
    Whether a directory named by a ``directory: true`` removal may go. Six
    guards, each protecting a real failure mode: only git checkouts (anything
    else was never a managed clone), only clean trees (uncommitted work), only
    repos WITH a remote - a remoteless repo is a git origin hub and deleting it
    destroys the only copy - only checkouts that are not ahead of their
    remote, because a clean tree can still hold commits that exist nowhere
    else, none with a stash, which sits on no branch at all, and none holding
    gitignored files of its own: a data folder or a token file a clean tree
    hides is the only copy too. Such a checkout is left for a person to empty.
    """
    if not os.path.isdir(os.path.join(dest, ".git")):
        return False, "directory is not a git checkout - left in place"
    try:
        dirty = subprocess.check_output(
            ["git", "-C", dest, "status", "--porcelain"], text=True, stderr=subprocess.DEVNULL
        ).strip()
        remotes = subprocess.check_output(["git", "-C", dest, "remote"], text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        if gutted_git_dir(dest):
            # an earlier prune died partway through this same removal (Windows
            # read-only .git objects), so the checkout is already destroyed:
            # nothing here is recoverable and finishing the job is the only
            # way out of the loop where every later run skips it forever
            return True, "partially removed checkout from an interrupted prune"
        return False, "git state unreadable - left in place"
    if dirty:
        return False, "git checkout has uncommitted changes - left in place"
    if not remotes:
        return False, "git repo has NO remote (origin hub) - left in place"
    ahead = unpushed_commits(dest)
    if ahead:
        return False, f"git checkout has {ahead} commit(s) not on its remote - left in place"
    stashes = stashed_work(dest)
    if stashes:
        return False, f"git checkout has {stashes} stash(es) - left in place"
    local = local_only_paths(dest)
    if local:
        shown = ", ".join(local[:3]) + (f" and {len(local) - 3} more" if len(local) > 3 else "")
        return False, f"git checkout holds gitignored files that exist nowhere else ({shown}) - left in place"
    return True, "clean git checkout with a remote, nothing unpushed"


def stashed_work(dest):
    """
    How many stashes a checkout holds. A stash is on no branch and no remote,
    and a clean tree does not show it. Returns 0 when git cannot answer, like
    unpushed_commits.
    """
    try:
        out = subprocess.check_output(["git", "-C", dest, "stash", "list"], text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return 0
    return len([line for line in out.splitlines() if line.strip()])


# Gitignored names a retired checkout may take with it: the environments and
# caches any clone regenerates, and the icon the deployer copies into a checkout.
REGENERABLE_IGNORED_NAMES = frozenset(
    {
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".DS_Store",
        "Thumbs.db",
        ".t3icon.svg",
    }
)


def _regenerable(path):
    """A link (the deployer's own: .env, .mcp.json, an allow list) or a name any clone regenerates."""
    name = os.path.basename(path)
    return os.path.islink(path) or name in REGENERABLE_IGNORED_NAMES or name.endswith((".pyc", ".egg-info"))


def _holds_local_files(directory):
    """Whether anything under directory is a real file that is not regenerable."""
    for where, names, files in os.walk(directory):
        names[:] = [name for name in names if not _regenerable(os.path.join(where, name))]
        if any(not _regenerable(os.path.join(where, name)) for name in files):
            return True
    return False


def local_only_paths(dest):
    """
    The gitignored paths in a checkout that exist nowhere else: what git
    reports as ignored, minus links, minus regenerable names, minus directories
    holding nothing but those. Gitignored does not mean disposable - a data
    folder, an export or a token file is ignored precisely because it is local.
    Returns [] when git cannot answer, like unpushed_commits.
    """
    try:
        out = subprocess.check_output(
            ["git", "-C", dest, "status", "--porcelain", "--ignored", "-z"], text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.CalledProcessError):
        return []
    kept = []
    for record in out.split("\0"):
        if not record.startswith("!! "):
            continue
        relative = record[3:].rstrip("/")
        path = os.path.join(dest, relative)
        if _regenerable(path) or (os.path.isdir(path) and not _holds_local_files(path)):
            continue
        kept.append(relative)
    return kept


def unpushed_commits(dest):
    """
    How many commits exist locally on any branch but on no remote-tracking ref.
    Counted across all branches, not just the checked-out one: a removal deletes
    the whole tree, so work parked on a side branch is just as lost. Returns 0
    when git cannot answer, leaving the earlier guards to decide.
    """
    try:
        out = subprocess.check_output(
            ["git", "-C", dest, "rev-list", "--count", "--branches", "--not", "--remotes"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return int(out or 0)
    except (OSError, subprocess.CalledProcessError, ValueError):
        return 0


def gutted_git_dir(dest):
    """
    Whether dest/.git is the wreckage of a half-finished deletion rather than a
    real repository. An intact checkout always has both .git/HEAD and
    .git/config; a transient failure (git off PATH, index.lock, a permission
    blip) leaves both in place, so this stays narrow enough not to fire on a
    healthy repo we merely failed to read.
    """
    git_dir = os.path.join(dest, ".git")
    if not os.path.isdir(git_dir):
        return False
    return not (os.path.exists(os.path.join(git_dir, "HEAD")) and os.path.exists(os.path.join(git_dir, "config")))


def run_prune(candidates, apply_changes=False):
    """
    Delete the destinations the removals files list, wherever they still exist.
    The standalone prune command dry-runs unless --apply so the list can be
    previewed; deploy applies it automatically (prune_before_deploy) because the
    removals files are committed, explicit enumerations - never patterns.
    """
    removed = skipped = absent = 0

    print_section(
        "Prune - removing" if apply_changes else "Prune - dry run (pass --apply to remove)",
        len(candidates),
        "cyan" if apply_changes else "yellow",
    )
    for dest, reason, allow_directory, keep_copy in candidates:
        if not os.path.lexists(dest):
            absent += 1
            continue
        removable, description = classify_prune_target(dest, allow_directory=allow_directory)
        if removable and keep_copy and os.path.isdir(dest):
            removable, description = False, "link to a directory - left in place (keep_copy copies one file)"
        if not removable:
            print(f"  {paint('SKIP', 'yellow')}  {dest}  ({description}; {reason})")
            skipped += 1
            if apply_changes:
                refresh_report.record("prune.skipped", dest, description)
            continue
        # keep_copy: only the link goes. The path stays as a regular file with
        # the content the link resolved to, or the content git last held for
        # its target when a pull already deleted that; with neither, the
        # dangling link is removed like any other.
        kept = None
        if keep_copy:
            content, where, stray = link_content(dest)
            if content is not None:
                kept = where + (f", and the file written back through the link is removed ({stray})" if stray else "")
        if apply_changes:
            try:
                if kept:
                    replace_link_with_copy(dest)
                elif os.path.isdir(dest) and not os.path.islink(dest):
                    force_rmtree(dest)
                else:
                    force_remove_file(dest)
            except OSError as exc:
                # one stubborn destination (a file held open, an ACL we cannot
                # clear) must not abort the rest of the prune
                print(f"  {paint('FAILED', 'red')}  {dest}  ({exc}; {reason})")
                skipped += 1
                refresh_report.record("prune.skipped", dest, f"failed: {exc}")
                continue
            if kept:
                print(f"  {paint('UNLINKED', 'green')}  {dest}  ({description} replaced by {kept}; {reason})")
                refresh_report.record("prune.removed", dest, f"{reason} (link replaced by {kept})")
            else:
                remove_empty_parents(dest)
                print(f"  {paint('REMOVED', 'green')}  {dest}  ({description}; {reason})")
                refresh_report.record("prune.removed", dest, reason)
        elif kept:
            print(f"  {paint('WOULD UNLINK', 'yellow')}  {dest}  ({description} would be replaced by {kept}; {reason})")
        else:
            print(f"  {paint('WOULD REMOVE', 'yellow')}  {dest}  ({description}; {reason})")
        removed += 1
    print()

    if not candidates:
        print(paint("nothing to prune", "green"))
        return 0
    verb = "removed" if apply_changes else "would remove"
    print(
        paint(
            f"Prune complete: {verb} {removed}, skipped {skipped}, already absent {absent}",
            "yellow" if skipped else "green",
        )
    )
    return 0


# %%
# Main #


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Deploy the configs in deploy_manifest.yaml for the current machine.")
    parser.add_argument(
        "command",
        nargs="?",
        choices=["deploy", "status", "prune", "map"],
        default="deploy",
        help="deploy (default) creates the links; status is a read-only combined "
        "drift report + dry run (non-zero exit on drift); prune removes managed "
        "links no manifest wants any more (dry run unless --apply; deploy also "
        "applies it automatically); map only "
        "regenerates the deployment map (deploy regenerates it too)",
    )
    parser.add_argument("--status", action="store_true", help="same as the status command")
    parser.add_argument("--dry-run", action="store_true", help="deprecated alias for the status command")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="prune only: actually remove the orphaned links (default is a dry run)",
    )
    parser.add_argument(
        "--problems",
        action="store_true",
        help="status only: print only the sections that need action "
        "(skip the not-applicable and healthy inventories; the summary line "
        "still prints). deploy always prints only its changes plus the counts",
    )
    parser.add_argument(
        "--manifest",
        default=None,
        help="load only this manifest file, repo paths relative to the dotfiles repo root; "
        "skips overlay discovery (for testing)",
    )
    parser.add_argument(
        "--no-map",
        action="store_true",
        help="deploy only: skip regenerating the deployment map",
    )
    parser.add_argument(
        "--no-mcp",
        action="store_true",
        help="deploy only: skip regenerating data/mcp/<context>.mcp.json from the MCP server declarations",
    )
    parser.add_argument(
        "--no-prune",
        action="store_true",
        help="deploy only: skip removing the dead paths the removals files list",
    )
    parser.add_argument(
        "--seed",
        action="append",
        default=[],
        metavar="NAME",
        help="deploy only: put the saved copy of this ingest entry on this machine, backing up the copy "
        "it has (quit the app first). Repeatable",
    )
    parser.add_argument(
        "--record",
        action="append",
        default=[],
        metavar="NAME",
        help="deploy only: save this machine's copy of this ingest entry over the saved one. Repeatable",
    )
    return parser.parse_args(argv)


def regenerate_map(entries, quiet=False):
    """
    Refresh the fleet-wide deployment map in the personal credentials repo.

    Best effort by design: the map is a picture of what just happened, so a
    failure to draw it must never fail (or mask) the deploy that produced it.
    """
    import deploy_map

    try:
        deploy_map.report_map(deploy_map.write_map(entries), quiet=quiet)
    except Exception as error:  # noqa: BLE001 - never let the report break the deploy
        print(paint(f"map: could not regenerate ({type(error).__name__}: {error})", "yellow"))


def consumed_mcp_contexts(entries):
    """
    The contexts whose generated MCP file some loaded manifest entry links:
    every ``generated: true`` entry whose source is ``<context>.mcp.json``.
    Passed to the generator so it writes only those - a machine that clones a
    context's declaring repo but not the overlay that links the file gets no
    file for it (see claude_mcp.write).
    """
    contexts = set()
    for entry in entries:
        if not entry.get("generated"):
            continue
        name = os.path.basename(str(entry.get("repo", "")))
        if name.endswith(".mcp.json"):
            contexts.add(name[: -len(".mcp.json")])
    return contexts


def regenerate_mcp(quiet=False, contexts=None):
    """
    Rewrite the per-context MCP files (data/mcp/<context>.mcp.json) from every
    cloned repo's server declarations, restricted to ``contexts`` when given
    (the set some loaded manifest links). Returns True on success.

    NOT best-effort, unlike the map: these files are what give a Claude session
    its calendar, mail and jira tools, so a silent failure looks exactly like the
    hosted-connector outage they exist to replace. It is reported loudly and sets
    a non-zero exit, but still cannot abort the deploy that follows.
    """
    import claude_mcp

    try:
        claude_mcp.write(quiet=quiet, contexts=contexts)
        return True
    except Exception as error:  # noqa: BLE001 - report, don't mask the deploy
        print(paint(f"mcp: FAILED to regenerate the MCP files ({type(error).__name__}: {error})", "red"))
        return False


def prune_before_deploy(candidates):
    """
    Apply the removals list as part of a normal deploy - the default, so every
    machine converges on the committed removals without anyone remembering a
    separate `prune --apply`. It runs BEFORE the links are made: a retired link
    can sit exactly where a new entry needs a real directory (a directory link
    at ~/.claude/commands giving way to per-context subfolders inside it), and
    linking first would follow the stale link into the repo it points at. Only
    candidates still on disk are reported: a deploy with nothing dead prints
    nothing, and the standalone prune command remains the place to see the full
    list including already-absent paths.
    """
    live = [candidate for candidate in candidates if os.path.lexists(candidate[0])]
    if not live:
        return
    run_prune(live, apply_changes=True)
    print()


def main(argv=None):
    args = parse_args(argv)
    entries, manifest_paths = load_manifests(args.manifest)
    platform_key = get_platform_key()
    hostname = get_uppercase_hostname()
    print(f"platform: {platform_key}, hostname: {hostname}")
    manifests_label = os.path.basename(manifest_paths[0])
    if len(manifest_paths) > 1:
        overlays = ", ".join(os.path.basename(path) for path in manifest_paths[1:])
        manifests_label += f" + {len(manifest_paths) - 1} overlays ({overlays})"
    print(f"manifests: {manifests_label}")
    for overlay_dir, context in [] if args.manifest else member_overlay_dirs()[1]:
        print(
            f"overlay not loaded: {os.path.basename(overlay_dir)} (this machine's inventory record "
            f"is not in context {context})"
        )
    print()
    # The per-context MCP files are generated by the deploy and LINKED by it (the
    # per-repo .mcp.json entries point at data/mcp/), so generation has to run
    # before the plan is built or the first deploy would report their sources
    # missing. Read-only commands leave the files alone.
    mcp_ok = True
    if args.command == "deploy" and not (args.status or args.dry_run or args.manifest or args.no_mcp):
        mcp_ok = regenerate_mcp(contexts=consumed_mcp_contexts(entries))
        print()
    plan = build_plan(entries, platform_key, hostname)
    # --manifest is the single-file test escape hatch: it skips overlay discovery,
    # so it must skip removals discovery too or an isolated run would
    # report the real machine's orphans.
    candidates = [] if args.manifest else build_prune_candidates(entries, platform_key, hostname)
    if args.command == "map":
        regenerate_map(entries)
        return 0
    if args.command == "prune":
        return run_prune(candidates, apply_changes=args.apply)
    if args.status or args.dry_run or args.command == "status":
        return run_status(plan, platform_key, candidates, problems_only=args.problems)
    if not args.manifest and not args.no_prune:
        prune_before_deploy(candidates)
    result = run_deploy(plan, seed=args.seed, record=args.record)
    if not mcp_ok:
        result = result or 1
    # deploy is the default command and every updater alias runs it bare, so the
    # map refreshes itself without anyone remembering to ask
    # (--manifest is the isolated test path; it must not touch the real repos)
    if not args.manifest and not args.no_map:
        print()
        regenerate_map(entries)
    return result


if __name__ == "__main__":
    sys.exit(main())


# %%
