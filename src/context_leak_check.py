#!/usr/bin/env python3
"""
context_leak_check.py - refuse identifiers of one context inside another.

Stdlib-only, so a git hook can run it with bare python3 before any venv
exists. Every context's identifiers are DERIVED from that context's own
sibling ``<context>_credentials`` repo, so this public file names no client:

- the context token and its spelling variants (``acme_co`` -> ``acme-co``,
  ``acme co``, ``acmeco``)
- every ``name``, ``dir`` and non-personal ``org`` in ``<context>_repos.yaml``
- every host ``name``, ``hostname`` and ssh alias in ``<context>_hosts.json``
- every ``Host`` name in the repo's ``ssh/*.conf`` fragments
- ``JIRA_PROJECT=`` values in that repo's ``*.env`` files (ticket prefixes),
  and the hostname of every URL-shaped value in them (never the values
  themselves: an env file is mostly secrets)
- the name of any sibling dev repo whose ``<dirname>_manifest.yaml`` targets
  the context with ``per_context_repo``
- one identifier per line from an optional ``<context>_identifiers.txt``
  (display names, abbreviations, anything not derivable); these skip the
  length minimum, and a short one matches case-sensitively. A ``!name``
  line drops a derived name instead (a context token that is an ordinary
  word), matched case-insensitively
- one word or phrase per line from an optional ``<context>_own_setup.txt``:
  wording about my own setup (how I reach their network, my machines, my
  tooling). It identifies no context, so it is not an identifier; it is what
  must never be added to the client's own repositories

Rules, by the repo being scanned. The line is VISIBILITY, not convenience:

- ``dotfiles`` - **public**, and cloned on work machines: every work
  context's identifiers are forbidden. No context name, repo slug, ticket
  prefix or hostname, in any file, including a scratch note or a backlog
  entry. Use the ``acme`` placeholder. This is the bound that matters and
  nothing below may weaken it.
- a work context's credentials or dev repo - private: every OTHER context's
  identifiers are forbidden.
- the personal context's own repos - ``personal_credentials`` (LAN-hosted)
  and ``personal_dev`` (GitHub-private): anything goes. They are private
  places that have to know every context by name; ``personal_credentials``
  deploys them all and its generated deploy map enumerates every repo
  on purpose. The exemption is safe only because both are private, and it is
  matched on the ``personal_`` name prefix - so a repo that is public must
  never be named ``personal_*``.
- a client's own repository - one a work context's repos file declares under
  an org that is not mine: that context's own-setup words are refused in the
  lines a branch ADDS (its commits past the remote default branch, staged and
  unstaged edits, new files), in its commit messages, and in PR and ticket
  text sent there. A line already on their default branch is theirs and is
  never flagged: rewording it only draws attention to it.

Usage:
  context_leak_check.py                   scan dotfiles + every credentials/dev repo (tracked files)
  context_leak_check.py --repo <path>     scan one repo's tracked files
  context_leak_check.py --repo <path> --staged   scan only what is staged (the pre-commit hook)
  context_leak_check.py --repo <path> --message <file>   scan a commit message (the commit-msg hook)
  context_leak_check.py --all             also scan every other sibling repo (report only)
  context_leak_check.py --list            print the derived identifiers per context

Exit 1 on any hit (except under --all for the extra repos, which only report).
"""

import argparse
import json
import os
import re
import subprocess
import sys

CREDENTIALS_SUFFIX = "_credentials"
PERSONAL_CONTEXT = "personal"
MIN_IDENTIFIER_LEN = 4
MAX_FILE_BYTES = 2_000_000
# The rule name a context's own-setup words are reported under; no context can be called this.
OWN_SETUP = "own setup"
NO_BASE = (
    "no remote default branch here, so what this branch adds cannot be told; run: git remote set-head origin --auto"
)
TEXT_SUFFIXES = None  # every tracked file that decodes as UTF-8


def repo_parent():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# %%
# Identifier derivation #


def _read_yaml_ish_repos(path):
    """
    Minimal reader for <context>_repos.yaml: collects name:, dir: and org:
    values without a yaml dependency (stdlib only, hook-safe).
    """
    names, orgs = [], []
    if not os.path.exists(path):
        return names, orgs
    with open(path, "r", encoding="utf-8") as handle:
        for raw in handle:
            line = raw.split("#", 1)[0].strip()
            match = re.match(r"-?\s*(name|dir|org):\s*(.+)$", line)
            if not match:
                continue
            key, value = match.group(1), match.group(2).strip().strip("'\"")
            if not value:
                continue
            (orgs if key == "org" else names).append(value)
    return names, orgs


def _read_repo_orgs(path):
    """
    {checkout name: org} for <context>_repos.yaml: an entry's own ``org``, else
    the ``defaults`` one above the list, else None. Read as loosely as
    _read_yaml_ish_repos reads it.
    """
    default, entries = None, []
    if not os.path.exists(path):
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        for raw in handle:
            match = re.match(r"\s*(-\s*)?(name|dir|org):\s*(.+)$", raw.split("#", 1)[0].rstrip())
            if not match:
                continue
            key, value = match.group(2), match.group(3).strip().strip("'\"")
            if match.group(1):
                entries.append({"names": [], "org": None})
            if key == "org" and not entries:
                default = value
            elif key == "org":
                entries[-1]["org"] = value
            elif entries:
                entries[-1]["names"].append(value)
    return {name: entry["org"] or default for entry in entries for name in entry["names"] if name}


def _read_hosts(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    hosts = data.get("hosts", data) if isinstance(data, dict) else data
    out = []
    for host in hosts if isinstance(hosts, list) else []:
        if not isinstance(host, dict):
            continue
        for key in ("name", "hostname"):
            value = host.get(key)
            if isinstance(value, str) and value.strip():
                out.append(value.strip())
        for alias in host.get("aliases") or []:
            if isinstance(alias, str) and alias.strip():
                out.append(alias.strip())
    return out


def _read_ssh_hosts(credentials_dir):
    """Every ``Host`` name in the repo's ssh fragments (addresses are already in the inventory)."""
    names = []
    ssh_dir = os.path.join(credentials_dir, "ssh")
    if not os.path.isdir(ssh_dir):
        return names
    for entry in sorted(os.listdir(ssh_dir)):
        try:
            with open(os.path.join(ssh_dir, entry), "r", encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    match = re.match(r"\s*Host\s+(.+)$", line)
                    if match:
                        names.extend(token for token in match.group(1).split() if not re.fullmatch(r"[\d.]+", token))
        except OSError:
            continue
    return names


# Hostnames under these domains are third-party services every context uses
# (Google APIs, GitHub, AWS, ...); a URL to one identifies nobody.
GENERIC_URL_DOMAINS = (
    "google.com",
    "googleapis.com",
    "googleusercontent.com",
    "github.com",
    "githubusercontent.com",
    "amazonaws.com",
    "microsoft.com",
    "microsoftonline.com",
    "office.com",
    "graph.microsoft.com",
    "slack.com",
    "ntfy.sh",
    "openai.com",
    "anthropic.com",
    "cloudflare.com",
    "bitbucket.org",
)


def _generic_host(host):
    return any(host == domain or host.endswith("." + domain) for domain in GENERIC_URL_DOMAINS)


def _read_env_url_hosts(credentials_dir):
    """Hostnames of URL-shaped env values (a Jira site, a vault, a hub); nothing else from an env file."""
    hosts = []
    for entry in sorted(os.listdir(credentials_dir)):
        if not entry.endswith(".env"):
            continue
        try:
            with open(os.path.join(credentials_dir, entry), "r", encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    for match in re.finditer(r"https?://([A-Za-z0-9.-]+)", line):
                        host = match.group(1).lower()
                        if (
                            "." in host
                            and not re.fullmatch(r"[\d.]+", host)
                            and host != "localhost"
                            and not _generic_host(host)
                        ):
                            hosts.append(host)
        except OSError:
            continue
    return hosts


def _read_ticket_prefixes(credentials_dir):
    prefixes = []
    for entry in sorted(os.listdir(credentials_dir)):
        if not entry.endswith(".env"):
            continue
        try:
            with open(os.path.join(credentials_dir, entry), "r", encoding="utf-8", errors="ignore") as handle:
                for line in handle:
                    match = re.match(r"\s*(?:export\s+)?JIRA_PROJECT\s*=\s*['\"]?([A-Za-z][A-Za-z0-9_]+)", line)
                    if match:
                        prefixes.append(match.group(1).upper() + "-")
        except OSError:
            continue
    return prefixes


def _read_identifier_file(path):
    """(added, dropped): plain lines add an identifier, ``!name`` lines drop a derived one."""
    if not os.path.exists(path):
        return [], []
    with open(path, "r", encoding="utf-8") as handle:
        lines = [line.strip() for line in handle if line.strip() and not line.startswith("#")]
    added = [line for line in lines if not line.startswith("!")]
    dropped = [line[1:].strip() for line in lines if line.startswith("!") and line[1:].strip()]
    return added, dropped


def _dev_repos_for(context, parent):
    """Sibling dirs whose <dirname>_manifest.yaml targets this context via per_context_repo."""
    found = []
    for entry in sorted(os.listdir(parent)):
        if entry.endswith(CREDENTIALS_SUFFIX) or entry == "dotfiles":
            continue
        manifest = os.path.join(parent, entry, f"{entry}_manifest.yaml")
        if not os.path.isfile(manifest):
            continue
        with open(manifest, "r", encoding="utf-8", errors="ignore") as handle:
            text = handle.read()
        targets = re.findall(r"per_context_repo:\s*(.+)", text)
        for target in targets:
            values = re.findall(r"[A-Za-z0-9_]+", target)
            if context in values:
                found.append(entry)
                break
    return found


def token_variants(token):
    variants = {token, token.replace("_", "-"), token.replace("_", " "), token.replace("_", "")}
    return {v for v in variants if v}


def derive_contexts(parent=None):
    """
    {context: {"identifiers": set, "repos": [dirs belonging to the context]}}
    for every sibling credentials repo except the personal one.
    """
    parent = parent or repo_parent()
    personal_orgs = set()
    personal_dir = os.path.join(parent, PERSONAL_CONTEXT + CREDENTIALS_SUFFIX)
    if os.path.isdir(personal_dir):
        _, personal_orgs_list = _read_yaml_ish_repos(os.path.join(personal_dir, f"{PERSONAL_CONTEXT}_repos.yaml"))
        personal_orgs = {o.lower() for o in personal_orgs_list}
    contexts = {}
    for entry in sorted(os.listdir(parent)):
        if not entry.endswith(CREDENTIALS_SUFFIX) or not os.path.isdir(os.path.join(parent, entry)):
            continue
        context = entry[: -len(CREDENTIALS_SUFFIX)]
        if context == PERSONAL_CONTEXT:
            continue
        cdir = os.path.join(parent, entry)
        identifiers = set(token_variants(context)) | {entry}
        repos_file = os.path.join(cdir, f"{context}_repos.yaml")
        names, orgs = _read_yaml_ish_repos(repos_file)
        identifiers |= set(names)
        identifiers |= {o for o in orgs if o.lower() not in personal_orgs}
        identifiers |= set(_read_hosts(os.path.join(cdir, f"{context}_hosts.json")))
        identifiers |= set(_read_ticket_prefixes(cdir))
        identifiers |= set(_read_ssh_hosts(cdir))
        identifiers |= set(_read_env_url_hosts(cdir))
        dev_repos = _dev_repos_for(context, parent)
        for dev in dev_repos:
            identifiers |= token_variants(dev)
        identifiers = {i for i in identifiers if len(i) >= MIN_IDENTIFIER_LEN}
        added, dropped = _read_identifier_file(os.path.join(cdir, f"{context}_identifiers.txt"))
        # Listed by hand, so short ones (a two-letter abbreviation) are meant: no minimum.
        identifiers |= set(added)
        # A derived name that is an ordinary word would flag unrelated text everywhere.
        dropped_lower = {name.lower() for name in dropped}
        identifiers = {i for i in identifiers if i.lower() not in dropped_lower}
        # "repos": the context's own two-or-more repos, scanned by default.
        # "owned": every checkout the context's repos file declares as well -
        # the client's own repositories, which naturally carry their own
        # identifiers and are never scanned by default (they are the client's).
        owned = set(names)
        own_setup, _ = _read_identifier_file(os.path.join(cdir, f"{context}_own_setup.txt"))
        mine = {entry} | set(dev_repos)
        contexts[context] = {
            "identifiers": identifiers,
            "repos": [entry] + dev_repos,
            "owned": owned | mine,
            # The client's own repositories: declared here under an org that is not mine.
            "client_repos": {
                name
                for name, org in _read_repo_orgs(repos_file).items()
                if name not in mine and (not org or org.lower() not in personal_orgs)
            },
            # Wording about my own setup, refused in what is added to those repositories.
            "own_setup": set(own_setup),
            # The context's own provider orgs: a repo under one belongs to it even when no checkout declares it.
            "orgs": {o.lower() for o in orgs if o.lower() not in personal_orgs},
        }
    return contexts


# %%
# Scanning #


def _pattern(identifier):
    escaped = re.escape(identifier)
    # A short hand-listed name is an abbreviation; matching it in any case would hit ordinary code like ab_points.
    flags = re.IGNORECASE if len(identifier) >= MIN_IDENTIFIER_LEN else 0
    if identifier.endswith("-"):
        return re.compile(r"(?<![A-Za-z0-9])" + escaped + r"(?=[0-9])", flags)
    return re.compile(r"(?<![A-Za-z0-9])" + escaped + r"(?![A-Za-z0-9])", flags)


def _git(repo_dir, *args):
    return subprocess.run(["git", "-C", repo_dir] + list(args), capture_output=True, text=True, errors="replace")


def checkout_name(repo_dir):
    """The directory name the context rules know this checkout by.

    A git worktree lives under any path (T3 Code cuts them into ``~/.t3/worktrees/<repo>/<id>``),
    so its own folder name identifies nothing; the checkout it belongs to is the parent of the
    common git dir. A plain checkout is its own name.
    """
    result = _git(repo_dir, "rev-parse", "--git-common-dir")
    common = result.stdout.strip()
    if result.returncode == 0 and common:
        if not os.path.isabs(common):
            common = os.path.join(repo_dir, common)
        return os.path.basename(os.path.dirname(os.path.normpath(common)))
    return os.path.basename(os.path.normpath(repo_dir))


def _with_own_setup(rules, owner_info):
    """The rules for a place that is the client's: the owner's own-setup words join them, when it lists any."""
    if owner_info.get("own_setup"):
        rules[OWN_SETUP] = {"identifiers": owner_info["own_setup"]}
    return rules


def forbidden_for_name(name, contexts, org=None):
    """
    Which contexts' identifiers may not appear in the repo checked out (or
    hosted) as ``name``. For a client's own repository the owner's own-setup
    words come too, under the OWN_SETUP key.
    """
    if name == PERSONAL_CONTEXT or name.startswith(PERSONAL_CONTEXT + "_"):
        return {}
    owner = next((c for c, info in contexts.items() if name in info["owned"]), None)
    theirs = owner is not None and name in contexts[owner].get("client_repos", ())
    if owner is None and org:
        owner = next((c for c, info in contexts.items() if org.lower() in info.get("orgs", ())), None)
        theirs = owner is not None  # under the context's own org, though no checkout declares it
    rules = {c: info for c, info in contexts.items() if c != owner}
    return _with_own_setup(rules, contexts[owner]) if theirs else rules


def forbidden_for(repo_dir, contexts):
    """Which contexts' identifiers may not appear in this repo (None = no rule)."""
    return forbidden_for_name(checkout_name(repo_dir), contexts)


def forbidden_for_ticket(key, contexts):
    """
    Which contexts may not be named on a Jira ticket or project: every context
    but the one whose ticket prefix it carries (``ACM-12`` or project ``ACM``).
    A key no context claims forbids them all, so an unknown site fails closed.
    The owner's own-setup words come too: its tracker is the client's place.
    """
    prefix = key.upper().split("-", 1)[0] + "-"
    owner = next((c for c, info in contexts.items() if prefix in info["identifiers"]), None)
    rules = {c: info for c, info in contexts.items() if c != owner}
    return _with_own_setup(rules, contexts[owner]) if owner else rules


def text_hits(text, rules, label):
    """[(label, line_no, context, identifier, line_text)] for every forbidden identifier in text."""
    patterns = [
        (context, ident, _pattern(ident)) for context, info in rules.items() for ident in sorted(info["identifiers"])
    ]
    hits = []
    for line_no, line in enumerate((text or "").split("\n"), 1):
        for context, ident, pattern in patterns:
            if pattern.search(line):
                hits.append((label, line_no, context, ident, line.strip()[:120]))
    return hits


def outgoing_hits(fields, repo=None, ticket=None, parent=None):
    """
    Hits in text about to leave this machine through an API (a PR title, a
    review, a ticket comment) - text no git hook ever sees. ``fields`` maps a
    label to its text; ``repo`` is the target ``owner/name``, ``ticket`` a Jira
    key or project. Same rules as a commit in that repo.
    """
    contexts = derive_contexts(parent)
    if not contexts:
        return []
    if repo:
        org, _, name = repo.rpartition("/")
        rules = forbidden_for_name(name, contexts, org=org)
    else:
        rules = forbidden_for_ticket(ticket or "", contexts)
    hits = []
    for label, text in fields.items():
        hits.extend(text_hits(text, rules, label))
    return hits


def worktree_files(repo_dir):
    """Tracked files plus new ones not yet added (gitignored excluded), so a file is checked before its commit."""
    result = _git(repo_dir, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return [p for p in result.stdout.split("\0") if p] if result.returncode == 0 else []


def staged_files(repo_dir):
    result = _git(repo_dir, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z")
    return [p for p in result.stdout.split("\0") if p] if result.returncode == 0 else []


def _text_or_empty(raw):
    """Decoded text, or "" for a binary blob (a NUL in its first 4 KiB) or one past the size cap."""
    if len(raw) > MAX_FILE_BYTES or b"\0" in raw[:4096]:
        return ""
    return raw.decode("utf-8", errors="replace")


def read_content(repo_dir, path, staged):
    """A file's text, from the index when staged; binary files and symlinks read as empty, so they are skipped."""
    if staged:
        # Raw bytes, not _git's text mode: decoding first would hide the NUL that marks a binary blob.
        result = subprocess.run(["git", "-C", repo_dir, "show", f":{path}"], capture_output=True)
        return _text_or_empty(result.stdout) if result.returncode == 0 else ""
    full = os.path.join(repo_dir, path)
    try:
        if os.path.getsize(full) > MAX_FILE_BYTES or os.path.islink(full):
            return ""
        with open(full, "rb") as handle:
            raw = handle.read()
    except OSError:
        return ""
    return _text_or_empty(raw)


def _added_from_diff(diff_text):
    """[(path, line_no, text)] for every added line of a zero-context unified diff."""
    added, path, line_no, in_hunk = [], None, 0, False
    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            path, in_hunk = None, False
        elif line.startswith("@@"):
            match = re.match(r"@@ -\S+ \+(\d+)", line)
            line_no, in_hunk = (int(match.group(1)) if match else 0), True
        elif not in_hunk:
            if line.startswith("+++ "):
                target = line[4:].split("\t", 1)[0]
                path = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
        elif line.startswith("+") and path:
            added.append((path, line_no, line[1:]))
            line_no += 1
    return added


def added_lines(repo_dir, staged=False):
    """
    [(path, line_no, text)] for every line this checkout adds, or None when
    that cannot be told. Staged: what the index adds to HEAD (the pre-commit
    hook). Otherwise what the working tree adds to the remote default branch:
    the branch's own commits, staged and unstaged edits, and new files not yet
    added.
    """
    diff = ["-c", "core.quotepath=off", "diff", "--no-color", "--no-ext-diff", "--unified=0"]
    if staged:
        result = _git(repo_dir, *diff, "--cached")
        return _added_from_diff(result.stdout) if result.returncode == 0 else None
    base = _git(repo_dir, "merge-base", "HEAD", "refs/remotes/origin/HEAD")
    if base.returncode != 0 or not base.stdout.strip():
        return None
    result = _git(repo_dir, *diff, base.stdout.strip())
    if result.returncode != 0:
        return None
    added = _added_from_diff(result.stdout)
    untracked = _git(repo_dir, "ls-files", "-z", "--others", "--exclude-standard")
    for path in (p for p in untracked.stdout.split("\0") if p):
        for line_no, text in enumerate(read_content(repo_dir, path, False).split("\n"), 1):
            added.append((path, line_no, text))
    return added


def own_setup_hits(repo_dir, words, staged=False):
    """Own-setup words in the lines this checkout adds; one refusal when those lines cannot be told."""
    added = added_lines(repo_dir, staged)
    if added is None:
        return [("(repo)", 0, OWN_SETUP, "origin/HEAD", NO_BASE)]
    patterns = [(word, _pattern(word)) for word in sorted(words)]
    return [
        (path, line_no, OWN_SETUP, word, text.strip()[:120])
        for path, line_no, text in added
        for word, pattern in patterns
        if pattern.search(text)
    ]


def scan_repo(repo_dir, contexts, staged=False):
    """
    [(path, line_no, context, identifier, line_text)] for every forbidden hit:
    another context's identifier anywhere in the files, and in a client's own
    repository an own-setup word in the lines this checkout adds.
    """
    rules = forbidden_for(repo_dir, contexts)
    if not rules:
        return []
    own_setup = rules.pop(OWN_SETUP, None)
    patterns = [
        (context, ident, _pattern(ident)) for context, info in rules.items() for ident in sorted(info["identifiers"])
    ]
    hits = []
    for path in staged_files(repo_dir) if staged else worktree_files(repo_dir):
        content = read_content(repo_dir, path, staged)
        if not content:
            continue
        for line_no, line in enumerate(content.split("\n"), 1):
            for context, ident, pattern in patterns:
                if pattern.search(line):
                    hits.append((path, line_no, context, ident, line.strip()[:120]))
    if own_setup:
        hits += own_setup_hits(repo_dir, own_setup["identifiers"], staged)
    return hits


def reason(hits):
    """Why these hits are refused, in the words the fix needs."""
    kinds = {hit[2] == OWN_SETUP for hit in hits}
    parts = []
    if False in kinds:
        parts.append("another context's identifier must not appear there; describe the pattern generically instead")
    if True in kinds:
        parts.append(
            "nothing about my own setup is added to a client's repo, commit message, PR or ticket; "
            "leave it out there and keep it in the context's dev repo"
        )
    return ". ".join(parts)


def commit_message_text(path):
    """The message git will record: comment lines and everything below the scissors line dropped."""
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        lines = handle.read().split("\n")
    kept = []
    for line in lines:
        if line.startswith("# ------------------------ >8 ------------------------"):
            break
        if not line.startswith("#"):
            kept.append(line)
    return "\n".join(kept)


def scan_message(repo_dir, contexts, message_path):
    """[(label, line_no, context, identifier, line_text)] for every forbidden hit in a commit message."""
    return text_hits(commit_message_text(message_path), forbidden_for(repo_dir, contexts), "commit message")


def default_scan_set(parent, contexts):
    repos = [os.path.join(parent, "dotfiles")]
    for info in contexts.values():
        repos += [os.path.join(parent, r) for r in info["repos"]]
    return [r for r in repos if os.path.isdir(os.path.join(r, ".git")) or os.path.isfile(os.path.join(r, ".git"))]


def all_sibling_repos(parent):
    out = []
    for entry in sorted(os.listdir(parent)):
        path = os.path.join(parent, entry)
        if os.path.isdir(os.path.join(path, ".git")):
            out.append(path)
    return out


def report(hits, repo_dir):
    for path, line_no, context, ident, text in hits:
        print(f"{os.path.basename(repo_dir)}/{path}:{line_no}: [{context}] {ident!r}: {text}")


def print_identifiers(contexts):
    """What --list shows: every context's derived identifiers, then its own-setup words."""
    for context, info in contexts.items():
        print(f"{context} ({', '.join(info['repos'])}):")
        for ident in sorted(info["identifiers"], key=str.lower):
            print(f"  {ident}")
        if info["own_setup"]:
            print(f"  own setup, refused in what is added to {context}'s own repositories:")
            for word in sorted(info["own_setup"], key=str.lower):
                print(f"    {word}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", help="scan this repo only (default: dotfiles + every credentials/dev repo)")
    parser.add_argument("--staged", action="store_true", help="scan the staged content of --repo (pre-commit)")
    parser.add_argument("--message", help="scan this commit message file for --repo (commit-msg)")
    parser.add_argument("--all", action="store_true", help="also report on every other sibling repo")
    parser.add_argument("--list", action="store_true", help="print the derived identifiers per context and exit")
    parser.add_argument("--parent", help="the directory holding the sibling repos (default: dotfiles' parent)")
    args = parser.parse_args(argv)
    if args.message and not args.repo:
        parser.error("--message needs --repo: the rules depend on which repo the commit is in")
    parent = os.path.abspath(args.parent) if args.parent else repo_parent()
    contexts = derive_contexts(parent)
    if args.list:
        print_identifiers(contexts)
        return 0
    if not contexts:
        print("context-leak: no work context credentials repos cloned here; nothing to check")
        return 0
    failed = False
    if args.repo:
        repo = os.path.abspath(args.repo)
        if args.message:
            hits = scan_message(repo, contexts, args.message)
        else:
            hits = scan_repo(repo, contexts, staged=args.staged)
        report(hits, repo)
        if hits:
            print(f"context-leak: {len(hits)} hit(s) in {os.path.basename(repo)} - {reason(hits)}")
            return 1
        return 0
    for repo in default_scan_set(parent, contexts):
        hits = scan_repo(repo, contexts)
        report(hits, repo)
        failed = failed or bool(hits)
    if args.all:
        checked = {os.path.normpath(r) for r in default_scan_set(parent, contexts)}
        for repo in all_sibling_repos(parent):
            if os.path.normpath(repo) in checked or os.path.basename(repo).startswith(PERSONAL_CONTEXT + "_"):
                continue
            hits = scan_repo(repo, contexts)
            if hits:
                print(f"-- {os.path.basename(repo)} (report only):")
                report(hits, repo)
    outcome = "FAILED" if failed else "clean"
    repo_count = len(default_scan_set(parent, contexts))
    ident_count = sum(len(i["identifiers"]) for i in contexts.values())
    print(f"context-leak: {outcome} across {repo_count} repos, {ident_count} identifiers from {len(contexts)} contexts")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
