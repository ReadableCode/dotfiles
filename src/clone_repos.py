# %%
# Imports #

import argparse
import os
import subprocess
import sys

import yaml
from readable_utils.host_tools import get_uppercase_hostname

import refresh_report
from config import grandparent_dir
from utils.inventory_tools import (
    CREDENTIALS_SUFFIX,
    find_credentials_dirs,
    find_overlay_dirs,
    host_member_contexts,
    load_union_inventory_hostnames,
    overlay_context,
)

# %%
# Variables #

# Where clones land: the directory holding dotfiles and its siblings (gitDir).
GIT_DIR = grandparent_dir

# provider token in <context>_repos.yaml -> ssh clone-URL host
PROVIDER_HOSTS = {
    "github": "github.com",
    "bitbucket": "ssh.bitbucket.org",
}

# <context>_repos.yaml identity field -> git config key
IDENTITY_FIELDS = {"git_user_name": "user.name", "git_user_email": "user.email"}

# %%
# Output formatting #

_COLOR_CODES = {
    "green": "32",
    "red": "31",
    "yellow": "33",
    "cyan": "36",
    "dim": "2",
}


def use_color():
    """Color when writing to a real terminal and NO_COLOR is not set."""
    return sys.stdout.isatty() and "NO_COLOR" not in os.environ


def paint(text, color):
    if not use_color() or color not in _COLOR_CODES:
        return text
    return f"\033[{_COLOR_CODES[color]}m{text}\033[0m"


# %%
# Config discovery #


def discover_repo_configs():
    """
    Locate every ``<context>_repos.yaml`` at the root of a sibling overlay repo
    (every ``*_credentials`` repo plus opt-in siblings - the same discovery
    deploy_configs uses for manifests). These files are read in place and are
    never themselves deployed anywhere. Returns (config_path, context) pairs,
    sorted for determinism.
    """
    configs = []
    for overlay_dir in find_overlay_dirs(GIT_DIR):
        context = overlay_context(overlay_dir)
        path = os.path.join(overlay_dir, f"{context}_repos.yaml")
        if os.path.exists(path):
            configs.append((path, context))
    return configs


def load_repo_entries():
    """
    Load and validate every discovered repos config. A file's optional
    ``defaults`` mapping is merged under every entry (entry keys win), so
    provider/org/ssh_key need not repeat per repo. Each entry is stamped with
    ``_context`` and ``_config`` (for messages). Entry names must be unique
    across all loaded configs - two contexts claiming the same directory under
    gitDir is a mistake worth failing loudly on.
    """
    entries = []
    seen_names = {}
    for path, context in discover_repo_configs():
        with open(path, "r", encoding="utf-8") as file_handle:
            data = yaml.safe_load(file_handle) or {}
        defaults = data.get("defaults") or {}
        for entry in data.get("repos") or []:
            if isinstance(entry, dict):
                entry = {**defaults, **entry}
            validate_entry(entry, path)
            name = entry["name"]
            if name in seen_names:
                raise ValueError(
                    f"Repo '{name}' is declared by both {seen_names[name]} and {path}; "
                    "each clone directory must belong to exactly one context."
                )
            seen_names[name] = path
            entry["_context"] = context
            entry["_config"] = path
            entries.append(entry)
    validate_entry_hosts(entries)
    return entries


def validate_entry(entry, path):
    if not isinstance(entry, dict) or not entry.get("name"):
        raise ValueError(f"Repos entry without a name in {path}: {entry}")
    name = entry["name"]
    provider = entry.get("provider")
    if provider not in PROVIDER_HOSTS:
        raise ValueError(
            f"Repos entry '{name}' in {path} has provider '{provider}' "
            f"(must be one of: {', '.join(sorted(PROVIDER_HOSTS))})"
        )
    if not entry.get("org"):
        raise ValueError(f"Repos entry '{name}' in {path} is missing 'org' (the {provider} org/user)")
    for field in ("hosts", "exclude_hosts"):
        value = entry.get(field)
        if value is not None and (not isinstance(value, list) or not all(isinstance(h, str) for h in value)):
            raise ValueError(f"Repos entry '{name}' in {path} has an invalid {field} filter (must be a list of names)")
    branches = entry.get("branches")
    if branches is not None and (
        not isinstance(branches, list) or not branches or not all(isinstance(b, str) and b for b in branches)
    ):
        raise ValueError(f"Repos entry '{name}' in {path} has invalid branches (must be a non-empty list of names)")
    validate_identity(entry, f"Repos entry '{name}' in {path}")


def validate_identity(fields, where):
    """A name without an email, or the reverse, would leave git to make up the other half from the machine's name."""
    if len([field for field in IDENTITY_FIELDS if fields.get(field)]) == 1:
        raise ValueError(f"{where} must set both git_user_name and git_user_email, or neither")


def validate_entry_hosts(entries):
    """
    Same contract as deploy_configs.validate_manifest_hosts: any ``hosts``
    filter must name machines that exist in the union of the sibling
    ``*_credentials`` host inventories, so typos fail loudly. Machines with no
    inventories at all skip the check.

    ``exclude_hosts`` is deliberately NOT validated this way. An allow list
    names machines of the context that owns the config, so its own inventory
    knows them; a block list names the machines that must NOT get these repos,
    and those belong to a DIFFERENT context whose inventory that machine never
    clones. Validating one would make a client-only machine (which knows only
    its own inventory) fail to load the config at all - the opposite of the
    "this config is none of that machine's business" the block list expresses.
    """
    known_hosts, inventory_paths = load_union_inventory_hostnames(GIT_DIR)
    if not inventory_paths:
        return
    unknown = [
        f"{entry['name']}: {host}"
        for entry in entries
        for host in entry.get("hosts") or []
        if str(host).split(".")[0].upper() not in known_hosts
    ]
    if unknown:
        raise ValueError(
            f"Repos hosts not found in inventories {', '.join(inventory_paths)} "
            f"(fix the config or add the machine to the inventory): {', '.join(unknown)}"
        )


# %%
# Clone logic #


def entry_matches_host(entry, hostname):
    """
    Whether this repo should be offered on this machine.

    ``hosts`` is an allow list (omit = everywhere this config is cloned) and
    ``exclude_hosts`` a block list, which WINS: use it for a machine that holds
    a context's credentials repo for a reason other than working in it - the
    git origins live under ~/GitHub on elitedesk, and a hub clone looks exactly
    like a working checkout from here. The allow list can only name machines
    the config's own context knows (see validate_entry_hosts), so "everyone but
    that box" is the only way to express it without listing another context's
    machines in a client's config.
    """
    short = hostname.split(".")[0].upper()
    if any(str(host).split(".")[0].upper() == short for host in entry.get("exclude_hosts") or []):
        return False
    hosts = entry.get("hosts")
    if not hosts:
        return True
    return any(str(host).split(".")[0].upper() == short for host in hosts)


def clone_url(entry):
    return f"git@{PROVIDER_HOSTS[entry['provider']]}:{entry['org']}/{entry['name']}.git"


def clone_dest(entry):
    return os.path.join(GIT_DIR, entry.get("dir") or entry["name"])


def ssh_command(entry):
    """The ssh invocation for this repo's key, or None to use the default key/agent."""
    key = entry.get("ssh_key")
    if not key:
        return None
    return f"ssh -i {key} -o IdentitiesOnly=yes"


def clone_repo(entry):
    """Clone one repo, then pin its key and identity in local git config (matching how existing clones are set up)."""
    url = clone_url(entry)
    dest = clone_dest(entry)
    env = dict(os.environ)
    ssh = ssh_command(entry)
    if ssh:
        env["GIT_SSH_COMMAND"] = ssh
    command = ["git", "clone", url, dest]
    if entry.get("branches"):
        command[2:2] = ["--single-branch", "--branch", entry["branches"][0]]
    result = subprocess.run(command, env=env)
    if result.returncode != 0:
        return False
    if ssh:
        subprocess.run(["git", "-C", dest, "config", "core.sshCommand", ssh], check=True)
    pin_identity(dest, entry_identity(entry, load_own_identity()))
    if entry.get("branches"):
        narrow_fetch(entry, dest)
    return True


# %%
# Commit identity #


def load_own_identity():
    """
    Who commits in the repos that are my own: the ``own_identity`` block of the
    repos files, as git config key -> value ({} when none declares it). Every
    file that declares one must say the same, since a machine may have any of
    them cloned without the others.
    """
    own, declared_by = {}, None
    for path, _ in discover_repo_configs():
        with open(path, "r", encoding="utf-8") as file_handle:
            fields = (yaml.safe_load(file_handle) or {}).get("own_identity")
        if not fields:
            continue
        validate_identity(fields, f"own_identity in {path}")
        identity = {key: fields[field] for field, key in IDENTITY_FIELDS.items() if fields.get(field)}
        if own and identity != own:
            raise ValueError(f"own_identity differs between {declared_by} and {path}")
        own, declared_by = identity, path
    return own


def entry_identity(entry, own):
    """Who commits in this repo: the entry's own git_user_name and git_user_email, else ``own``."""
    declared = {key: entry[field] for field, key in IDENTITY_FIELDS.items() if entry.get(field)}
    return declared or own


def identity_drift(dest, identity):
    """The part of ``identity`` this checkout's own git config does not already say."""
    return {
        key: value
        for key, value in identity.items()
        if git_output_lines(dest, "config", "--local", "--get", key) != [value]
    }


def pin_identity(dest, identity):
    """Write whatever of ``identity`` this checkout's own git config is missing or has different."""
    for key, value in identity_drift(dest, identity).items():
        subprocess.run(["git", "-C", dest, "config", "--local", key, value], check=True)


def pin_identities(entries, list_only=False):
    """
    Bring every existing checkout to the identity the repos files declare
    (``--list`` only reports it): each listed repo, and each credentials repo
    itself, which no list names. No prompt, and no host filter: that filter
    says where a repo is offered, not who commits in one that is there.
    Returns how many could not be written.
    """
    own = load_own_identity()
    wanted = {clone_dest(entry): entry_identity(entry, own) for entry in entries}
    wanted.update({path: own for path in find_credentials_dirs(GIT_DIR)})
    failures = 0
    for dest, identity in sorted(wanted.items()):
        if not os.path.exists(os.path.join(dest, ".git")) or not identity_drift(dest, identity):
            continue
        name = os.path.basename(dest)
        commits_as = f"{identity['user.name']} <{identity['user.email']}>"
        if list_only:
            print(paint(f"{name}: would commit as {commits_as}", "yellow"))
            continue
        try:
            pin_identity(dest, identity)
        except subprocess.CalledProcessError as error:
            print(paint(f"  FAILED to set who commits in {name}: {error}", "red"))
            refresh_report.record("clone.failed", name, "could not set who commits")
            failures += 1
            continue
        refresh_report.record("clone.identity", name, commits_as)
        print(paint(f"{name}: now commits as {commits_as}", "green"))
    return failures


# %%
# Fetch scope #


def git_output_lines(dest, *args):
    """Lines a read-only git command prints; empty when it prints nothing (an unset config key exits 1)."""
    result = subprocess.run(["git", "-C", dest, *args], capture_output=True, text=True)
    return [line for line in result.stdout.splitlines() if line]


def fetch_scope_drift(entry, dest):
    """
    What separates this checkout from the fetch scope its ``branches:`` list
    declares (those branches plus every tag), or None when it already matches.
    An entry without ``branches:`` keeps git's default and is never touched.
    """
    branches = entry.get("branches")
    if not branches:
        return None
    wanted = [f"+refs/heads/{branch}:refs/remotes/origin/{branch}" for branch in branches]
    keep = {f"refs/remotes/origin/{branch}" for branch in branches} | {"refs/remotes/origin/HEAD"}
    stale = [
        ref
        for ref in git_output_lines(dest, "for-each-ref", "--format=%(refname)", "refs/remotes/origin/")
        if ref not in keep
    ]
    refspecs_match = git_output_lines(dest, "config", "--get-all", "remote.origin.fetch") == wanted
    tags_match = git_output_lines(dest, "config", "--get", "remote.origin.tagOpt") == ["--tags"]
    if refspecs_match and tags_match and not stale:
        return None
    return {"wanted": wanted, "stale": stale}


def narrow_fetch(entry, dest):
    """
    Point origin at the declared branches plus all tags, drop the
    remote-tracking refs outside them, and gc so the objects only those refs
    held leave the disk. Local branches and their history are untouched.
    Returns the number of remote-tracking refs dropped, or None when the
    checkout already matched.
    """
    drift = fetch_scope_drift(entry, dest)
    if drift is None:
        return None
    subprocess.run(["git", "-C", dest, "config", "--unset-all", "remote.origin.fetch"])
    for refspec in drift["wanted"]:
        subprocess.run(["git", "-C", dest, "config", "--add", "remote.origin.fetch", refspec], check=True)
    subprocess.run(["git", "-C", dest, "config", "remote.origin.tagOpt", "--tags"], check=True)
    if drift["stale"]:
        # Bytes, not text mode: on Windows text mode writes \r\n and git
        # rejects every line ("expected SP but got: ?").
        deletes = "".join(f"delete {ref}\n" for ref in drift["stale"]).encode()
        subprocess.run(["git", "-C", dest, "update-ref", "--stdin"], input=deletes, check=True)
        subprocess.run(["git", "-C", dest, "gc", "--prune=now", "--quiet"], check=True)
    return len(drift["stale"])


def describe(entry):
    key = entry.get("ssh_key") or "default ssh key"
    return f"{entry['provider']}:{entry['org']}/{entry['name']} ({entry['_context']}, {key})"


def prompt_yes_no_quit(question):
    """Return 'y', 'n' or 'q'. EOF or a plain Enter means no."""
    try:
        answer = input(f"{question} [y/N/q] ").strip().lower()
    except EOFError:
        return "q"
    if answer in ("y", "yes"):
        return "y"
    if answer in ("q", "quit"):
        return "q"
    return "n"


def member_entries(entries, hostname):
    """
    Drop the entries of every credentials repo whose context this machine is
    not in (inventory_tools.record_contexts), announcing each dropped context:
    a box that holds a credentials repo only as its git hub is offered
    nothing from it. A machine no inventory lists keeps everything.
    """
    member = host_member_contexts(hostname, GIT_DIR)
    skipped_contexts = sorted(
        {
            entry["_context"]
            for entry in entries
            if member is not None
            and entry["_context"] not in member
            and os.path.basename(os.path.dirname(entry["_config"])).endswith(CREDENTIALS_SUFFIX)
        }
    )
    for context in skipped_contexts:
        print(paint(f"skipping {context} repos: this machine's inventory record is not in that context", "dim"))
    return [entry for entry in entries if entry["_context"] not in skipped_contexts]


def scope_existing_checkout(entry, dest, list_only):
    """
    Bring an existing checkout to its declared fetch scope (``--list`` only
    reports it). No prompt: the repos file is the decision, and nothing
    dropped is work of this machine's own. Returns 1 on a git failure, else 0.
    """
    drift = fetch_scope_drift(entry, dest)
    if drift is None:
        return 0
    scope = ", ".join(entry["branches"])
    if list_only:
        stale = len(drift["stale"])
        print(
            paint(
                f"{entry['name']}: fetch would narrow to {scope} and tags, dropping {stale} remote branches", "yellow"
            )
        )
        return 0
    try:
        dropped = narrow_fetch(entry, dest)
    except subprocess.CalledProcessError as error:
        print(paint(f"  FAILED to narrow {entry['name']}'s fetch: {error}", "red"))
        refresh_report.record("clone.failed", entry["name"])
        return 1
    print(paint(f"{entry['name']}: fetch narrowed to {scope} and tags, dropped {dropped} remote branches", "green"))
    return 0


def narrow():
    """Only the fetch-scope pass over this host's existing checkouts (``--narrow``); prints nothing when all match."""
    hostname = get_uppercase_hostname()
    entries = member_entries(load_repo_entries(), hostname)
    failures = 0
    for entry in entries:
        dest = clone_dest(entry)
        if entry_matches_host(entry, hostname) and os.path.isdir(dest):
            failures += scope_existing_checkout(entry, dest, list_only=False)
    return 1 if failures else 0


def run(list_only=False, assume_yes=False):
    hostname = get_uppercase_hostname()
    declared = load_repo_entries()
    failures = pin_identities(declared, list_only)
    entries = member_entries(declared, hostname)
    if not entries:
        print(paint("No repos declared for this machine's contexts; nothing to clone.", "dim"))
        return 1 if failures else 0
    missing = []
    for entry in entries:
        if not entry_matches_host(entry, hostname):
            continue
        dest = clone_dest(entry)
        if os.path.isdir(dest):
            failures += scope_existing_checkout(entry, dest, list_only)
            continue
        missing.append(entry)

    if not missing:
        print(paint(f"All {len(entries)} configured repos for this host are already cloned.", "green"))
        return 1 if failures else 0

    print(paint(f"Repos configured for this host but not cloned under {GIT_DIR}:", "cyan"))
    for entry in missing:
        print(f"  {describe(entry)}")
    if list_only:
        return 1 if failures else 0
    if not assume_yes and not sys.stdin.isatty():
        print(paint("stdin is not a terminal; skipping clone prompts (run src/clone_repos.py directly).", "yellow"))
        return 1 if failures else 0

    for entry in missing:
        if assume_yes:
            answer = "y"
        else:
            answer = prompt_yes_no_quit(f"Clone {describe(entry)} into {clone_dest(entry)}?")
        if answer == "q":
            print(paint("Stopping; remaining repos left uncloned.", "dim"))
            break
        if answer == "n":
            print(paint(f"  skipped {entry['name']}", "dim"))
            continue
        # Checked again here, not only above: a prompt can wait for minutes, and
        # the host's own crontab (clone_repos.py --yes) may clone it meanwhile.
        if os.path.isdir(clone_dest(entry)):
            print(paint(f"  {entry['name']} was cloned meanwhile (another run got there first)", "green"))
            continue
        if clone_repo(entry):
            print(paint(f"  cloned {entry['name']}", "green"))
            refresh_report.record("clone.cloned", entry["name"])
        else:
            failures += 1
            print(paint(f"  FAILED to clone {entry['name']} (see git output above)", "red"))
            refresh_report.record("clone.failed", entry["name"])
    return 1 if failures else 0


# %%
# Main #


def main():
    parser = argparse.ArgumentParser(
        description="Offer to clone repos declared in sibling <context>_repos.yaml configs into gitDir."
    )
    parser.add_argument("--list", action="store_true", help="only report which configured repos are missing")
    parser.add_argument("--yes", action="store_true", help="clone every missing repo without prompting")
    parser.add_argument(
        "--narrow",
        action="store_true",
        help="only bring existing checkouts to the fetch scope their branches: list declares (run before the pull)",
    )
    args = parser.parse_args()
    if args.narrow:
        return narrow()
    return run(list_only=args.list, assume_yes=args.yes)


if __name__ == "__main__":
    sys.exit(main())

# %%
