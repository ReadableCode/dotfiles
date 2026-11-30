# Setup macOS Workstation

Every step is written out here, in the order to do it. Set the Mac up as new:
no Migration Assistant and no restore from a backup, so everything on it comes
from these repos.

## Before the Mac arrives

Do these on a machine that is already set up, then commit and push, so the new
Mac finds itself in the repos on its first deploy.

1. Pick its name. Every host-specific file is chosen by the short hostname.
2. Add its record to the host inventory, `<context>_hosts.json` in the
   credentials repo of the context that owns it: `name`, `contexts`, `user`,
   `os`, `aliases`, `hardware`, plus the optional blocks it should act on
   (`rustdesk`, `tailscale`). `hostname` (its address) is added once the Mac
   has a fixed address. See
   [repo_context_credentials.md](./repo_context_credentials.md).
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
   `<host> (Workspace)` to `window_layouts.json`, beside the entry of the
   machine it mirrors.
6. Run a deploy on the machine that draws the deployment map and read the new
   machine's column in `generated/deploy_map.txt`: it lists what the new Mac
   will receive ([repo_deploy_configs.md](./repo_deploy_configs.md)).

## On the new Mac

The order is by what each step needs: a usable keyboard and mouse, a way in
for a machine that is already set up, the repos and the apps they install, the
password manager, the browsers, every sign-in, then the rest.

### 1. Keyboard and mouse

**Mouse wheel direction.** System Settings → Mouse → turn off **Natural
scrolling**. Logi Options+ can hold the wheel direction per mouse (Standard),
but it is installed in step 14; until then this is the switch.

**Stop the "identify your keyboard" window.** macOS keeps each keyboard's type
in `/Library/Preferences/com.apple.keyboardtype.plist`, keyed by product and
vendor id, and asks about a keyboard that has no record every time it
connects. A keyboard behind a USB switch reconnects on every switch. Write the
records for the desk's Logitech receivers (vendor 1133, type 40 is ANSI), in
Terminal:

```bash
for product in 50475 50493 50504; do sudo defaults write /Library/Preferences/com.apple.keyboardtype keyboardtype -dict-add "$product-1133-0" -int 40; done
```

For another keyboard, `hidutil list | grep -i -E 'keyboard|receiver'` prints
its vendor and product id in hex; the record key is
`<product id>-<vendor id>-0` with both in decimal. Types: 40 ANSI, 41 ISO,
42 JIS. A record takes effect the next time the keyboard connects.

**Key repeat.** System Settings → Keyboard: **Key repeat rate** all the way to
Fast, **Delay until repeat** one notch left of Short.

**Auto punctuation.** System Settings → Keyboard → Text Input → Edit: turn off
**Add period with double-space** and the other automatic corrections.

**Mouse speed.** System Settings → Mouse → **Tracking speed**: the seventh
notch of ten (`defaults read -g com.apple.mouse.scaling` prints 1.5).

### 2. Name it

System Settings → General → About → **Name**: type the Mac's name. Every
host-specific file is chosen by it, so a deploy on a Mac with the wrong name
skips them.

That sets the computer name and the local (Bonjour) name and leaves `HostName`
unset, and then the shell's `hostname` and the prompt take whatever name the
LAN's DNS hands back for this Mac's address. Pin it to the same name, in
Terminal:

```bash
sudo scutil --set HostName "$(scutil --get LocalHostName)"
```

### 3. Turn on Remote Login

System Settings → General → Sharing → **Remote Login**: turn it on, then click
the ⓘ beside it and set:

- **Allow full disk access for remote users**: on. Without it an ssh session
  cannot read Desktop, Documents, Downloads, Mail, Messages or an external
  volume, and tools run over ssh fail there with "Operation not permitted".
- **Allow access for**: **Only these users**, with **Administrators** in the
  list (it is there by default).

### 4. Authorize a set-up machine's key on it

On a machine that is already set up, once:

```bash
ssh-copy-id <user>@<name>.local
```

It asks whether to trust the new Mac (yes) and then for the new Mac's account
password. Check that no password is asked any more:

```bash
ssh <user>@<name>.local hostname
```

From here every terminal step below can be run from that machine over ssh.

On a portable Mac, turn password logins off now that a key works.
`sshd_config` includes `sshd_config.d/*` before its own settings and sshd keeps
the first value it reads, so a file sorting before `100-macos.conf` wins, and
launchd starts sshd per connection, so no restart is needed:

```bash
printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' | sudo tee /etc/ssh/sshd_config.d/000-key-only.conf
```

Confirm from the other machine that
`ssh -o PubkeyAuthentication=no <user>@<name>.local` is refused with
`Permission denied (publickey)`.

### 5. Give it a fixed address

Reserve an address for the Mac on the router. Then, on the set-up machine, put
it in the Mac's inventory record as `"hostname": "<address>"`
(`<context>_hosts.json`) and commit and push that credentials repo. The ssh
and vnc aliases on every machine use it from their next pull.

### 6. Make its own ssh key and register it

In Terminal on the Mac. Press Enter at each prompt to accept the defaults:

```bash
ssh-keygen -t rsa -b 4096
cat ~/.ssh/id_rsa.pub
```

Register the public key (the line `cat` printed) in two places:

- **GitHub**, in a browser that is signed in to it: profile picture →
  Settings → SSH and GPG keys → New SSH key, paste it. No browser is set up on
  this Mac yet, so use another machine's, or sign in with Safari here.
- **`~/.ssh/authorized_keys` on each machine that hosts a credentials repo**,
  from the set-up machine, once per host:

  ```bash
  ssh <user>@<name>.local 'cat ~/.ssh/id_rsa.pub' | ssh <user>@<hub> 'cat >> ~/.ssh/authorized_keys'
  ```

  Those hosts and the clone URLs are in `notes/cloning_credentials_repos.md`
  in the personal credentials repo.

### 7. Let apps reach the LAN

macOS blocks each app's LAN traffic until its one-time Local Network prompt is
approved, and the prompt is easy to lose. Allow the home subnet for every app
instead, in Terminal on the Mac:

```bash
sudo defaults write com.apple.network.local-network AllowedWiFiLocalNetworkAddresses -array "192.168.86.0/24"
sudo defaults write com.apple.network.local-network AllowedEthernetLocalNetworkAddresses -array "192.168.86.0/24"
```

A missed prompt looks like "No route to host" from a command-line tool, or
"Transport error" from T3 Code, against a LAN host that pings fine. The denial
is per binary: ssh can reach a host while a Python socket to it is refused.

### 8. Run bootstrap

In Terminal on the Mac. First see what it would do:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ReadableCode/dotfiles/master/scripts/bootstrap.sh)" bootstrap --dry-run
```

Then run it, with one `--credentials <ssh-url>` per credentials repo:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ReadableCode/dotfiles/master/scripts/bootstrap.sh)" bootstrap --credentials <ssh-url> --credentials <ssh-url>
```

The script is passed as an argument, never piped into bash: it asks questions,
and a piped script reads its own text as the answers.

What it does, in order:

1. Creates `~/GitHub`.
2. Installs Homebrew and uv when they are missing, asking before each, and
   git. Homebrew's installer asks for the account password and brings the
   Command Line Tools with it.
3. Clones dotfiles into `~/GitHub`.
4. Clones each credentials repo passed with `--credentials`. This is where
   they are cloned: nothing has to be cloned before this step. It needs the
   Mac's key on the machines that host them, which is step 6.
5. Clones every repo those credentials repos list for this Mac. The repos of
   a context that uses a key of its own fail to clone here, because that key
   needs a browser to register it. Step 12 makes those keys and clones them.
6. Syncs each repo's Python environment.
7. Deploys the configs: every link the manifests give this Mac. A few entries
   are root-owned system files, and the deploy asks for the sudo password
   once to place them. On a desk Mac those are the daemon that keeps it from
   ever sleeping and the one that keeps it unlocked after a Screen Sharing
   disconnect.
8. Reports which apps of the `brew` and `cask` lists are already installed,
   including what this Mac's contexts add, and asks before installing the
   rest. `--skip-apps` leaves this part out.
9. Makes sure a Go toolchain is present, then prints what is still manual.

It is idempotent, so run it again any time: it changes nothing that is already
right.

It does not change macOS settings, sign in to anything, or install the apps of
step 14 or Xcode.

### 9. Open a new terminal and check

A new terminal loads the deployed shell config. Then:

```bash
gitpullall --check
```

It reports anything still behind or undeployed and changes nothing.

### 10. Bitwarden

Open Bitwarden and sign in before anything else: every sign-in below takes its
password from it.

### 11. Browsers

Bootstrap installed the browsers. Set up every profile now, because the steps
after this one sign in to things in them.

**Chrome**

1. Open Chrome and sign in with the first account: **Sign in to Chrome**, then
   **Turn on sync** → **Yes, I'm in**. That account's bookmarks and extensions
   follow. Sign in to the password manager's extension when it appears.
2. Name the profile. In that window open `chrome://settings/manageProfile` (the
   page is titled Customize profile) and type the name in **Name your Chrome
   profile**.
3. For each further account: click the profile picture at the top right →
   **Add Chrome Profile** → **Sign in**, then **Turn on sync** → **Yes, I'm
   in**. Name the profile the same way from one of its own windows.
4. A work account that an organization manages makes Chrome ask **Do you want
   to create a new profile for work?** The answer decides the folder:
   - **Yes, keep my data separate from work** moves the account into a new
     profile, one folder number higher than the profile you added, and removes
     the one you added.
   - **No, continue to work in this profile** keeps it in the profile you are
     in.

   Either way its name starts as the account's domain until you change it.
5. After adding each profile, open `chrome://version` in it and read the end
   of **Profile Path**. It has to be the folder that profile has on the other
   machines. A profile in the wrong folder is moved with Chrome closed; the
   commands are in the note named below.
6. To use up a folder number when a profile has to land on a higher one, add
   an empty profile and delete it: profile picture → **Add Chrome Profile** →
   **Continue without an account**, then profile picture → **Manage Chrome
   profiles** → the three dots on that profile's card → **Delete**.

**Edge**, when a context uses it

1. Open Edge and sign in with the first account when it asks (**Sign in to
   sync data**).
2. For each further account: open `edge://settings/profiles` → **Add
   profile** → **Sign in to sync data**.
3. Check each profile's folder at `edge://version`, the same way.

**Name and folder of each profile.** Both have to match the other machines:

- The name. Saved window layouts find a browser window by its profile name.
- The folder (`Default`, `Profile 1`, `Profile 2`, ...). Tools open a page in a
  profile by its folder. A browser gives the first profile `Default` and each
  new one the next number, and never reuses the number of a deleted profile.
  To skip a number, add an empty profile and delete it again. `chrome://version`
  and `edge://version` show the folder of the profile you are in, under
  Profile Path.

Which account goes in which browser, under which name and folder, and how to
move a profile that landed in the wrong folder, is in
`notes/browser_profiles.md` in the personal credentials repo.

**Web apps.** Sync lists a profile's web apps but does not install them on
this Mac: in each profile open `chrome://apps`, right-click each app,
**Install**. For an app more than one profile uses, in each further profile
open `chrome://apps`, right-click the app, **Create shortcuts...**, then fully
quit the app and relaunch it from the Dock, which gives it a profile switcher.

### 12. Make the keys its contexts name for their own repos

A context whose repos do not use the machine's default key names the key they
use as `ssh_key:` in its `<context>_repos.yaml`. Bootstrap could not clone
those repos, because their keys did not exist yet.

1. List the keys:

   ```bash
   grep -h 'ssh_key: ~' ~/GitHub/*_credentials/*_repos.yaml
   ```

2. Make each one at the path the list shows. Press Enter twice for no
   passphrase:

   ```bash
   ssh-keygen -t rsa -b 4096 -f ~/.ssh/<key name>
   cat ~/.ssh/<key name>.pub
   ```

3. Register each public key with that context's git host, in the browser
   profile of that context from step 11:
   - GitHub: profile picture → Settings → SSH and GPG keys → New SSH key. If
     the organization signs in through single sign-on, then click **Configure
     SSO** beside the new key and authorize it for the organization.
   - Bitbucket: the gear → Personal Bitbucket settings → SSH keys → Add key.
   - Any other host has the same setting under the account's SSH keys.
4. Test each one. The host greets the account by name:

   ```bash
   ssh -i ~/.ssh/<key name> -o IdentitiesOnly=yes -T git@github.com
   ssh -i ~/.ssh/<key name> -o IdentitiesOnly=yes -T git@bitbucket.org
   ```

5. Clone those contexts' repos and deploy what rides on them:

   ```bash
   gitpullall
   ```

### 13. Tailscale

Open Tailscale and sign in. A Mac whose inventory record has a
`tailscale.advertise_routes` list becomes a subnet router on its next
`gitpullall`; approving the route is in
[setup_tailscale.md](./setup_tailscale.md).

### 14. Apps a package list cannot install

Sign in to the App Store, then install what
[mac_apps_non_brew.md](../app_lists/mac_apps_non_brew.md) lists: the Logitech
installers and the App Store apps. In Logi Options+, set the mouse's scroll
wheel direction to **Standard**.

### 15. Accounts and Full Disk Access

System Settings → Internet Accounts: add each account the contexts'
`<context>_macaccounts.yaml` files list, with **Mail** and **Calendars** on.
Open Mail, Calendar and Messages once so each syncs its local copy.

System Settings → Privacy & Security → **Full Disk Access**: turn on Terminal,
Visual Studio Code, T3 Code and Claude. An app is listed after its first
launch; add one that is missing with +, and restart an app after granting it.

Import the **Add Reminder** shortcut, which the local MCP server adds
reminders through:

```bash
cd ~/GitHub/dotfiles && uv run python src/shortcuts_export.py --sign application_configs/shortcuts/add_reminder.plist ~/Downloads/Add\ Reminder.shortcut
```

Double-click the file and choose Add Shortcut. Keep the name exactly
`Add Reminder`. What each permission is for: [setup_mac_mcp.md](./setup_mac_mcp.md).

### 16. T3 Code and Claude

On the Mac that keeps the T3 settings record, the saved settings are already
in `~/.t3/userdata/`: bootstrap's deploy put them there before it installed
T3. Open T3 and they are in effect.

On any other Mac T3 starts from its defaults. To start from the saved setup
there, open T3 once so it creates `~/.t3/userdata/`, quit it, copy the saved
settings in, and open it again:

```bash
cp ~/GitHub/personal_credentials/t3code/{settings,client-settings,keybindings}.json ~/.t3/userdata/
```

Leave telemetry on in the Claude settings: `DISABLE_TELEMETRY=1` silently
disables `/remote-control`, which is how the mobile app reaches a session.

Signing in, providers and GitHub:
[setup_t3_code.md](./setup_t3_code.md), "New-Mac setup checklist".

If `gitpullall --check` lists a saved copy as `UNSEEDED`, the app ran on this
Mac before its saved copy was there, so the deploy touches neither. Quit the
app and put the saved copy in place, naming the entry the check printed:

```bash
cd ~/GitHub/dotfiles && uv run python src/deploy_configs.py --seed <name>
```

### 17. System settings

**Displays**: the size one step short of More Space, the second option from
that end.

**Desktop & Dock**:

- Automatically hide and show the Dock: off.
- Minimize windows into application icon: on.
- Prefer tabs when opening documents: Always (optional).
- Show suggested and recent apps in Dock: off.
- Desktop & Stage Manager, the Show Desktop setting: Only in Stage Manager.
- Mission Control: Automatically rearrange Spaces based on most recent use
  off, Group windows by application on, Displays have separate Spaces off.

**Dock order**, left to right:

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
- Epic Games (if installed)
- Activity Monitor
- Xcode Beta (if installed)
- Device Hub (if installed)
- Stream Deck

The Downloads stack and Trash sit past the divider at the end of the Dock.

**Menu Bar**: turn off the items you do not need. Battery → Show Percentage
on. Weather on, then click it in the menu bar and choose Open Weather to pick
the city.

**Trackpad**, when the Mac has one: Trackpad → Point & Click → Tap to click
on. Accessibility → Pointer Control → Trackpad Options → Use trackpad for
dragging on, with the dragging style you prefer.

**Finder** → Settings:

- General: New Finder windows show the home folder; Open folders in tabs
  instead of new windows off.
- Tags: uncheck all.
- Advanced: Show all filename extensions on; Keep folders on top in windows
  when sorting by name on; When performing a search: Search the Current
  Folder.

Finder → View → Show Path Bar, and Show Status Bar. Hidden files always
visible:

```bash
defaults write com.apple.finder AppleShowAllFiles -bool true && killall Finder
```

### 18. Screen sharing

A desktop only. A portable Mac keeps Remote Management and Screen Sharing off
and carries `"vnc_server": false` in the inventory.

System Settings → General → Sharing → **Remote Management**: turn it on, then
click the ⓘ beside it and set:

- **Always show Remote Management status in menu bar**: on.
- **Anyone may request permission to control screen**: off.
- **VNC viewers may control screen with password**: on, then set the password.
  It is machine-local and in no repo.
- **Allow access for**: **Only these users**, with your own account in the
  list. Add it with +. This list takes users only: it does not offer the
  Administrators group that Remote Login's list has.
- **Options...**: tick every box.

A Mac on the hosts list of the stay-unlocked manifest entry gets its daemon
from the next `gitpullall`, which asks for the sudo password once. It keeps
the Mac unlocked after a Screen Sharing disconnect and puts a viewer holding
only the VNC password straight on the console session.

### 19. Hammerspoon and Maccy

Open Hammerspoon from `/Applications`; it lives in the menu bar. It does not
ask for Accessibility on its own, so turn it on by hand: System Settings →
Privacy & Security → Accessibility → **Hammerspoon** on (add it with + from
`/Applications` when it is not listed). Then click its menu bar icon →
**Reload Config**. The config turns on starting at login itself: menu bar
icon → **Preferences** shows **Launch Hammerspoon at login** ticked after the
reload. Its config and the saved window layouts are already deployed. Layouts are saved per set of displays, so
a Mac on the layouts entry's hosts list with the same monitors as another one
has that one's layouts: `Ctrl+Shift+L` applies them to every desktop.

Open Maccy once so it starts keeping clipboard history. Its default hotkey,
`Cmd+Shift+C`, is taken by a Hammerspoon hotkey; set another in Maccy →
Preferences to open it from the keyboard.

### 20. Stream Deck

When the deck is plugged into this Mac. On the Mac that keeps the record of
the deck's profiles, they are already in place: bootstrap's deploy put them
there before it installed the app. Plug the deck in and the keys are there.
The keys that move windows call Hammerspoon's local server, so they work once
Hammerspoon is running on the same Mac.

### 21. Remote access

For a Mac whose inventory record declares it:
[setup_rustdesk.md](./setup_rustdesk.md), "Host setup", and
[setup_vnc_server.md](./setup_vnc_server.md).

### 22. VS Code

Open this Mac's workspace from Terminal, and each one-context workspace beside
it (`<name>-<context>.code-workspace`) the same way:

```bash
code ~/GitHub/<name>.code-workspace
```

Those files are links into the credentials repos, and the folders inside them
are paths relative to `~/GitHub`. VS Code has to open the link itself. Opened
as the real file inside a credentials repo, every folder in the workspace is
broken. The window title tells which one is open: `<name> (Workspace)` is the
link, `workspace.<name> (Workspace)` is the real file.
Extensions and sign-in: [setup_vscode.md](./setup_vscode.md). Python comes
from uv, which bootstrap installed ([setup_python.md](./setup_python.md)). A
Mac that runs containers: [setup_docker.md](./setup_docker.md).

### 23. Xcode

When this Mac builds for iOS or watchOS and has the internal space:
[setup_xcode_beta.md](./setup_xcode_beta.md).

### 24. Complete its inventory record

```bash
python3 ~/GitHub/dotfiles/src/host_facts.py
```

Copy the hardware facts it prints into the Mac's inventory record, then commit
and push from the credentials repo.

### 25. Check

`gitpullall --check` on this Mac reports nothing to do, and from another
machine its ssh alias connects.

## Only on a Mac short on internal disk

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

### Moving Claude data directory to external drive

Do this only when the internal disk is short on space and an external SSD is
attached; otherwise leave the folder where it is. Quit Claude fully first, then:

```bash
mv ~/Library/Application\ Support/Claude /Volumes/EnvyExtSSD/Claude
ln -s /Volumes/EnvyExtSSD/Claude ~/Library/Application\ Support/Claude
```

## Only on a laptop that stays on the desk

### Lid

On a Mac laptop you don't plan to take with you, keep it from sleeping when
the lid closes, on power or on battery. macOS has no lid action to change: a
closed MacBook sleeps unless it is in clamshell mode (on power with an
external display). The one switch that keeps it up is `disablesleep`, which
turns system sleep off entirely, idle sleep included:

```bash
sudo pmset -a disablesleep 1
pmset -g | grep SleepDisabled   # 1
```

### Thunderbolt dock (Corsair TBT100)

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

## How Hammerspoon is set up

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

## Never sleep

A desk Mac never sleeps and never turns its display off. macOS keeps those
settings in a preferences file named after the machine's hardware id and
rewrites it itself, so no copy of the file is deployed. A `method: system`
manifest entry places a LaunchDaemon instead, which runs
`pmset -a sleep 0 displaysleep 0` at load and at every boot. The entry is
scoped by its `hosts` list to the desk Macs; a portable Mac stays off it.
After a deploy, both of these read 0:

```bash
pmset -g | grep -E ' sleep|displaysleep'
```

## Stay unlocked after a Screen Sharing disconnect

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
