# Desk and Dev Topology

The desk, the machines around it and what each one is for, as it stands. Open
items are at the end.

## Goals

- Walk up to the desk any time and work immediately. Nothing depends on
  undocking a laptop.
- Drive a personal machine and each work-context machine all day without
  remote desktop for real work. Screen streaming is too laggy.
- Pick up the same terminal and agent sessions later from the MacBook, from
  anywhere.
- The desk machine carries the console load without swapping.

## Machines and roles

| Machine | Role |
|---|---|
| Fuji (Mac Studio, M5 Max, 36 GB, 512 GB) | The desk workstation. Holds every VS Code workspace, builds for iOS with the full Xcode install, and has the Stream Deck. |
| Envy (Mac mini, M4, 16 GB) | Stays on, mostly as the machine agents run on. |
| MacBook | The portable. Attaches to the same remote sessions over Tailscale when away. |
| JasonZephyrus (ROG Zephyrus G14, Fedora) | Remote personal dev target and always-on agent server. |
| RyzenWhite (Windows desktop, 64 GB) | The Windows machine at the desk. |

Fuji is set up as a new Mac from these repos, with no migration and no restore
(`docs/setup_mac_workstation.md`). Its internal disk is big enough that
nothing is redirected to an external SSD (`docs/setup_xcode_beta.md` has the
internal-only layout).

Fuji is also the one machine a deploy may leave with a dirty checkout
(`WORKTREE_HOST` in `src/deploy_configs.py`): it draws the deployment map and
keeps the T3 settings and Stream Deck records.

Remote access to the two desk Macs:

| | Fuji | Envy |
|---|---|---|
| Stay unlocked after a Screen Sharing disconnect | yes | yes |
| RustDesk direct access | yes | yes |
| Sunshine (Moonlight host) | no | yes |
| Tailscale subnet route for the LAN | no | yes |

## Desk layout

- The monitors do the video switching: one input each for Fuji and the Windows
  desktop, and a spare input for the MacBook's Thunderbolt dock on a direct
  cable.
- The KVM/USB switch carries keyboard and mouse only. Video never goes through
  it: macOS rejects MST fan-out and KVM EDID re-training, which is what breaks
  a MacBook's second monitor behind a dock on a KVM.
- Window layouts are saved per set of displays, so Fuji uses the layouts saved
  for these monitors (`docs/setup_mac_workstation.md`, "Window layouts").

## What sets the load

- The console load stays on the desk machine and cannot move: two browser
  profiles with standing tabs (PR watching, calendars), a second browser one
  work context requires, chat and meeting apps, screen sharing, VNC and KVM
  viewers, and media to the paired headphones.
- Local dev is the largest load and the only movable one. Resident totals for
  VS Code, Claude Code and interpreters (1.5 to 2 GB) hide it: VS Code's Python
  tool extensions start one runner per workspace folder, and idle runners sit
  compressed or swapped. A 54-folder workspace runs 162 runner processes
  holding about 7.1 GB compressed (`top -stats pid,command,mem,cmprs`). It is
  also the bursty allocator (builds, tests, agent subprocesses) that spikes
  during meetings, and container work multiplies it.
- Work-context dev runs on each context's own hardware over VS Code Remote.
  Sessions that live on the target machine are what make the handoff from desk
  to laptop seamless, and personal remote dev follows the same pattern.

## Remote personal dev and the agent server: JasonZephyrus

A full personal rig: keys into all repos, cloned through the credentials-repo
manifests and provisioned by `deploy_configs.py`.

- Ryzen 9 5900HS (8c/16t, Zen 3), 16 GB, RTX 3060 Laptop 6 GB, about 936 GB
  free. Reachable over ssh as `sshzephyrus`. Docker and the NVIDIA container
  toolkit work there, and T3 Code runs as a systemd service
  (`docs/setup_t3_code.md`).
- Linux, so tmux keeps long-running processes alive across disconnects and
  Docker runs natively. Claude Code over ssh does the heavy lifting.
- It is the always-on agent server: the jobs that drive a browser and sign in
  to sites run there, so they never take over the desk's screen. Local AI is
  not a standing load, so dev and browser jobs share its 16 GB.
- T3 threads have no computer use (`docs/setup_t3_code.md`, "What T3
  replaces"), so it drives the browser through a browser-automation MCP server
  with a persistent profile, in the laptop's own GNOME session. There is one
  desktop only: `vnczephyrus` mirrors that session over RDP through
  gnome-remote-desktop (`docs/setup_vnc_server.md`, "GNOME session sharing"),
  so nothing runs remotely that the laptop screen does not show. Logins and
  2FA are typed by hand into that browser over that connection, and a password
  manager extension unlocked there fills the rest. Passwords never go through
  chat.
- Limits: 16 GB; as a laptop it has to stay on power and awake; it has no cron
  (`homelab_deployments.md` in the private `personal_dev` repo's `docs/`); and
  it does not serve projects that must share storage with Windows-side tools.

Two fallbacks exist as designs, built only when needed:

- **An Ubuntu Server VM on behemoth (Unraid)**, for jobs that need persistent
  processes and anything that outgrows 16 GB. The host is a 5700G (8c/16t)
  with 64 GB, about 48 GB of it free, and a 2 TB NVMe cache pool with about
  1.5 TB free. The VM gets about 6 vCPU pinned to cores 2 to 7 (0 and 1 stay
  with the host), 16 GB hard-allocated, its vdisk on the NVMe cache so the
  array is never touched, and br0 networking with its own address on the
  tailnet. Docker runs inside the VM on its own kernel and daemon, so it
  shares no ports, names or storage with the host's containers.
- **A spare Dell Latitude 7420** (i7-1185G7, 16 GB, not in the inventory), if
  dev and browser jobs need to be kept apart.

Machines that are not candidates, and why:

- EliteDesk: the production server, with a weak CPU and a nearly full disk.
- Yoga7i: has to stay on Windows for a scanner.
- nukbuntu: too slow for heavy sites and too old to be the primary target.
- macmini14: 4 GB and an old macOS.
- RyzenWhite: Windows Update reboots and shutdowns take it down, which an
  always-on target cannot absorb.
- Anything driven over remote desktop: rejected on latency.

## T3 Connect slots

The three slots go to Envy, the work laptop and JasonZephyrus. RyzenWhite and
the MacBook are clients only. Reasoning in `docs/setup_t3_code.md`, "Slot
policy".

## Provisioning a new dev target

1. Stand up the OS.
2. Join the tailnet.
3. Clone dotfiles and the credentials repos; run `deploy_configs.py`.
4. Generate a keypair, register it across the accounts, clone the repos.
5. Add the host to the inventory (`personal_hosts.json`) with its ssh alias,
   so it is one hop from the desk and the MacBook.
6. Use tmux on the target so sessions survive console switches.

## Open

- Whether Fuji takes one of the three T3 Connect slots.
- How personal dev divides between Fuji and JasonZephyrus.
- What Envy's display is once Fuji has its monitor inputs.
