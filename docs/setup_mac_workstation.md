# Setup macOS Workstation

Follow the steps in order. Each one says what to do or links to the section or
doc that does. Set the Mac up as new: no Migration Assistant and no restore
from a backup, so everything on it comes from these repos.

## Before the Mac arrives

Do these on a machine that is already set up, then commit and push, so the new
Mac finds itself in the repos on its first deploy.

1. Pick its name. Every host-specific file is chosen by the short hostname.
2. Add its record to the host inventory, `<context>_hosts.json` in the
   credentials repo of the context that owns it: `name`, `contexts`, `user`,
   `os`, `aliases`, `hardware`, plus the optional blocks it should act on
   (`rustdesk`, `tailscale`). `hostname` (its address) is added in step 4
   below. See [repo_context_credentials.md](./repo_context_credentials.md).
3. Add its VS Code workspace files: `vscode/workspace.<host>.code-workspace`,
   and `vscode/workspace.<context>.<host>.code-workspace` in each other
   context's credentials repo. Copy them from a machine that holds the same
   repos, without that machine's thread worktree folders and without any path
   to a volume the new Mac will not have. See
   [setup_vscode.md](./setup_vscode.md#workspace-files).
4. Add its name to the `hosts:` lists it belongs in: the `<context>_repos.yaml`
   files (which repos it clones) and the overlay manifests (which entries
   deploy to it). Search those files for the machine it mirrors and add the new
   name beside it.
5. If its VS Code window is placed by a saved layout, add a title match for
   `<host> (Workspace)` to `window_layouts.json`
   ([Window layouts](#window-layouts-per-desktop)).
6. Run a deploy on the machine that draws the deployment map and read the new
   machine's column in `generated/deploy_map.txt`: it lists what the new Mac
   will receive ([repo_deploy_configs.md](./repo_deploy_configs.md)).

## On the new Mac

The order is by what each step unlocks: first a way in for a machine that is
already set up, then the repos, then the password manager, then every
sign-in, then the rest.

### Let another machine in

1. **Name it.** System Settings → General → About → Name, then pin the shell's
   hostname to it ([Set hostname](#set-hostname)). A deploy on a Mac with the
   wrong name skips its host-specific files.
2. **Turn on Remote Login.** System Settings → General → Sharing → Remote
   Login ([Enable SSH Server](#enable-ssh-server)).
3. **Authorize a set-up machine's key on it.** On that machine, once, with the
   new Mac's account password:

   ```bash
   ssh-copy-id <user>@<name>.local
   ```

   From here every terminal step below can be run from that machine with
   `ssh <user>@<name>.local`.
4. **Give it a fixed address.** Reserve one for it on the router, put it in
   the inventory record's `hostname`, and commit and push from the
   credentials repo.
5. **Make its own ssh key** ([Generate ssh keys](#generate-ssh-keys-if-needed))
   and register the public key in two places. Neither needs a sign-in on the
   new Mac:
   - GitHub, from a browser that is already signed in on any machine
     ([setup_git.md](./setup_git.md#generate-ssh-keys)).
   - `~/.ssh/authorized_keys` on each machine that hosts a credentials repo,
     from the set-up machine:

     ```bash
     ssh <user>@<name>.local 'cat ~/.ssh/id_rsa.pub' | ssh <user>@<hub> 'cat >> ~/.ssh/authorized_keys'
     ```

     Those machines and the clone URLs are in
     `notes/cloning_credentials_repos.md` in the personal credentials repo.
6. **Let the terminal reach the LAN**
   ([Pre-authorize Local Network access](#pre-authorize-local-network-access-for-the-lan)).
   The credentials repos are cloned over ssh from machines on the LAN.

### Bring it up from the repos

7. **Run bootstrap**, first with `--dry-run`, then for real with one
   `--credentials <ssh-url>` per credentials repo
   ([Run bootstrap](#run-bootstrap)).
8. **If the new Mac's records are on a branch** that is not merged yet,
   bootstrap has cloned the default branch, where this Mac is in no inventory.
   Switch every checkout that has the branch, refresh, and do both once more,
   because the first refresh clones the repos this Mac is now listed for:

   ```bash
   branch=<name>
   for repo in ~/GitHub/*/; do git -C "$repo" fetch -q origin "$branch" 2>/dev/null && git -C "$repo" switch -q "$branch" && echo "$repo"; done
   python3 ~/GitHub/dotfiles/src/refresh_machine.py
   ```

   Then `installmissing` in a new terminal offers the apps this Mac's contexts
   add, which bootstrap could not see.
9. **Open a new terminal** so the deployed shell config loads, and run
   `gitpullall --check`. It reports anything still behind or undeployed and
   changes nothing.

### Sign in, password manager first

10. **Bitwarden.** Open it and sign in before anything else: every sign-in
    below takes its password from it.
11. **Tailscale**: [setup_tailscale.md](./setup_tailscale.md).
12. **Chrome**: sign in to each profile, then reinstall each profile's web
    apps ([Chrome web apps](#chrome-web-apps-one-shim-per-site)).
13. **Apps a package list cannot install**: sign in to the App Store, then
    [mac_apps_non_brew.md](../app_lists/mac_apps_non_brew.md).
14. **Mail, Calendar, Messages and Full Disk Access** for the local MCP server:
    [setup_mac_mcp.md](./setup_mac_mcp.md).
15. **T3 Code and Claude**: [setup_t3_code.md](./setup_t3_code.md). On the Mac
    that keeps the T3 settings record, copy the recorded settings in before
    the next deploy (the README beside the record says how).

### Make it the desk machine

16. **System settings**, each a short section below:
    [scaling](#change-scaling),
    [key repeat](#set-key-repeat-delay-and-rate),
    [Dock and desktops](#enable-apps-collapsing-into-dock-icons),
    [Dock order](#set-app-order-on-dock),
    [menu bar](#trim-control-center-and-menu-bar),
    [trackpad](#hid-configuration),
    [Finder](#finder-configuration),
    [auto punctuation](#disable-auto-punctuation).
17. **Screen sharing.** On a desktop turn on Remote Management
    ([Enable SSH Server](#enable-ssh-server)). A Mac on the hosts list of the
    stay-unlocked entry gets its daemon from the next `gitpullall`, which asks
    for the sudo password once
    ([Stay unlocked](#stay-unlocked-after-a-screen-sharing-disconnect)).
18. **Hammerspoon**: open it, grant Accessibility, reload the config
    ([Hammerspoon](#hammerspoon-autohotkey-equivalent)). Window layouts are
    saved per set of displays, so a Mac on the layouts entry's hosts list with
    the same monitors as another one starts with that one's layouts.
19. **Stream Deck**, if the deck is plugged into this Mac
    ([Stream Deck](#stream-deck)).
20. **Remote access**, for a Mac whose inventory record declares it:
    [setup_rustdesk.md](./setup_rustdesk.md),
    [setup_vnc_server.md](./setup_vnc_server.md).
21. **Xcode**, if this Mac builds for iOS or watchOS and has the internal
    space: [setup_xcode_beta.md](./setup_xcode_beta.md).

### Finish

22. **Complete its inventory record.** Run
    `python3 ~/GitHub/dotfiles/src/host_facts.py` and copy the hardware facts
    it prints into the record. Commit and push from the credentials repo.
23. **Check.** `gitpullall --check` on this Mac reports nothing to do, and
    from another machine its ssh alias connects.

A Mac short on internal disk and carrying an external SSD has two more steps,
[Moving Homebrew Cache](#moving-homebrew-cache) and
[Moving Claude data directory](#moving-claude-data-directory-to-external-drive).
Skip both when the internal disk is big enough.

The rest of this page is the detail behind those steps.

## Run bootstrap

One command takes a bare Mac to cloned, synced, deployed and packaged. It is
idempotent, so it doubles as a repair tool on a machine that already works:

```bash
curl -fsSL https://raw.githubusercontent.com/ReadableCode/dotfiles/master/scripts/bootstrap.sh | bash
```

Add `--dry-run` first to see what it would do without changing anything, and
`--credentials <ssh-url>` (repeatable) to clone the credentials repos. Their URLs
are not in this public repo, see `notes/cloning_credentials_repos.md` in the personal
credentials repo. To pass options through the pipe, end the line with
`| bash -s -- --dry-run`.

Bootstrap installs Homebrew, git and uv if missing, clones dotfiles to `~/GitHub`, runs
`uv sync`, `clone_repos.py`, `sync_python_envs.py` and `deploy_configs.py`, then installs
the `brew` and `cask` lists of `app_lists/base_app_lists.yaml`, plus what this Mac's contexts add,
via `scripts/install_mac_apps.sh` (which reports what is already installed and prompts once
for the rest).

Bootstrap does not change macOS settings, sign in to anything, install the
apps in `mac_apps_non_brew.md`, or install Xcode. Those are the numbered steps
above.

## Set hostname

System Settings → General → About sets the computer name and the local
(Bonjour) name. It leaves `HostName` unset, and then the shell's `hostname`
and the prompt take whatever name the LAN's DNS hands back for this Mac's
address (a router can answer `Mac.ts.net lan`). Pin it to the same name:

```bash
sudo scutil --set HostName "$(scutil --get LocalHostName)"
```

## Always show all files

```bash
defaults write com.apple.finder AppleShowAllFiles -bool true && killall Finder
```

## Change scaling

System Settings → Displays → More Space

## Set key repeat delay and rate

System Settings → Keyboard
Set "Key Repeat" to Fast and "Delay Until Repeat" to one click below short

## Enable apps collapsing into dock icons

1. Open System Settings → Desktop & Dock.
2. Scroll to Windows & Apps.
3. Enable “Prefer tabs when opening documents” → Always (optional).
4. Then turn ON:
  ✅ “Minimize windows into application’s icon”.
4a. Mission control:
  Enable Group applications by application
5. Close Settings.

## Auto hide the dock

1. Open System Settings → Desktop & Dock.
2. Enable "Automaticcally Hide and Show the Dock"

## Disable Displays have separate spaces and other desktop settings

1. Open System Settings → Desktop & Dock.
2. Scroll to Mission Control.
3. Disable "Displays have separate spaces"
4. Disable "Show suggested and recent applications in Dock"
5. Disable "Automatically rearrange Spaces based on most recent use"

## Set app order on Dock

- Finder
- Apps
- App Store
- Settings
- Terminal
- Reminders
- Notes
- Bitwarden
- Chrome
- Edge
- Messages
- Phone
- FaceTime
- Contacts
- Mail
- Gmail
- Calendar
- Personal Calendar
- Outlook (PWA)
- Claude
- T3 Code
- VSCode
- Messenger
- Discord
- Slack
- Meet
- Teams
- Plex
- YouTube
- YTMusic
- Phone Mirroring
- Screen Sharing
- GLKVM
- Moonlight
- Parsec
- Tailscale
- OpenVPN
- Wireguard
- Steam
- Epic Games
- Activity Monitor
- Xcode Beta (if installed)
- Device Hub (if installed)
- Stream Deck

The Downloads stack and Trash sit past the divider at the end of the Dock.

## Disable clicking desktop moves windows

1. Open System Settings → Desktop & Dock.
2. Scroll to Desktop and Stage Manager.
3. Change the "Show Desktop" setting to Only in Stage Manager

## Trim control center and menu bar

System Settings → Menu Bar

1. Disable items in Menu Bar that you do not need.

## Show battery percentage and weather

System Settings → Menu Bar → Battery

1. Turn ON “Show Percentage”.

System Settings → Menu Bar → Weather

1. Turn ON “Weather”.
2. Click on the Weather item in Menu Bar
3. Click open weather to select your preferred city and settings

## Lid (a laptop you don't take with you)

On a Mac laptop you don't plan to take with you, keep it from sleeping when
the lid closes, on power or on battery. macOS has no lid action to change: a
closed MacBook sleeps unless it is in clamshell mode (on power with an
external display). The one switch that keeps it up is `disablesleep`, which
turns system sleep off entirely, idle sleep included:

```bash
sudo pmset -a disablesleep 1
pmset -g | grep SleepDisabled   # 1
```

## Thunderbolt dock (Corsair TBT100)

The dock's HDMI ports sit behind an ITE DisplayPort-to-HDMI bridge. When the
monitor on that cable is off or switched to another input it returns no EDID,
and the bridge presents its own fallback identity instead: a display named
"DP2HDMI 18200", preferred mode 1024x768, 60Hz only, 8-bit. macOS treats that
as a real monitor, restores the saved mirror config, and locks the built-in
panel into a hardware-mirror set with a sink that has no receiver behind it.

Symptom: the built-in screen flashes only while docked. Apple
power and battery never bring that video path up, so they are clean. Power
delivery and hotplug were ruled out from `pmset -g log` and the unified log;
the only display reconfiguration is the dock attach itself.

Diagnosis: `system_profiler SPDisplaysDataType` shows a "DP2HDMI" display
with Mirror: On next to Color LCD. Disabling that display in software stopped
the flashing immediately.

Fix: pull the HDMI cable out of the dock unless the monitor is actually on
that input, or switch the monitor to the dock input before docking so it
answers EDID. To disable the phantom display without unplugging (reversible;
a replug or reboot brings it back), compile and run this Swift probe, which
is the same private CoreGraphics call displayplacer uses:

```swift
import CoreGraphics
@_silgen_name("CGSConfigureDisplayEnabled")
func CGSConfigureDisplayEnabled(_ c: CGDisplayConfigRef, _ d: CGDirectDisplayID, _ on: Bool) -> CGError
var n: UInt32 = 0
var ids = [CGDirectDisplayID](repeating: 0, count: 8)
CGGetOnlineDisplayList(8, &ids, &n)
var cfg: CGDisplayConfigRef?
CGBeginDisplayConfiguration(&cfg)
for d in ids.prefix(Int(n)) where CGDisplayIsBuiltin(d) == 0 {
    _ = CGSConfigureDisplayEnabled(cfg!, d, false)
}
CGCompleteDisplayConfiguration(cfg, .permanently)
```

Note for any log work on this machine: inside a non-interactive zsh a bare
`log` is the zsh builtin and returns nothing; use `/usr/bin/log show`.

## HID Configuration

1. **System Settings → Trackpad → Point & Click**  
2. Turn on tap to click

### Enable tap dragging

Open System Settings → Accessibility → Pointer Control.  ￼
 2. Click on Trackpad Options…
 3. Check “Use trackpad for dragging”. Then choose your preferred dragging style:
 • “without Drag Lock” — you double-tap and hold the second tap, and then drag, releasing ends drag.  ￼
 • “with Drag Lock” — you double-tap and drag, and you can lift your finger and continue dragging; end by tapping again

## Finder Configuration

Finder → Settings → Disable "Open folders in tabs instead of new windows"

Finder → Settings → New Finder windows show: → Select home folder

Finder → Settings → Tags → Uncheck all tags

Finder → Settings → Advanced → Enable “Show all filename extensions”

Finder → Settings → Advanced → Enable “Keep Folders on Top In Windows when sorting by name”

Finder → Settings → Advanced → “When performing a search" → Change to "search the current folder"

Finder → View → Show Path Bar

Finder → View → Show Status Bar

- To show hidden files and folders, open a finder window and press `Command + Shift + .`

## Git Setup

- Follow instructions in [setup_git.md](./setup_git.md)

## GitHub CLI Setup

- Follow instructions in [setup_github_cli.md](./setup_github_cli.md)

## Clone dotfiles

```bash
cd ~
mkdir GitHub
cd GitHub
git clone git@github.com:ReadableCode/dotfiles.git
```

## Deploy configs (zshrc and friends)

All config links (zshrc, shared aliases, tmux, nvim, zed, VS Code, Hammerspoon,
Claude settings, ...) are driven by `deploy_manifest.yaml` — see
[repo_deploy_configs.md](./repo_deploy_configs.md):

```bash
cd ~/GitHub/dotfiles
uv run python src/deploy_configs.py status      # preview / drift report
uv run python src/deploy_configs.py             # deploy
```

Any pre-existing `~/.zshrc` is backed up to `data/config_backups/` and
replaced by a link to the repo version.

## Brew Setup

- Install brew, run one line at a time in terminal:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
# follow prompts to add pathing to shell profile
brew update
brew upgrade
brew upgrade --cask
brew cleanup
```

- Install the `brew` and `cask` lists of `app_lists/base_app_lists.yaml` with the installer,
  which lists what is already present and prompts once for the rest (this is what
  bootstrap runs):

```bash
bash ~/GitHub/dotfiles/scripts/install_mac_apps.sh
```

- See [mac_apps_non_brew.md](../app_lists/mac_apps_non_brew.md) for tools not in the brew lists

### Cleaning up brew to get disk space back

```bash
brew cleanup --prune=all
```

Do not `rm -rf ~/Library/Caches/Homebrew` on a host that redirects its cache:
that path is the abandoned pre-redirect copy, not the live one. `brew --cache`
says where the live cache actually is; `scripts/mac_cleanup_all.py` asks the
tool for the same reason.

### Moving Homebrew Cache

Do this when the internal disk is short on space and an external SSD is
attached; otherwise keep the defaults.

```bash
# create new cache directory
mkdir -p /Volumes/EnvyExtSSD/HomebrewCache
# set permissions for current user
sudo chown -R $(whoami) /Volumes/EnvyExtSSD/HomebrewCache
```

Persist it in the machine-local zsh config. `~/.zshenv.local` is a symlink
deployed by `deploy_configs.py`, so edit the repo file, not the link:

```bash
$EDITOR ~/GitHub/dotfiles/application_configs/bash/zshenv_local.envy
```

It must be `.zshenv`, not `.zshrc`. `.zshrc` is read by interactive shells
only, so exports placed there are invisible to every script, launchd job, cron
entry and agent tool call, and each of those then rebuilds its cache under
`~`, on the disk the redirect exists to protect. That is exactly the failure
this avoids: with the exports in `~/.zshrc.local` instead, 4.7 GB of duplicate
`Homebrew`, `go-build` and `uv` caches quietly grew on the internal disk.
Check both kinds of shell agree after any change:

```bash
zsh -c 'echo $HOMEBREW_CACHE'      # non-interactive - the one that regressed
zsh -lic 'echo $HOMEBREW_CACHE'    # interactive
```

The exports are unconditional on purpose. If the SSD is not mounted,
brew/go fail instead of rebuilding the caches on the internal disk the
redirect exists to protect; the shell prints a warning to stderr saying the
volume is missing, so a failing `brew install` is easy to explain. Nothing in
`.zshenv` may print to *stdout*: a stdio MCP server is started through a shell
and a banner there breaks the JSON-RPC framing.

The uv cache stays on the internal disk, and `UV_CACHE_DIR` must not be set.
Only caches a tool consumes itself belong on the SSD. uv's cache is different:
every `uv sync` links each package from the cache into the repo's `.venv`, an
APFS clone on macOS that shares blocks with the cache, so one copy of pandas
serves every repo that pins it. A clone cannot cross volumes, so redirecting
the cache makes uv fall back silently to full copies: 5.5 GB of venvs across
19 repos on the internal disk against a 480 MB cache on the SSD. Venvs created
while it is redirected stay copies until re-created; a `uv sync --reinstall`
in the repo rebuilds them as clones.

A machine with no `zshenv_local.<host>` variant has no `~/.zshenv.local` at all
(there is no bare default); `.zshenv` skips it and the manifest entry reports
`SKIP_VARIANT`.

## Claude Setup

### Moving Claude data directory to external drive

Do this only when the internal disk is short on space and an external SSD is
attached; otherwise leave the folder where it is. Quit Claude fully first, then:

```bash
mv ~/Library/Application\ Support/Claude /Volumes/EnvyExtSSD/Claude
ln -s /Volumes/EnvyExtSSD/Claude ~/Library/Application\ Support/Claude
```

### Telemetry stays on

`DISABLE_TELEMETRY=1` silently disables `/remote-control`, which is how the
mobile app reaches a session. Leave telemetry on in the Claude settings.

## Clipboard History (Maccy)

macOS has no built-in clipboard history. Install Maccy for a free, minimal visual clipboard manager:

```bash
brew install --cask maccy
```

- Open Maccy → Preferences → set hotkey (default: `Cmd+Shift+C`)
- Shows a searchable visual list of recent clipboard items

## Hammerspoon (AutoHotkey equivalent)

Hammerspoon is a free Mac automation tool scriptable in Lua — use it for hotkeys, window management, and macros.

```bash
brew install --cask hammerspoon
```

The dotfiles config is deployed by the manifest (entry `hammerspoon_init` in
`deploy_manifest.yaml` — see [repo_deploy_configs.md](./repo_deploy_configs.md)):

```bash
cd ~/GitHub/dotfiles && uv run python src/deploy_configs.py
```

- Launch Hammerspoon from `/Applications` — it lives in the menu bar
- Click the menu bar icon → **Reload Config**
- Grant Accessibility permissions when prompted: System Settings → Privacy & Security → Accessibility

Current hotkeys defined in `application_configs/hammerspoon/init.lua`:

| Hotkey | Action |
| -------- | -------- |
| `Cmd+Shift+C` | Copy selection, open as Google Sheets URL |
| `Cmd+Shift+F` | Copy selection, open as Google Drive folder URL |
| `Cmd+Shift+V` | Paste as plain text (strips formatting) |
| `Ctrl+Shift+T` | Open front Finder window in Terminal |
| `Ctrl+Shift+L` | Apply saved layouts to every desktop in sequence |
| `Ctrl+Shift+H` | Show the hotkey cheatsheet |

The open-by-ID keys use Cmd because they are a modified copy (`Cmd+C`), the Mac
form of the AutoHotkey `Ctrl+Shift+C` / `Ctrl+Shift+F`. As global hotkeys they
take `Cmd+Shift+F` (VS Code find in files) and `Cmd+Shift+C` (Chrome inspect,
Maccy's default) away from every app.

Only applying everything has a window-layout key. The rest are commented out in
the Bindings section of `init.lua` (uncomment the line and its `hotkeyRef` row to
put one back) and stay reachable another way:

| Former hotkey | Action | Route now |
| -------- | -------- | -------- |
| `Ctrl+Shift+A` | Apply the saved layout to this desktop only | `hs -c "wl.applyHere()"` |
| `Ctrl+Shift+S` | Recapture **all** windows on this desktop | `/snapshot`, editor button |
| `Ctrl+Shift+W` | Recapture **only the focused app's** window(s) | `/snapshotApp`, editor button |
| `Ctrl+Shift+E` | Open the visual layout editor | <http://localhost:21212/editor> |
| `Ctrl+Shift+P` | Enforce every app's desktop assignment | `/fixAssign?force=1&dock=1` |
| `Ctrl+Shift+G` | Send visible windows to the desktop they belong on | `/gather` |

### Window layouts (per desktop)

Saved layouts live in `application_configs/hammerspoon/window_layouts.json`.
Because `init.lua` is symlinked from the repo, Hammerspoon follows the link and
writes that JSON back into the repo, so it can be committed. The desktop number
is detected automatically — you are only prompted if detection fails.

Layouts anchor on screen *orientation* (portrait vs landscape) rather than
display IDs, so they survive the KVM re-enumerating the monitors.

Window positions are kept per display set, under `"displays"`, named after the
screens attached (their names sorted and joined with ` + `). A Mac uses the set
that matches its screens right now, so the same MacBook gets the desk positions
on the desk monitors and leaves positions alone on its own display. Which
desktop a window lives on does not depend on the screens, so `"assign"` sits at
the top of the file and a window's desktop is read from every display set's
entries. On screens with no saved set, Ctrl+Shift+L still re-pins All Desktops
apps, sends windows to their desktops and walks every desktop (which clears the
windows-not-coming-to-front bug), then shows "Desktops sorted, no window layout
for <screens>" instead of positioning anything. To give a screen set positions,
arrange the windows and snapshot: that starts its own entry. A layout entry for
a screen orientation that is not attached is skipped rather than moved onto
another screen.

#### Assignment and position are separate

*Which desktop* an app lives on and *where on the screen* it sits are different
questions, so they are different config, and either can exist without the other:

| | Where it lives in the JSON | What it means |
| --- | --------------------------- | --------------- |
| assignment | top-level `"assign": {"Mail": "all", "Microsoft Edge": 3}`, shared by every display set | Which desktop the app's windows belong on. This is the Dock's Options → Assign To setting, which the config enforces. |
| rectangle | `"all"` for all-desktops apps, `"1"`/`"2"`/`"3"` otherwise | Where the window sits. |
| title match | `"match"` on a rectangle | *Which window* of that app the rectangle is for. |

So `"Microsoft Edge": 3` with no rectangle is "keep Edge on desktop 3, I don't
care where it sits". VS Code is the mirror image: three rectangles, no
assignment, because it is three separate windows.

An All Desktops app has **one** window that shows up everywhere, so it cannot be
in two places at once — a per-desktop rectangle for it is a lie waiting to drift.
Those windows live in `"all"` and are drawn on every tab of the editor, and the
assignment is what decides which side a captured window lands on.

An app with neither is simply not managed: apply never touches it. Un-configuring
an app means dropping both, which the editor's **Remove app…** does in one go.

#### Telling one window of an app from another

The Dock can only assign a whole app to a desktop, which is no help for VS Code:
it wants a different window on each. So a rectangle may carry `"match"`, a
substring of the window title:

```json
{ "app": "Code", "match": "envy (Workspace)", "screen": "landscape", ... }
```

Titles change as you switch files, so match the stable tail — VS Code puts the
workspace there (`envy (Workspace)`, or a remote machine's hostname) and
Chrome puts the profile there (`Jason (Personal)` on desktop 1, a work
profile on desktop 2). Because those matches name real hostnames and client
Chrome profiles, `window_layouts.json` is private: dotfiles carries only a
gitignored symlink and the data deploys from personal_credentials
(entry `hammerspoon_window_layouts`).

An entry may also **omit `unit` entirely**:

```json
{ "app": "Google Chrome", "match": "Jason (Personal)", "screen": "landscape" }
```

That says "this window belongs on this desktop, don't manage where it sits" — the
per-window version of an assignment, and the only way to say it for an app whose
windows want different desktops. Gather uses those entries; apply ignores them.
In the editor they appear under "Desktop N, not positioned", and the
**Stop positioning** / **Give it a rectangle** button moves an entry between the
two states.

A match beats the screen when apply hands windows out, and recapture refills a
matched slot from the window it names rather than whichever one came up first —
otherwise a recapture would swap two VS Code windows' rectangles. The editor
warns when an app has rectangles on more than one desktop and no match, since
that is the case nothing can resolve.

**Capture is split in two**, because recapturing everything after nudging one
window is how a half-arranged desktop overwrites good entries:

- `/snapshot` — recapture every window on this desktop.
- `/snapshotApp` — recapture only the focused app, leaving the rest of that
  desktop's saved entries untouched. This is the one to use after moving a
  single window. An app with two saved windows (GLKVM) keeps both slots, matched
  in order.

Both **merge** rather than replace. A saved entry carries things no capture can
reconstruct — its title match, and whether it is positioned at all — so
rebuilding the list from the screen would silently delete them. Merging also
means closing an app does not delete its layout. Windows on screen with no entry
are still added.

**Apply** with `Ctrl+Shift+L`, which walks every desktop in turn and gathers
first (see below). `wl.applyHere()` does the same for this desktop only.

#### Getting windows onto the right desktop after a restart

VS Code reopens every window on one desktop at login. **Gather** (`/gather`)
sends each window visible from here to the desktop the config names, working it
out from the app's assignment, then from a rectangle whose title match fits the
window, then — if the app has rectangles on exactly one desktop — that one.
Anything ambiguous is left alone. `Ctrl+Shift+L` gathers on every desktop first
and lays everything out second, so a window that arrives somewhere already
processed still gets positioned.

The move itself is a hand gesture, not an API call. `hs.spaces.moveWindowToSpace`
is the obvious route and it is a lie on this macOS: it returns `true` and the
window does not move (verified — `windowSpaces` reports the same space before and
after). What does work is what a person does: macOS carries a window that is
mid-drag when you press its "switch to desktop N" shortcut, so `wl.dragToDesktop`
grabs the title bar, holds, switches, and lets go. It grabs 30% across to stay
clear of the traffic lights and of whatever an app puts in the middle of its
title bar.

#### Visual editor

`window_layout_editor.html` lives at <http://localhost:21212/editor>, served by
Hammerspoon's own local HTTP server. It draws both monitors at their true proportions and lets you drag and resize
the saved rectangles instead of editing fractions by hand:

- Solid blue outlines are this desktop's windows; dashed purple ones marked `∀`
  are the all-desktops windows, drawn on every tab — drag one and it moves on all
  of them, because it is one window.
- Drag to move, corner/edge handles to resize; shift-click for multi-select.
- Windows snap to screen edges, a chosen grid (halves … twelfths), and the edges
  and centres of the other windows, with guides showing what caught. Hold
  <kbd>alt</kbd> while dragging to ignore snapping.
- **Scope** buttons move the selected app between all-desktops and this-desktop.
  They only ever re-file a rectangle the app already has; the **Add** buttons are
  what create one.
- **Match…** copies the selected rectangle onto any other entries you tick,
  including ones on other desktops. The entry list only shows one desktop at a
  time, so this is the way to give Slack on desktop 2 and Teams on desktop 3 the
  same slot as Messages on desktop 1.
- The **Desktop assignment** panel is a row per app with a dropdown, listing apps
  whether or not they have a rectangle. Apps assigned with no rectangle also show
  up in the entry list under "Assigned, no rectangle", so they cannot get lost.
- Removing config: hover any row in the entry list for an `×` that deletes that
  one rectangle, or use **Remove app…** to drop every rectangle the app has on
  every desktop. That one confirms first, spelling out exactly what it deletes.
  It leaves the All Desktops pin alone — drop that with the app's chip.
- Every button carries a hover tooltip spelling out exactly what it rewrites —
  the two recapture buttons name the desktop and say what gets lost.
- Alignment tools for the selection: align, distribute, equal size, close gaps,
  and **stack &amp; fill**, which divides the screen among the selected windows in
  their current order — the fast way to tidy the vertical monitor.
- Arrow keys nudge, alt+arrows resize, `⌘S` saves.
- "Ghost live windows" overlays where the windows actually are right now, so you
  can see saved-versus-actual before applying.
- Recapture-all and recapture-this-app are buttons too, and they only light up
  on the desktop you are standing on.

Saves are written by a fixed-key-order encoder, so editing one window produces
one window's worth of git diff rather than reshuffling the whole file.

The same server backs the Stream Deck keys (Website action, "GET request in
background"): `/applyLayouts`, `/apply?space=N`, `/snapshot`, `/snapshotApp`,
`/gather`, `/pull`, `/fixAssign` (`?force=1&dock=1` for enforce all),
`/learnAssign`, `/reload`. It binds to localhost only.

#### One screen: pulling windows onto one desktop

With the landscape monitor on the KVM's other machine, the windows that
normally share the portrait slot across desktops are wanted side by side on
one desktop. The top-level `"pull"` names the desktop to gather on and the
windows to bring, each with the desktop it is taken from (`"from"`) and its
rectangle there. `/pull` (the Stream Deck's Desk folder, "One Screen") walks
the desktops, drags each named window onto the pull desktop, applies the
attached display set's layout for that desktop, places the pulled windows over
it and leaves you standing there. It is not tied to a display set, since its
rectangles are all on the portrait screen, so it works before or after the
KVM switch.

An entry's optional `"press"` names a button inside the window to click once
it is placed, by its accessibility label: `"Calendar"` switches the Outlook
web app off Mail. It is a real click at the button's centre, since Outlook
reports AXPress as done and stays put. Pressing One Screen again reuses the
windows already pulled rather than looking for more.

`"from"` picks the window instead of a title match because Chrome web apps
report no window title, so a personal and a work calendar window of the same
web app differ only by desktop. Each pulled window is remembered (in
`hs.settings`, so a reload keeps it) with the desktop it came from, and gather
sends it back there ahead of every other rule: `Ctrl+Shift+L` undoes a pull.

#### Enforcing assignments

Two things go wrong. An app pinned to All Desktops still *shows* the checkmark in
its Dock menu but stops following you between desktops (typically after a KVM
flip); and an app that belongs on one desktop drifts onto another. Both are
repaired from `"assign"`, which must name each app exactly as macOS does
(`T3 Code (Beta)`, not an older channel's name) or it is skipped.

A third failure is a long-standing macOS bug, not drift: on desktop 1, usually
after a display reconnect, every All Desktops window gets stuck above every
single-desktop window, so clicking Mail or Calendar activates it without
bringing it forward. Re-pinning frees one app at a time; switching to another
desktop and back (`Ctrl+2`, `Ctrl+1`) clears it at once, and so does the
`Ctrl+Shift+L` walk.

Detection needs no menus: `hs.spaces.windowSpaces()` reports every space a window
is on, and `wl.spaceIndex()` maps space IDs to desktop numbers, so "on every
desktop" and "on exactly desktop N" are directly observable. A mismatch with
`"assign"` is the bug.

The repairs drive the Dock's own right-click menu (Options → All Desktops / This
Desktop / None), readable and pressable without ever being rendered:

- **Fix drift** shoves misplaced windows onto their desktop and runs the
  un-assign / re-assign cycle on any stale All Desktops app. No desktop
  switching, so this is what runs automatically five seconds after a display
  change and again before `Ctrl+Shift+L`.
- **Enforce all** (`/fixAssign?force=1&dock=1`) also writes the numbered
  assignments. macOS resolves "This Desktop" against wherever you are standing,
  so this visits each desktop in turn and comes back. Every step is traced to the Hammerspoon console
  with a `[wl]` prefix.
- **Learn** records where each open app currently lives as its intended
  assignment. It merges rather than replaces, so apps that happen to be closed
  keep whatever they had.

### Switching desktops programmatically

With "Displays have separate Spaces" off, the only reliable way to switch
desktops from Hammerspoon is `hs.eventtap.keyStroke({"ctrl"}, "<n>", 0)`, the
system "Switch to Desktop N" hotkey. ctrl+arrow keystrokes are not honored and
`hs.spaces.gotoSpace` fails with "no display with specified id found" because
the Dock's Mission Control AX element is empty on this macOS. The `hs.spaces`
read APIs work. AX cannot see windows on inactive spaces, so each desktop must
be visible when its layout is applied; that is why init.lua walks desktops
with ctrl+N. Hammerspoon has `hs.ipc` on and a `wl` global, so the running
instance can be driven from a shell (`hs -c "wl.applyAll()"`); reload with
`killall Hammerspoon && open -g -a Hammerspoon`. From a script or an agent
close stdin (`hs -c "..." </dev/null`) or feed the code on stdin
(`hs -s <<'EOF'`): when stdin is a pipe the client runs the `-c` command and
then keeps reading the pipe for more code until it closes, so an inherited
pipe that never closes looks like a hang while the command has already run.
Stream Deck's Website action
drops custom URL schemes; its "GET request in background" mode is what reaches
the loopback trigger server.

### Moving a window to another desktop

`hs.spaces.moveWindowToSpace` returns true and does nothing on this macOS, so
init.lua drags the window by its header while pressing ctrl+N. The grab point
is read from the window's accessibility tree each time: the widest strip of the
top 44px with no control in it, because a press on a control (Slack's search
box) focuses the control and the window stays put, and apps move their
controls between releases, so a fixed grab point stops working. A
control-free point is not always draggable either: Teams marks only part of
its header as the window's drag region, so each candidate (the gaps, the fixed
spots, then every 60px across) is first tested with a small drag in place, and
only a point that lifts the window is used for the move. Before pressing
it checks what is under the cursor and skips a point that belongs to another
window, since a stranded window can share its rectangle with the one that
belongs there. The console line per attempt names the point and what it
landed on, e.g. `drag Slack -> desktop 2 at gap 739-919 (x+829, on Slack
AXToolbar History Navigation): ok`; `wl.grabPoints(win)` prints the candidates
without dragging.

## Stream Deck

The Stream Deck app comes from the app lists, so bootstrap installs it. Its
profiles are not deployed, because the app rewrites them on every key edit. A
record of them is kept in the personal credentials repo instead (`streamdeck/`,
a `method: ingest` entry, see [repo_deploy_configs.md](./repo_deploy_configs.md)).

On a new Mac, copy the recorded profiles into place before opening the app for
the first time, then plug the deck in. `streamdeck/README.md` beside the
record has the commands.

The keys that move windows call Hammerspoon's local server
([Visual editor](#visual-editor)), so they work once Hammerspoon is running on
the same Mac.

## Chrome web apps: one shim per site

Chrome on macOS creates exactly one app shim per web-app id, shared by every
profile, so two Dock icons for one site are impossible. To get a profile
switcher inside the app: in that profile open chrome://apps, right-click the
app, "Create shortcuts...", then fully quit the app and relaunch it from the
Dock (the shim rebuilds its profile menu at launch). "Open in <app>" alone
does not register the profile. The in-page Google avatar only lists that
profile's accounts. Diagnostics: chrome://web-app-internals.

A Dock icon that turns into a question mark means the shim under
`~/Applications/Chrome Apps.localized/` is gone. Uninstalling a web app on any
device signed in to the profile propagates through Chrome Sync and deletes the
shim here; a reinstall on that device arrives as a sync install, which Chrome
marks as not installed on this Mac and gives no shim. Fix: chrome://apps in
that profile, right-click the app, Install; the shim returns at the same path.
Nothing in the app lists or `app_removals.yaml` removes shims.

## Enable SSH Server

- System Settings -> General -> Sharing -> Remote Management (desktops only;
  a portable Mac keeps Remote Management and Screen Sharing off and carries
  `"vnc_server": false` in the inventory, see `setup_vnc_server.md`)
- System Settings -> General -> Sharing -> Remote Login (Allow access for:
  Only these users -> Administrators)

### Stay unlocked after a Screen Sharing disconnect

Screen Sharing puts the Mac back in the state it found it: a session that
started at the lock screen locks again on disconnect (`ScreensharingAgent` calls
`SACLockScreenImmediate`, visible in the `loginwindow` log), so the next session
starts locked too and it repeats every time. A desktop that agents drive stays
unlocked until someone locks it, through a `method: system` manifest entry: a
LaunchDaemon that sets `RestoreMachineState` to false in
`/Library/Preferences/com.apple.RemoteManagement` at load and at every boot.

The same daemon sets `VNCAlwaysStartOnConsole` to true. A viewer signing in with
only the VNC password (a phone's VNC app) carries no username, so without it
macOS puts up a temporary login window (`uid -2`, its own session on a virtual
display) that looks like the lock screen, and moves the viewer to the real
session after a login there. With it the viewer goes straight to the console.

`screensharingd` reads this key once when it starts, and it exits about 15
seconds after the last viewer leaves. A viewer that stays connected keeps the old
process and its login session alive, so after a change every viewer has to
disconnect before it applies. A log line `should start on console  pref 1` shows
it took.

The agent reads `RestoreMachineState` for any user on the current host, which is
that file and not `~/Library/Preferences`, so it takes root. The entry is scoped
by its `hosts` list to the Macs that want it; `gitpullall` on one of them asks
for the sudo password once when it has a system file to place. Anyone at the
desk can use such a Mac after a disconnect, and the VNC password alone reaches
the desktop, so a Mac joins the list only on purpose.

### Key-only logins on portable Macs

Once a key login from another machine works (its `id_rsa.pub` is in
`~/.ssh/authorized_keys` here), turn password and keyboard-interactive logins
off. `sshd_config` includes `sshd_config.d/*` before its own settings and sshd
keeps the first value it reads, so a file sorting before `100-macos.conf` wins.
launchd starts sshd per connection, so no restart is needed.

```bash
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' | sudo tee /etc/ssh/sshd_config.d/000-key-only.conf
```

Confirm from the other machine that `ssh -o PubkeyAuthentication=no jason@<host>`
is refused with `Permission denied (publickey)`.

### Generate ssh keys if needed

- open terminal and run commands:

  ```bash
  cd ~
  ls -a
  ```
  
- if .ssh directory doesn't exist:

  ```bash
  mkdir .ssh
  ```
  
- enter .ssh directory

  ```bash
  cd .ssh
  ```
  
- if .pub key doesn't exist:

  ```bash
  ssh-keygen -t rsa -b 4096
  # press enter to accept defaults
  ```

- To create an additional key or with a different name:

  ```bash
  ssh-keygen -t rsa -b 4096 -f ~/.ssh/key_name
  ```
  
- Run the following command and copy just the key if needed to deploy:

  ```bash
  cat ~/.ssh/id_rsa.pub
  ```

## Pre-authorize Local Network access for the LAN

macOS's Local Network privacy check (System Settings → Privacy & Security →
Local Network) blocks each app's LAN traffic until its one-time prompt is
approved. Symptoms of a missed/denied prompt: "No route to host" from CLI
tools (e.g. Claude Code) or "Transport error" from T3 Code remote
environments, against LAN hosts that ping fine from Terminal. The prompt is
easy to lose and can't be clicked in headless/agent-driven setups, so
allowlist the home subnet system-wide instead of relying on per-app toggles:

```bash
sudo defaults write com.apple.network.local-network AllowedWiFiLocalNetworkAddresses -array "192.168.86.0/24"
sudo defaults write com.apple.network.local-network AllowedEthernetLocalNetworkAddresses -array "192.168.86.0/24"
```

The denial is per binary and inconsistent: in one session `/usr/bin/ssh` and
`nc -z` reached LAN hosts while venv Python sockets to the same host got
errno 65 "No route to host". A Python LAN failure next to a working ssh does
not rule this permission out; check from your own terminal before concluding a
host is down.

## Disable auto punctuation

System Settings → Keyboard → Text Input → U.S. -> Edit -> Turn off dobule space to period and other auto punctuation features

## Python Setup

- Follow instructions in [setup_python.md](./setup_python.md)

## VSCode Setup

- Follow instructions in [setup_vscode.md](./setup_vscode.md)

## Docker Setup

- Follow instructions in [setup_docker.md](./setup_docker.md)

## T3 Code Setup

- Installed from the app lists of each context that uses it (`cask "t3-code"`); to connect agents and set up
  providers, follow instructions in [setup_t3_code.md](./setup_t3_code.md)
