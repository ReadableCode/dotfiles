# Hammerspoon: hotkeys and window layouts

Hammerspoon is the Mac automation tool scripted in Lua that does here what
AutoHotkey does on Windows: hotkeys, window layouts per desktop, and a small
local server other tools call. It is installed from the app lists, its config
is `application_configs/hammerspoon/init.lua`, linked by the manifest entry
`hammerspoon_init` ([repo_deploy_configs.md](./repo_deploy_configs.md)), and
the config turns on starting at login itself. Turning it on for a new Mac is a
step of [setup_mac_workstation.md](./setup_mac_workstation.md); this page is
how it works and how to use it.

## Hotkeys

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

## Window layouts (per desktop)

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

### Assignment and position are separate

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

### Opening what is not open

An entry may carry `"open"`: what Ctrl+Shift+L starts when that entry has no
window. Nothing is opened for an entry without it, so closing an app the file
does not mark keeps it closed.

| `"open"` | What it starts | When |
| --- | --- | --- |
| `true` | The app. | The app is not running. |
| `{ "args": ["--profile-directory=Default"] }` | A new window of the app with those arguments: one browser profile. | No window on any desktop has the entry's title match. |
| `{ "file": "~/GitHub/fuji.code-workspace" }` | The app with that path as its argument, so a link opens as the link and not as the file it points to. | Same, and only on a Mac that has the file. |

Either object may add `"app"`, the name `open -a` knows the app by when it is
not the name in the entry (the entry says `Code`, the app is
`Visual Studio Code`). `{ "app": "Google Calendar" }` on its own opens the app
by that name when it is not running: a Chrome web app is found by the name of
its file in `~/Applications/Chrome Apps.localized/`, which can differ from the
name it runs under. The browser profile folders are the ones
`chrome://version` and `edge://version` show as Profile Path.

The walk that sends windows to their desktops also notes every desktop's
window titles. Back on the starting desktop it opens what is missing, waits
for each window (30 seconds at most), sends the new windows to their desktops
and then positions everything. `hs -c 'return hs.inspect(wl.openPlan())'`
prints what a run would open, judged from the current desktop only, and opens
nothing.

A Chrome web app's window has no title of its own. The text Chrome draws in
its title bar, which ends in the profile name, is the title of the window's
first group, and that is what a match is tested against for such a window. So
one web app with a window per profile is two entries, one per desktop, each
matching its profile: `"match": "Jason (Personal)"` on one and
`"match": "Jason (Acme)"` on the other.

A window is told apart by its title, so a browser profile's entry needs a
title match that names the profile as the browser shows it. Renaming a profile
changes its window titles: an entry still matching the old name finds no
window and opens another one on every run.

Ctrl+Shift+L says so when the layouts name more desktops than the Mac has. A
window whose desktop does not exist is not moved and not positioned.

The layouts are shared by every Mac that sits at the same monitors, so the
opening has to be harmless on each of them:

- An app a Mac does not have: `open` fails, and the entry is dropped instead
  of waited for.
- Each Mac's own workspaces: one entry per Mac, side by side
  (`envy (Workspace)`, `fuji (Workspace)`), each with its own `"file"`. A Mac
  opens only the ones whose file it has, and a title match names one Mac's
  window, so the entries never claim each other's windows.
- A browser profile that is named differently on each Mac, or sits in a
  different folder on each: give its entry no title match and open it by its
  account, `{ "args": ["--profile-email=<the account's address>"] }`. Edge
  takes it; it is a Chromium switch, not tried in Chrome here. It is then
  opened only when the browser is not running at all, and no Mac needs the
  same folder or name for it.
- An entry with no title match is also "every other window of this app". With
  one titled entry on desktop 1 (`"match": "Microsoft Edge - Personal"`) and
  one untitled entry on desktop 3, the personal window goes to desktop 1 and
  every other Edge window to desktop 3, whatever its profile is called.
- A title match that fits nothing on a Mac: the entry opens one window, the
  run reports that no window showed that title, and it is not opened again
  until the config is reloaded.

### Telling one window of an app from another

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

### Getting windows onto the right desktop after a restart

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

### Visual editor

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

### One screen: pulling windows onto one desktop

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

### Enforcing assignments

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

## Switching desktops programmatically

With "Displays have separate Spaces" off, the only reliable way to switch
desktops from Hammerspoon is `hs.eventtap.keyStroke({"ctrl"}, "<n>", 0)`, the
system "Switch to Desktop N" hotkey. ctrl+arrow keystrokes are not honored and
`hs.spaces.gotoSpace` fails with "no display with specified id found" because
the Dock's Mission Control AX element is empty on this macOS. The `hs.spaces`
read APIs work. AX cannot see windows on inactive spaces, so each desktop must
be visible when its layout is applied; that is why init.lua walks desktops
with ctrl+N. Hammerspoon has `hs.ipc` on and a `wl` global, so the running
instance can be read from a shell (`hs -c "return wl.displaySet()"`); reload
with `killall Hammerspoon && open -g -a Hammerspoon`. Start a layout run from
a shell with `curl -s http://localhost:21212/applyLayouts`, which answers and
then runs. `hs -c "wl.applyAll()"` runs it inside the `hs` call instead, which
fills the console with "already recursing" warnings until the run's own log
lines are gone. From a script or an agent
close stdin (`hs -c "..." </dev/null`) or feed the code on stdin
(`hs -s <<'EOF'`): when stdin is a pipe the client runs the `-c` command and
then keeps reading the pipe for more code until it closes, so an inherited
pipe that never closes looks like a hang while the command has already run.
Stream Deck's Website action
drops custom URL schemes; its "GET request in background" mode is what reaches
the loopback trigger server.

## Moving a window to another desktop

`hs.spaces.moveWindowToSpace` returns true and does nothing on this macOS, so
init.lua drags the window by its header while pressing ctrl+N. The grab point
is read from the window's accessibility tree each time: the widest strip of the
top 44px with no control in it, because a press on a control (Slack's search
box) focuses the control and the window stays put, and apps move their
controls between releases, so a fixed grab point stops working. A
control-free point is not always draggable either: Teams marks only part of
its header as the window's drag region, so each candidate (the gaps, the fixed
spots, then every 60px across) is first tested with a small drag in place, and
only a point that lifts the window is used for the move. A test press that
does not lift the window is followed by Escape, sent to that app: a press that
lands in Slack's header search opens its command palette over the whole title
strip, and nothing on the strip drags until it is closed. Before pressing
it checks what is under the cursor and skips a point that belongs to another
window, since a stranded window can share its rectangle with the one that
belongs there. The console line per attempt names the point and what it
landed on, e.g. `drag Slack -> desktop 2 at gap 739-919 (x+829, on Slack
AXToolbar History Navigation): ok`; `wl.grabPoints(win)` prints the candidates
without dragging.
