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
6. Run `gitpullall` on the machine that draws the deployment map and read the
   new machine's column in `generated/deploy_map.txt`: it lists what the new Mac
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

Reserve the address the Mac has now, so it keeps it. The router asks for two
values, which the Mac prints (`en0` is the first network port; use `en1` when
that one is not the connection in use):

```bash
ipconfig getifaddr en0                     # the address it has now
ifconfig en0 | awk '/ether/ {print $2}'    # that port's hardware (MAC) address
```

In the router's app or admin page, open the DHCP reservations (also called
static leases or reserved addresses) and add one with that hardware address
and that address. Then, on the set-up machine, put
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

- **GitHub**, from the set-up machine, whose browser is already signed in
  (this Mac has no browser or password manager yet). Print the key there with
  `ssh <user>@<name>.local cat .ssh/id_rsa.pub`, then in its browser: profile
  picture → Settings → SSH and GPG keys → New SSH key, paste it.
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

Bootstrap cloned dotfiles over https, which cannot push. Point it at ssh,
which the key registered with GitHub allows:

```bash
git -C ~/GitHub/dotfiles remote set-url origin git@github.com:ReadableCode/dotfiles.git
git -C ~/GitHub/dotfiles fetch
```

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
   machines. A profile in the wrong folder is moved with Chrome fully quit.
   With `Profile 3` as the folder it has and `Profile 2` as the one it should
   have (for Edge the folder is `Microsoft Edge` and the path in the script
   is `/Microsoft Edge/`):

   ```bash
   cd ~/Library/Application\ Support/Google/Chrome
   cp -p "Local State" "Local State.before-folder-rename"
   mv "Profile 3" "Profile 2"
   python3 - "Profile 3" "Profile 2" <<'PY'
   import json, sys
   old, new = sys.argv[1], sys.argv[2]
   def fix(o):
       if isinstance(o, dict):
           return {(new if k == old else k): fix(v) for k, v in o.items()}
       if isinstance(o, list):
           return [fix(v) for v in o]
       if isinstance(o, str):
           return new if o == old else o.replace("/Chrome/%s/" % old, "/Chrome/%s/" % new)
       return o
   for path in ("Local State", new + "/Preferences"):
       json.dump(fix(json.load(open(path))), open(path, "w"), separators=(",", ":"))
   PY
   ```

   The browser signs a profile out when its folder is renamed. Open the
   profile, sign in with the same account, and at **Do you want to create a
   new profile for work?** choose **No, continue to work in this profile**,
   then turn sync on again.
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

Which account goes in which browser, under which name and folder, is in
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
`tailscale.advertise_routes` list advertises those routes on its next
`gitpullall`. A route is unused until it is approved, once per machine:

1. Open the Tailscale admin console, <https://login.tailscale.com/admin/machines>.
2. On this Mac's row: the three-dot menu → **Edit route settings** → tick the
   subnet → **Save**.
3. Same menu → **Disable key expiry**, so the router does not drop off the
   tailnet when its key ages out.

How subnet routers and name resolution work:
[setup_tailscale.md](./setup_tailscale.md).

### 14. Apps a package list cannot install

Sign in to the App Store, then install the apps no package list carries
([mac_apps_non_brew.md](../app_lists/mac_apps_non_brew.md) is the list):

- **Logi Options+**: download the installer from
  <https://www.logitech.com/software/logi-options-plus.html> and run it. Then
  set the mouse's scroll wheel direction to **Standard** in it.
- **Logitech G HUB**: download the installer from
  <https://www.logitechg.com/innovation/g-hub.html> and run it.
- **GLKVM**: the `.dmg` from the vendor's download page; open it and drag the
  app to Applications.
- **WireGuard**: App Store → search for it → **Get**.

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

Turn on **Text Message Forwarding** for this Mac, on the iPhone: Settings →
Apps → Messages → Text Message Forwarding. Without it the Mac sends iMessage,
but SMS and RCS to Android users fail with "Not Delivered". If the Mac is not
in that list, Messages → Settings → iMessage on the Mac does not have the
phone number ticked under "You can be reached for messages at".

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

Sign in:

1. Claude: run `claude auth login` in Terminal and finish in the browser.
2. T3 Code: Settings (bottom left) → **Providers** lists Claude. If that row
   complains, the fix is `claude auth login` again, not anything in the app.
3. Settings → **Source Control** shows GitHub "Authenticated as" the personal
   account; click rescan if it does not.
4. Sign the app in to the T3 account. The environments linked to the account
   appear on their own; none is re-created per machine.

First-launch quirks, the settings themselves and the checks for a remote
environment: [setup_t3_code.md](./setup_t3_code.md), "New-Mac setup
checklist".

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

**Lock Screen**:

- Start Screen Saver when inactive: Never. A desk Mac that never sleeps still
  starts the screen saver on its own timer, and the password is asked for as
  soon as it starts, so the Mac is locked when you come back to it.

**Desktops**: a new Mac has one desktop and no shortcuts to switch between
them. The saved window layouts name desktops by number, and the hotkey that
applies them switches desktops with `Ctrl+1`, `Ctrl+2` and so on, so both have
to exist before it can place anything beyond the first desktop.

1. Open Mission Control (`Ctrl+Up`, or the Mission Control key) and click
   **+** at the right end of the desktop strip until there are as many
   desktops as the layouts use: three on the desk monitors.
2. System Settings → Keyboard → **Keyboard Shortcuts…** → **Mission Control**
   → open the **Mission Control** group → tick **Switch to Desktop 1**, **2**
   and **3**. They are listed only once those desktops exist. When one is
   missing from the list, quit System Settings and open it again: it lists
   the desktops that existed when it started.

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

### 19. Hammerspoon, Maccy and DockDoor

Open Hammerspoon from `/Applications`; it lives in the menu bar. It does not
ask for Accessibility on its own, so turn it on by hand: System Settings →
Privacy & Security → Accessibility → **Hammerspoon** on (add it with + from
`/Applications` when it is not listed). Then click its menu bar icon →
**Reload Config**. The config turns on starting at login itself: menu bar
icon → **Preferences** shows **Launch Hammerspoon at login** ticked after the
reload. Its config and the saved window layouts are already deployed. Layouts are saved per set of displays, so
a Mac on the layouts entry's hosts list with the same monitors as another one
has that one's layouts: `Ctrl+Shift+L` applies them to every desktop, and
first opens the apps and browser profiles the layouts file marks to be opened
that have no window. It needs the desktops and their switch shortcuts from the
system settings step.
The hotkeys, the window layout editor and how layouts work:
[howto_hammerspoon.md](./howto_hammerspoon.md).

Open Maccy from `/Applications`; it lives in the menu bar and starts keeping
clipboard history. Then:

1. Menu bar icon → **Preferences…** → **General** → tick **Launch at login**.
   Without it Maccy is not running after a restart.
2. System Settings → Notifications → **Maccy** → **Allow notifications** off.
   Left on, it posts a notification for every copy.
3. In the same **General** tab, under **Behavior**, tick **Paste
   automatically**, and set **Search** to **Fuzzy**.
4. Its default hotkey, `Cmd+Shift+C`, is taken by a Hammerspoon hotkey; set
   another at **Open** in that tab to open it from the keyboard.

Open DockDoor from `/Applications` and grant what it asks for: Accessibility
and Screen Recording, both under System Settings → Privacy & Security. Then
load the saved settings:

1. DockDoor's Settings → **General** → **Backup & Restore** → **Import
   Settings**.
2. Choose `~/GitHub/personal_credentials/dockdoor/settings.json`. DockDoor
   replaces its settings with the file's and restarts.
3. The file pins the window switcher to a display by the id it has on the Mac
   that exported it. If the switcher shows on the wrong screen, choose the
   screen again in DockDoor's window switcher settings.

That file is DockDoor's own export, kept in git. After changing a DockDoor
setting that should last, on the Mac that keeps the records: **Export
Settings** in the same place, save it over that file, then commit and push it
from the credentials repo.

### 20. Stream Deck

When the deck is plugged into this Mac. On the Mac that keeps the record of
the deck's profiles, they are already in place: bootstrap's deploy put them
there before it installed the app. Plug the deck in and the keys are there.
The keys that move windows call Hammerspoon's local server, so they work once
Hammerspoon is running on the same Mac.

On any other Mac the profiles are copied in by hand, with the app quit from
its menu bar icon. The first line moves the app's own folder aside and is only
for a Mac where the app has already run:

```bash
mv ~/Library/Application\ Support/com.elgato.StreamDeck/ProfilesV3 ~/Library/Application\ Support/com.elgato.StreamDeck/ProfilesV3.default
mkdir -p ~/Library/Application\ Support/com.elgato.StreamDeck
cp -R ~/GitHub/personal_credentials/streamdeck/ProfilesV3 ~/Library/Application\ Support/com.elgato.StreamDeck/
```

A key shows a question mark when its plugin is not installed. The profiles
hold each key's settings but not the plugins, and the Marketplace installs a
plugin only for a signed-in Elgato account:

1. In the Stream Deck app, open the Marketplace (the button at the top right
   of its window) and sign in with the Elgato account when it asks.
2. Search for each of these by name and get it. Each one downloads as a
   `.streamDeckPlugin` file into `~/Downloads`:
   - System Usage
   - Weather
   - Teams Control
   - Meeting Controls for Stream Deck
   - Home Assistant
3. Open each downloaded file (double-click it, or all of them from a
   terminal) and click **Install** when the Stream Deck app asks:

   ```bash
   cd ~/Downloads
   for f in *.streamDeckPlugin; do open "$f"; sleep 5; done
   ```

   Each plugin's keys fill in as it installs. Quit the app from its menu bar
   icon and open it again if a key still shows a question mark. Once they are
   all installed, delete the downloads: `rm ~/Downloads/*.streamDeckPlugin`.
4. If the Home Assistant keys stay blank, select one and enter the server
   address and a long-lived access token in its settings.

### 21. Remote access

RustDesk is how the phone reaches this Mac's screen, by its address and with
no relay server in the path. It is for a Mac whose inventory record has a
`rustdesk` block; a portable Mac has none and is a client only.

1. Open RustDesk once, so it writes its config. It is installed from the app
   lists.
2. Install its service from the app, approving it with the account password.
   Without the service the Mac answers only while the app is open. It is
   installed when this prints a path:
   `ls /Library/LaunchDaemons/com.carriez.RustDesk_service.plist`.
3. Run `gitpullall`, which sets the direct-connection options from the
   inventory record, then quit and reopen RustDesk so it reads them.
4. Open its settings: the three-dot button right of the "ID" label at the top
   left. On the Security tab click **Unlock Security Settings**, then set each
   of these:

   | Setting | Set it to |
   | --- | --- |
   | Accept sessions via | password |
   | Password type | permanent password only |
   | Enable remote restart | on |
   | Enable terminal | on |
   | Enable TCP tunneling | on |
   | Enable recording session | on |
   | Enable remote configuration modification | off |
   | Clipboard (on the Permissions card) | on |

   Then set the permanent password. It is machine-local and in no repo.
5. Grant macOS permissions: System Settings → Privacy & Security → **Screen
   Recording**, **Accessibility** and **Input Monitoring** → RustDesk on. The
   first connection prompts for any that are missing.
6. Check from another machine that it answers:

   ```bash
   nc -z -G 3 <this Mac's address> 21118
   ```

Why each setting, how to connect from the phone and what RustDesk does not
cover: [setup_rustdesk.md](./setup_rustdesk.md). This Mac's own screen is
shared in step 18; the `vnc<host>` aliases that open other machines' screens
are in [setup_vnc_server.md](./setup_vnc_server.md).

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

Its settings are already deployed. What is left is by hand:

- Extensions: `Cmd+Shift+X`, search for each one, **Install**. The list is in
  [setup_vscode.md](./setup_vscode.md).
- GitHub: the Accounts icon at the bottom left → **Sign in with GitHub**, and
  finish in the browser.
- Python needs nothing here: it comes from uv, which bootstrap installed
  ([setup_python.md](./setup_python.md)).
- Containers are not part of this setup. A Mac that needs them follows
  [setup_docker.md](./setup_docker.md).

### 23. Xcode

When this Mac builds for iOS or watchOS and has about 30 GB of internal disk
free. No app list installs Xcode: Apple allows it only as a download behind an
Apple ID.

1. Find this Mac's macOS version and whether it is a beta:

   ```bash
   sw_vers
   ```

   A `BuildVersion` that ends in a lowercase letter is a beta.
2. Open <https://developer.apple.com/download/all/?q=xcode>, signed in with the
   Apple ID, and pick the entry named exactly **Xcode** plus that version:
   - a release macOS: the one with the same number and no "beta" in its name
     (macOS 27.2: **Xcode 27.2**);
   - a beta macOS: the newest beta of the same number (macOS 27.3 beta:
     **Xcode 27.3 beta 2**).

   The page also lists **Command Line Tools**, **Additional Tools for Xcode**
   and **Icon Composer** for each version. None of those is Xcode. Click
   **View Details** on the right entry and download its `.xip` into
   `~/Downloads`, the Apple silicon one when it offers two.
3. Expand it, put it in `/Applications` and delete the archive. Expanding
   takes a while and shows no progress. A release expands as `Xcode.app` and a
   beta as `Xcode-beta.app`, which is what `$app` holds below:

   ```bash
   cd ~/Downloads
   xip --expand Xcode_*.xip
   app=$(ls -d Xcode*.app)
   mv "$app" /Applications/
   rm Xcode_*.xip
   ```

4. Point the toolchain at it, accept the license and install its components,
   in the same terminal:

   ```bash
   sudo xcode-select -s "/Applications/$app/Contents/Developer"
   sudo xcodebuild -license accept
   sudo xcodebuild -runFirstLaunch
   xcodebuild -version
   ```

   The last line printing a version means the app is complete and selected.
5. Download the simulator runtimes for iPhone, iPad and Apple Watch, then
   check that an iOS and a watchOS runtime are listed:

   ```bash
   xcodebuild -downloadPlatform iOS
   xcodebuild -downloadPlatform watchOS
   xcrun simctl list runtimes
   ```

6. Open it (`open "/Applications/$app"`). The first launch asks two things:
   at **Import Settings** choose **Skip**, and at **Components** choose
   **Download & Install**, which confirms what the step before installed.

The external-SSD layout, the first project and keeping runtimes pruned:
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

Symptom: the built-in screen flashes, and only while docked. On Apple power
or battery that video path is never up, so the screen is steady.

Check: `system_profiler SPDisplaysDataType` shows a "DP2HDMI" display with
Mirror: On next to Color LCD. Power delivery and hotplug are not the cause:
the dock attach is the only display reconfiguration in `pmset -g log`.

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

Reading the unified log from a script: inside a non-interactive zsh a bare
`log` is the zsh builtin and returns nothing. Use `/usr/bin/log show`.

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
