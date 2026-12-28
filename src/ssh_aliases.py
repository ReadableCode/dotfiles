#!/usr/bin/env python3
"""Cross-shell ssh/vnc alias generator for the *_credentials host inventories.

One implementation of the alias logic for every shell. It reads each sibling
``*_credentials`` repo's host inventory and prints ready-to-eval alias
definitions in the caller's syntax:

    python3 ~/GitHub/dotfiles/src/ssh_aliases.py --format bash --root ~/GitHub
    python3 ~/GitHub/dotfiles/src/ssh_aliases.py --format powershell --root ~/GitHub

``application_configs/bash/.shared_aliases`` evals the bash output and
``application_configs/powershell/powershell_aliases.ps1`` invokes the
PowerShell output, so jump-host resolution, port handling, user selection and
vnc aliases exist ONCE instead of in two hand-synced twins. ``--format json``
prints the same alias set as data, for debugging and tests.

Stdlib-only on purpose (like ``src/ticket_pr.py``): it runs at shell startup
with a bare ``python3``, before any venv exists.

A host record may carry ``"jump": "<name-or-alias>"`` naming another host in
the SAME inventory that can reach it - the pattern for a machine only routable
from inside a VPN a different box holds. The hop is baked into the alias as
``ssh -J user@jump:port``, so the chain lives in the inventory and NOT in any
machine's ~/.ssh/config: nothing outside this repo constellation needs editing,
and every machine that clones the credentials repo gets it. This mirrors what
``build_ssh_argv`` in the sibling status_board repo does for its ssh_command
panels. Raw-IP tools that never see aliases (rsync shelling out to ssh) get the
same hop from the deployed ~/.ssh/config.d fragments instead - see
docs/repo_context_credentials.md.

The hop is dropped when the alias is built ON the jump machine itself - there
it is already inside the VPN and the target is direct. Needs non-interactive
key auth to both hops and AllowTcpForwarding on the jump's sshd (the default,
and true of Windows OpenSSH Server).

vnc aliases are DERIVED from the ssh ones rather than declared: every
``ssh<stem>`` alias on a host that can run a screen server gets a matching
``vnc<stem>``, so ``sshryzenwhite`` implies ``vncryzenwhite`` and nothing has to
be listed twice. A host may tune the target with ``vnc_hostname`` (when the
screen server answers on a different address from ssh, e.g. a Tailscale name)
and ``vnc_port`` (when it is not on 5900, as with a headless Xtigervnc on :1).
A host whose OS could serve a screen but which runs no server by decision
declares ``"vnc_server": false`` and derives nothing - the portables, since
2026-10-15.

Every platform gets these, and they all launch TigerVNC's ``vncviewer``. They
used to be macOS-only and run ``open vnc://``, which hands the connection to
Screen Sharing - and Screen Sharing cannot talk to the fleet any more. wayvnc,
which every Pi now runs, offers only VeNCrypt, RSA-AES and RA2; Screen Sharing
speaks only VNC Auth and Apple ARD, so it fails at negotiation before it ever
asks for a password (proven against pi4a, 2026-09-20). TigerVNC speaks all of
them, so one viewer covers wayvnc on the Pis, TightVNC on the Windows boxes and
Screen Sharing on the Macs.

A host with an rdp ``remote_desktop`` block keeps its ``vnc<stem>`` alias but
gets FreeRDP through ``vnc_connect.py --rdp <name>``, which reads the address,
user, password and certificate fingerprint from the same record.

Anything wrong with an inventory - a file that will not parse, an alias name
that is not a bare word - raises and exits non-zero, so the shells define
NOTHING and say why. There is no partial-success mode on purpose: these are
tracked files, and a machine quietly missing some of its aliases is how a
broken inventory survives unnoticed for months.
"""

import argparse
import json
import os
import re
import shlex
import socket
import sys

from utils.inventory_tools import find_inventory_paths

# Alias names are eval'd by the calling shell, so only accept ones that are a
# bare word in both bash and PowerShell. Anything else is a HARD failure (see
# the module docstring): the generator raises, exits non-zero, and every shell
# that asked gets no ssh aliases at all until the inventory is fixed. Note the
# blast radius - a bad name in a client's inventory costs that machine its
# personal aliases too, which is what forces the fix.
ALIAS_NAME_PATTERN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")

DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------------- inventory


def host_names(host):
    """Every name a host answers to: its ``name`` plus its ``aliases``."""
    return [name for name in [host.get("name", "")] + list(host.get("aliases") or []) if name]


def short_name(name):
    """Lowercase pre-dot form of a hostname, the form machines are compared by."""
    return str(name).split(".")[0].lower()


# ssh aliases are named ``ssh<stem>``; the vnc alias for the same box is the same
# stem behind ``vnc``. Deriving instead of declaring is why no host carries a
# vnc alias list: the two can no longer disagree, and a new machine gets its vnc
# alias the moment it gets an ssh one.
SSH_ALIAS_PREFIX = "ssh"
VNC_ALIAS_PREFIX = "vnc"

# Only these can run a screen server. Everything else in the inventories - an
# android tablet, a network switch, a games console - would get an alias that
# could never connect.
VNC_CAPABLE_OS = ("macos", "windows", "linux")

# The port a vnc target means when it carries none.
DEFAULT_VNC_PORT = 5900

# The aliases call src/vnc_connect.py rather than the viewer directly, so a
# machine that has never run its app-list installer is told which list names the
# viewer and offered the installer, instead of a bare "command not found" - or,
# on macOS, silence from a path inside an .app that is not there.
VNC_CONNECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vnc_connect.py")


def is_mac(token):
    """Whether a platform token or a host ``os`` value means macOS."""
    text = str(token or "").lower()
    return text.startswith("darwin") or text in ("mac", "macos")


def viewer_for_platform(platform_token):
    """The interpreter+script prefix the vnc aliases run. Kept a function so tests can see it."""
    del platform_token  # vnc_connect.py resolves the viewer itself, per platform
    return "python3 {}".format(VNC_CONNECT)


def host_user(host):
    """The ssh user for a host: ``ssh_user`` wins over the generic ``user``."""
    return host.get("ssh_user") or host.get("user") or ""


def host_target(host):
    """The address to connect to: explicit ``hostname``, else the host's name."""
    return host.get("hostname") or host.get("name", "")


def destination(user, target):
    """``user@target`` for the ssh command line, or the bare target for a domain account.

    OpenSSH 10 refuses a backslash in a user name given on the command line
    ("remote username contains invalid characters") but takes it from a
    ``User`` line in ssh config. So a ``DOMAIN\\user`` host gets only its
    address here, and the owning context's ``~/.ssh/config.d`` fragment
    carries a ``Host <address>`` block with that ``User``.
    """
    if not user or "\\" in user:
        return str(target)
    return "{}@{}".format(user, target)


def find_host(hosts, token):
    """The host in this inventory answering to ``token``, or None."""
    wanted = str(token).strip().lower()
    for host in hosts:
        if any(name.lower() == wanted for name in host_names(host)):
            return host
    return None


def jump_spec(host, hosts, local_short):
    """``-J`` destination for a host's ``jump`` hop, or "" when there is none to make."""
    token = host.get("jump")
    if not token:
        return ""
    # Resolved within THIS inventory only: a context's hosts live together in
    # one file, and each file is read on its own.
    jump = find_host(hosts, token)
    if jump is None:
        return ""
    # Already on the jump machine: it holds the VPN, so the target is direct.
    if local_short and local_short in [short_name(name) for name in host_names(jump)]:
        return ""
    spec = destination(host_user(jump), host_target(jump))
    return shlex.quote("{}:{}".format(spec, jump["port"]) if jump.get("port") else spec)


def ssh_command(host, hosts, local_short):
    """The full ``ssh ...`` command line an alias for this host should run."""
    parts = ["ssh"]
    spec = jump_spec(host, hosts, local_short)
    if spec:
        parts += ["-J", spec]
    if host.get("port"):
        parts += ["-p", str(host["port"])]
    # Quoted, since the shells eval the line.
    parts.append(shlex.quote(destination(host_user(host), host_target(host))))
    return " ".join(parts)


def load_hosts(inventory_path):
    """
    The ``hosts`` list of one hosts.json-style inventory.

    An unreadable or malformed file raises, same as a malformed alias name: a
    tracked inventory that no longer parses is a bug to fix now, not something
    to work around by silently handing the shell a shorter alias list.
    """
    try:
        with open(inventory_path, "r", encoding="utf-8") as file_handle:
            inventory = json.load(file_handle)
    except (OSError, ValueError) as error:
        raise ValueError("{}: unreadable host inventory: {}".format(inventory_path, error)) from error
    if not isinstance(inventory, dict):
        raise ValueError("{}: host inventory must be an object with a 'hosts' list".format(inventory_path))
    return inventory.get("hosts", [])


def checked_alias_name(name, inventory_path):
    """The alias name, or ValueError if the shells could not safely eval it."""
    if not ALIAS_NAME_PATTERN.match(str(name)):
        raise ValueError(
            "{}: alias name {!r} is not a bare word (expected {}). These definitions are eval'd by "
            "the shell, so fix the inventory - until then this machine gets no ssh aliases at "
            "all.".format(inventory_path, name, ALIAS_NAME_PATTERN.pattern)
        )
    return str(name)


def vnc_alias_for(ssh_alias):
    """``sshenvy`` -> ``vncenvy``; None for an alias not named after the ssh convention."""
    name = str(ssh_alias)
    if not name.startswith(SSH_ALIAS_PREFIX) or len(name) == len(SSH_ALIAS_PREFIX):
        return None
    return VNC_ALIAS_PREFIX + name[len(SSH_ALIAS_PREFIX) :]


def serves_screen_sharing(host):
    """
    Whether this host's VNC server speaks a security type macOS Screen Sharing
    can negotiate - VNC Auth (2) or Apple ARD (30).

    macOS targets always do. Everything else has to say so with
    ``vnc_screen_sharing``: it depends on the server the machine runs, and
    guessing it from the OS is what produced a fleet-wide "TigerVNC everywhere"
    rule out of a constraint that only ever applied to wayvnc.

    Read a host's list for yourself without authenticating - the server sends
    it straight after the version handshake:

        python3 - <<'EOF'
        import socket
        s = socket.create_connection(("<host>", 5900), 3)
        s.recv(12); s.sendall(b"RFB 003.008\n")
        print(list(s.recv(s.recv(1)[0])))
        EOF
    """
    if is_mac(host.get("os")):
        return True
    return bool(host.get("vnc_screen_sharing"))


def uses_rdp(host):
    """Whether the host serves its screen over RDP: an inventory ``remote_desktop`` block with protocol rdp."""
    block = host.get("remote_desktop")
    return isinstance(block, dict) and block.get("protocol") == "rdp"


def vnc_command(host, platform_token):
    """
    The vncviewer command line for a host, or None if it cannot serve a screen.

    From a Mac, a target whose server speaks VNC Auth or Apple ARD gets Screen
    Sharing; everything else gets TigerVNC through vnc_connect.py. The viewer
    depends on the TARGET, not just this machine.

    Screen Sharing is the better client wherever it can negotiate at all: it
    scales the remote desktop to fit the window, draws the remote cursor, and
    passes the Command key through as Super. TigerVNC 1.16 does none of those -
    upstream removed local scaling entirely, so against a server that cannot
    resize its own desktop (TightVNC) the window cannot be made to show the
    whole desktop at all.

    Which one a host can take is a property of its SERVER, not its OS, so it is
    declared per host with ``vnc_screen_sharing`` rather than inferred. macOS
    targets are implicitly true. Probed 2026-09-21: TightVNC offers VNC Auth,
    x0vncserver and Xtigervnc offer VeNCrypt + VNC Auth, and wayvnc offers only
    VeNCrypt, RSA-AES and RA2 - which is why the Pis still need TigerVNC and
    why this was never a fleet-wide rule.

    For the TigerVNC path the target and port are passed separately and
    vnc_connect.py joins them as ``host::port``, because TigerVNC reads a single
    colon as a DISPLAY NUMBER. No user is passed there: the viewer prompts, and
    wayvnc's PAM auth wants the box's own login.
    """
    host_os = str(host.get("os", "")).lower()
    if host_os not in VNC_CAPABLE_OS:
        return None
    # A capable OS that runs no screen server by decision (the portables, which
    # leave the LAN and keep 5900 closed) says so and gets no vnc alias.
    if host.get("vnc_server") is False:
        return None
    # A host serving its screen over RDP (GNOME on Wayland, see vnc_connect.py)
    # keeps the vnc<stem> name; vnc_connect.py reads the rest of the record.
    if uses_rdp(host):
        return "{} --rdp {}".format(viewer_for_platform(platform_token), host["name"])
    target = host.get("vnc_hostname") or host_target(host)
    if not target:
        return None
    port = int(host.get("vnc_port") or DEFAULT_VNC_PORT)
    if is_mac(platform_token) and serves_screen_sharing(host):
        # The user is sent only to macOS targets. Those authenticate with Apple
        # ARD, where it is the account name and Screen Sharing needs it. A
        # VNC Auth server has no username at all - the protocol carries only a
        # password - so putting one in the URL just pre-fills a field the
        # server will never be asked about.
        user = host_user(host) if is_mac(host_os) else ""
        suffix = "" if port == DEFAULT_VNC_PORT else ":{}".format(port)
        return "open vnc://{}{}{}".format(user + "@" if user else "", target, suffix)
    return "{} {} {}".format(viewer_for_platform(platform_token), target, port)


def inventory_aliases(inventory_path, local_short, platform_token):
    """
    Alias definitions from one hosts.json-style inventory, as
    ``[(name, command), ...]`` in inventory order.
    """
    hosts = load_hosts(inventory_path)
    definitions = []
    for host in hosts:
        screen = vnc_command(host, platform_token)
        for alias in host.get("aliases") or []:
            name = checked_alias_name(alias, inventory_path)
            # A host with no user cannot make an ssh alias; its vnc alias still can.
            if host_user(host):
                definitions.append((name, ssh_command(host, hosts, local_short)))
            vnc_name = vnc_alias_for(name)
            if screen and vnc_name:
                definitions.append((checked_alias_name(vnc_name, inventory_path), screen))
    return definitions


def collect_aliases(root, local_short, platform_token):
    """
    Every alias definition contributed by every ``*_credentials`` inventory
    under ``root``. Later definitions win on a name collision, matching what a
    shell does when the same alias is defined twice.
    """
    definitions = []
    for inventory_path in find_inventory_paths(root):
        definitions += inventory_aliases(inventory_path, local_short, platform_token)

    deduped = {}
    for name, command in definitions:
        deduped[name] = command
    return sorted(deduped.items())


# ---------------------------------------------------------------- hosts (for checks over ssh)


def collect_hosts(root, local_short):
    """
    One record per ssh-reachable host across every inventory under ``root``:
    ``{"host", "os", "command"}`` with the same ``ssh ...`` line its aliases
    get, for running one check on every host over ssh, so the inventory's ssh
    rules (jumps, ports, users) stay implemented here alone. Later
    inventories win a name collision, like aliases do.
    """
    records = {}
    for inventory_path in find_inventory_paths(root):
        hosts = load_hosts(inventory_path)
        for host in hosts:
            name = host.get("name", "")
            if not name or not host_user(host):
                continue
            records[short_name(name)] = {
                "host": name,
                "os": host.get("os", ""),
                "command": ssh_command(host, hosts, local_short),
            }
    return [records[key] for key in sorted(records)]


# ---------------------------------------------------------------- rendering


def render_bash(definitions):
    lines = []
    for name, command in definitions:
        lines.append("alias {}='{}'".format(name, command.replace("'", "'\\''")))
    return "\n".join(lines)


def render_powershell(definitions):
    lines = []
    for name, command in definitions:
        # Functions, not Set-Alias: a PowerShell alias is a bare command name
        # and cannot carry arguments. Explicitly global so the definitions
        # survive being made inside the profile's own scope.
        body = command.replace("'", "''")
        lines.append(
            "Set-Item -Path 'function:global:{}' -Value ([scriptblock]::Create('{}')) -Force".format(name, body)
        )
    return "\n".join(lines)


def render_json(definitions):
    return json.dumps([{"alias": name, "command": command} for name, command in definitions], indent=2)


RENDERERS = {"bash": render_bash, "powershell": render_powershell, "json": render_json}
HOSTS_FORMAT = "hosts"  # json, one record per host rather than per alias


# ---------------------------------------------------------------- entrypoint


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--format", choices=sorted(RENDERERS) + [HOSTS_FORMAT], required=True, help="output syntax")
    parser.add_argument(
        "--root",
        default=DEFAULT_ROOT,
        help="directory holding the sibling repos (defaults to this checkout's parent)",
    )
    parser.add_argument(
        "--local-hostname",
        default=None,
        help="this machine's name, used to drop a jump hop when run ON the jump host",
    )
    parser.add_argument(
        "--platform",
        default=sys.platform,
        help="platform token picking the vncviewer path for vnc aliases (defaults to sys.platform)",
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    local_short = short_name(args.local_hostname if args.local_hostname is not None else socket.gethostname())
    if args.format == HOSTS_FORMAT:
        print(json.dumps(collect_hosts(args.root, local_short), indent=2))
        return 0
    definitions = collect_aliases(args.root, local_short, args.platform)
    rendered = RENDERERS[args.format](definitions)
    if rendered:
        print(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
