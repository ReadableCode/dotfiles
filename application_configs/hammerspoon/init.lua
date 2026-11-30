-- Hammerspoon config — equivalent of sheets.ahk
-- Mac equivalent of AutoHotkey

-- Command-line access: enables the `hs` CLI (brew's hammerspoon ships it) so
-- config can be probed from a shell: `hs -c "return wl.displaySet()"`. From a
-- script close stdin (`</dev/null`) or use `hs -s <<'EOF'`: with stdin a pipe
-- the client runs -c and then reads the pipe for more code until it closes.
-- Start a layout run with `curl -s http://localhost:21212/applyLayouts`, not
-- `hs -c "wl.applyAll()"`: run inside the hs call, it fills the console with
-- "already recursing" warnings until the run's own log lines are gone.
require("hs.ipc")

-- Start at login. Set here and not only in Preferences, so a new Mac has it
-- from the first time this config loads.
hs.autoLaunch(true)

----------Hotkey Reference----------
-- Update this table whenever you add or remove a binding
local hotkeyRef = {
    {"Cmd+Shift+C",   "Open selected ID as Google Sheet"},
    {"Cmd+Shift+F",   "Open selected ID as Google Drive folder"},
    {"Cmd+Shift+V",   "Paste as plain text (strips formatting)"},
    {"Ctrl+Shift+T",  "Open front Finder window in Terminal"},
    {"Ctrl+Shift+L",  "Apply saved layouts to every desktop in sequence"},
    -- {"Ctrl+Shift+A",  "Apply saved layout to THIS desktop only"},
    -- {"Ctrl+Shift+S",  "Recapture ALL windows on this desktop"},
    -- {"Ctrl+Shift+W",  "Recapture only the focused app's window(s)"},
    -- {"Ctrl+Shift+E",  "Open the visual layout editor in a browser"},
    -- {"Ctrl+Shift+P",  "Enforce every app's desktop assignment"},
    -- {"Ctrl+Shift+G",  "Send visible windows to the desktop they belong on"},
    {"Ctrl+Shift+H",  "Show this hotkey cheatsheet"},
}

hs.hotkey.bind({"ctrl", "shift"}, "h", function()
    local lines = {}
    for _, entry in ipairs(hotkeyRef) do
        table.insert(lines, string.format("%-22s  %s", entry[1], entry[2]))
    end
    hs.alert.show(table.concat(lines, "\n"), 5)
end)

----------Go To Selected Sheet ID----------
-- Cmd+Shift+C: copy selection, open as Google Sheet. Cmd because it is a
-- modified copy, the Mac form of the AutoHotkey Ctrl+Shift+C.
hs.hotkey.bind({"cmd", "shift"}, "c", function()
    hs.eventtap.keyStroke({"cmd"}, "c", 200000)
    hs.timer.doAfter(0.15, function()
        local id = hs.pasteboard.getContents()
        if id and id ~= "" then
            hs.urlevent.openURL("https://docs.google.com/spreadsheets/d/" .. id:gsub("%s+", ""))
        end
    end)
end)

----------Go To Selected GDrive Folder ID----------
-- Cmd+Shift+F: copy selection, open as Google Drive folder
hs.hotkey.bind({"cmd", "shift"}, "f", function()
    hs.eventtap.keyStroke({"cmd"}, "c", 200000)
    hs.timer.doAfter(0.15, function()
        local id = hs.pasteboard.getContents()
        if id and id ~= "" then
            hs.urlevent.openURL("https://drive.google.com/drive/folders/" .. id:gsub("%s+", ""))
        end
    end)
end)

----------Paste as Plain Text----------
-- Cmd+Shift+V: strip formatting from clipboard then paste
hs.hotkey.bind({"cmd", "shift"}, "v", function()
    local txt = hs.pasteboard.getContents()
    if txt then
        hs.pasteboard.setContents(txt)
        hs.timer.doAfter(0.05, function()
            hs.eventtap.keyStroke({"cmd"}, "v")
        end)
    end
end)

----------Open Finder Folder in Terminal----------
-- Ctrl+Shift+T: open front Finder window's path in a new Terminal window
hs.hotkey.bind({"ctrl", "shift"}, "t", function()
    local ok, path = hs.osascript.applescript([[
        tell application "Finder"
            POSIX path of ((target of front window) as alias)
        end tell
    ]])
    if not ok or not path then return end
    local safePath = path:gsub("'", "'\\''")
    hs.application.open("Terminal")
    hs.timer.doAfter(0.5, function()
        hs.osascript.applescript(string.format([[
            tell application "Terminal"
                activate
                do script "cd '%s'"
            end tell
        ]], safePath))
    end)
end)

----------Window Layouts (per-space, KVM monitor-shuffle fix)----------
-- Problem: switching the KVM re-enumerates displays, so macOS dumps every
-- window onto one screen. Display IDs/UUIDs are NOT stable across the switch,
-- so we anchor layouts on screen ORIENTATION (portrait vs landscape) instead.
-- One monitor is vertical, so "the portrait screen" is unambiguous and survives
-- the KVM flip.
--
-- Spaces: Mission Control space IDs aren't stable across logins, so layouts are
-- stored PER SPACE under its POSITION number (desktop 1 -> "1"). The position is
-- detected automatically; you are only asked if detection fails.
--
-- Layouts live in `window_layouts.json` (NOT in this file). Because init.lua is
-- symlinked into ~/.hammerspoon from the dotfiles repo, we follow that symlink
-- and read/write the JSON next to the real init.lua. That path is itself a
-- symlink deployed from the private credentials repo (window titles carry real
-- hostnames and client Chrome profile names, so the data cannot live in this
-- public repo); reads and editor saves both go through it, so changes land in
-- the credentials repo to be committed there.
--
-- Display sets: a position is only true for the monitors it was made on, so
-- the file holds one layout per DISPLAY SET, named after the screens attached
-- (sorted, " + " between them: "LS32A70 + LS32D70xE", "Built-in Retina
-- Display"). Screen names survive the KVM flip where IDs do not. When the
-- screens attached now have no saved set, nothing is moved or resized - a
-- laptop on its own display keeps its window positions until you snapshot a
-- layout for it, which starts that display set's own entry.
--
-- Which desktop a window lives on does not depend on the screens, so that half
-- applies on every display set: "assign" sits at the top of the file, and a
-- window's desktop is read from the entries of every display set. A laptop on
-- its own display still gets its windows sorted onto their desktops, its All
-- Desktops apps re-pinned, and the Ctrl+Shift+L desktop walk.
--
-- File shape:
--   { "assign": { "Mail": "all", "Microsoft Edge": 3 },
--     "pull": { "desktop": 1, "windows": [ {app, from, screen, unit}, ... ] },
--     "displays": {
--       "<display set>": {
--         "all":    [ {app, screen, unit{x,y,w,h}}, ... ],
--         "1": [...], "2": [...], "3": [...] } } }
--
-- "pull" is optional: the windows /pull brings onto one desktop (see "Pull
-- onto one desktop").
--
-- "all" is the shared layout. An app assigned to All Desktops has ONE window
-- that shows up everywhere, so it cannot be in two places at once and a
-- per-desktop rect for it is a lie waiting to drift. Those windows live in
-- "all" and get applied on every desktop. Numeric keys hold the windows that
-- really are specific to one desktop.
--
-- WHICH DESKTOP and WHERE ON IT are separate questions, so they are separate
-- config:
--
--   "assign"  which desktop an app's windows belong on - "all" for every
--             desktop, or a desktop number. This is the macOS Dock setting
--             (Options > Assign To), which this config enforces. Optional.
--   rectangle where the window sits, in "all" or under a desktop number.
--             Also optional.
--
-- An entry may carry "match": a substring of the window title. That is what
-- tells one VS Code window from another, since the Dock's assignment is
-- per-APP and VS Code wants a different window on each desktop. Titles change
-- as you switch files, so match the stable tail - "envy (Workspace)".
--
-- An entry may also omit "unit" entirely. That says "this window belongs on
-- this desktop, don't manage where it sits" - the per-window version of an
-- assignment, and the only way to say it for an app whose windows want
-- different desktops (Chrome, one profile per desktop).
--
-- An entry may carry "open": what Ctrl+Shift+L starts when the entry has no
-- window. Nothing is opened for an entry without it.
--   "open": true                    the app, when it is not running
--   "open": { "args": ["--profile-directory=Default"] }
--                                   a new window of the app with these
--                                   arguments: one browser profile
--   "open": { "file": "~/GitHub/fuji.code-workspace" }
--                                   the app with this path as its argument,
--                                   a link left as the link; skipped on a
--                                   Mac that has no such file
-- Either object may add "app", the name `open -a` knows the app by when that
-- is not the name in the entry ("Code" is "Visual Studio Code"), and
-- { "app": ... } alone opens the app by that name when it is not running: a
-- Chrome web app is found by the name of its app file, not the one it runs
-- under. An entry with a match whose "open" has args or a file is opened
-- when no window on any desktop carries that title. Every other entry is
-- opened only when its app is not running at all.
--
-- Either can exist without the other. "Microsoft Edge": 3 with no rectangle is
-- "keep Edge on desktop 3, I don't care where"; VS Code has a rectangle on all
-- three desktops and no assignment, because it is three separate windows.
--
-- An app with neither is simply not managed: apply never touches it, and
-- un-configuring an app means dropping it from both.
--
-- Three ways to drive it:
--   Hotkeys     Ctrl+Shift+L applies every desktop; the rest sit commented
--               out under Bindings.
--   Editor      http://localhost:21212/editor, drag-and-drop in the browser.
--   HTTP        http://localhost:21212/... (Stream Deck keys, shell, whatever).
wl = {}  -- global so hs -c / the console can reach it

hs.window.animationDuration = 0

-- hs.timer.doAfter, holding the timer until it fires. A timer nothing refers
-- to can be garbage-collected before it fires, and the desktop walks are
-- chains of them: one collected mid-chain stopped a Ctrl+Shift+L after its
-- third window with no error. Every wl timer goes through here.
local pendingTimers = {}
function wl.after(sec, fn)
    local t
    t = hs.timer.doAfter(sec, function()
        pendingTimers[t] = nil
        fn()
    end)
    pendingTimers[t] = true
    return t
end

wl.PORT = 21212

----------Storage----------

-- Directory of the REAL init.lua (follows the ~/.hammerspoon symlink into the
-- dotfiles repo), so the JSON and the editor HTML land somewhere committable.
function wl.dir()
    if wl._dir then return wl._dir end
    local dir = hs.configdir .. "/"
    local target = hs.execute("readlink '" .. hs.configdir .. "/init.lua' 2>/dev/null")
    target = (target or ""):gsub("%s+$", "")
    if target ~= "" then
        dir = target:match("^(.*/)") or dir
    end
    wl._dir = dir
    return dir
end

function wl.file() return wl.dir() .. "window_layouts.json" end

-- The display set attached right now: every screen's name, sorted.
function wl.displaySet()
    local names = {}
    for _, s in ipairs(hs.screen.allScreens()) do names[#names + 1] = s:name() or "unknown" end
    table.sort(names)
    return table.concat(names, " + ")
end

-- The whole file: the assignments and every display set.
local function loadFile()
    if hs.fs.attributes(wl.file()) then
        local data = hs.json.read(wl.file())
        if type(data) == "table" then
            if type(data.displays) ~= "table" then data.displays = {} end
            if type(data.assign) ~= "table" then data.assign = {} end
            return data
        end
    end
    return { assign = {}, displays = {} }
end

-- The layout for the attached display set ({} when it has none), with the
-- file's assignments under "assign". Everything below reads and writes through
-- this pair, so it only ever sees one set.
function wl.loadAll()
    local file = loadFile()
    local set = file.displays[wl.displaySet()]
    set = type(set) == "table" and set or {}
    set.assign = file.assign
    return set
end

-- What decides which desktop a window belongs on: the assignments, and the
-- per-desktop entries of EVERY display set, since a window's desktop does not
-- change with the screens. Positions are not read from this.
function wl.desktopRules()
    local file = loadFile()
    local rules = { assign = file.assign }
    for _, set in pairs(file.displays) do
        for k, list in pairs(type(set) == "table" and set or {}) do
            if tostring(k):match("^%d+$") and type(list) == "table" then
                rules[tostring(k)] = rules[tostring(k)] or {}
                for _, item in ipairs(list) do table.insert(rules[tostring(k)], item) end
            end
        end
    end
    return rules
end

function wl.hasLayout()
    return type(loadFile().displays[wl.displaySet()]) == "table"
end

-- Gate for everything that moves or resizes windows: true when this display
-- set has a layout, otherwise says so (unless quiet) and returns false.
function wl.layoutHere(quiet)
    if wl.hasLayout() then return true end
    wl.log("no layout for display set %s, leaving positions alone", wl.displaySet())
    if not quiet then hs.alert.show("No window layout for " .. wl.displaySet()) end
    return false
end

-- Hand-rolled encoder instead of hs.json.write. Lua tables have no key order, so
-- hs.json would shuffle {x,y,w,h} on every write and every save would show up as
-- a whole-file diff. Emitting a fixed key order keeps the committed JSON stable:
-- a save that changed one window shows one window's worth of diff.
local function num(n)
    local r = math.floor(n * 1000 + 0.5) / 1000
    if r == math.floor(r) then return string.format("%d", r) end
    return (string.format("%.3f", r):gsub("0+$", ""))
end

-- hs.json.encode only accepts tables, so quote strings by hand. App names are
-- plain ("T3 Code (Alpha)", "Outlook (PWA)"), but escape properly anyway.
local function str(s)
    s = tostring(s or "")
    s = s:gsub('[\\"]', '\\%0'):gsub('\n', '\\n'):gsub('\r', '\\r'):gsub('\t', '\\t')
    s = s:gsub('%c', function(c) return string.format('\\u%04x', c:byte()) end)
    return '"' .. s .. '"'
end

-- An entry's "open" on one line: true, or an object with app, args and file in
-- that order. Anything else is not written.
local function encodeOpen(open)
    if open == true then return "true" end
    if type(open) ~= "table" then return nil end
    local parts = {}
    if type(open.app) == "string" and open.app ~= "" then
        parts[#parts + 1] = '"app": ' .. str(open.app)
    end
    if type(open.args) == "table" and #open.args > 0 then
        local args = {}
        for _, a in ipairs(open.args) do args[#args + 1] = str(a) end
        parts[#parts + 1] = '"args": [' .. table.concat(args, ", ") .. "]"
    end
    if type(open.file) == "string" and open.file ~= "" then
        parts[#parts + 1] = '"file": ' .. str(open.file)
    end
    if #parts == 0 then return nil end
    return "{ " .. table.concat(parts, ", ") .. " }"
end

local function encodeLayout(list)
    local rows = {}
    for _, item in ipairs(list or {}) do
        local u = item.unit or {}
        local match = ""
        if item.match and item.match ~= "" then
            match = string.format('\n      "match": %s,', str(item.match))
        end
        if tonumber(item.from) then
            match = match .. string.format('\n      "from": %d,', tonumber(item.from))
        end
        if item.press and item.press ~= "" then
            match = match .. string.format('\n      "press": %s,', str(item.press))
        end
        local open = encodeOpen(item.open)
        if open then
            match = match .. string.format('\n      "open": %s,', open)
        end
        if item.unit then
            rows[#rows + 1] = string.format(
                '    {\n      "app": %s,%s\n      "screen": %s,\n      "unit": { "x": %s, "y": %s, "w": %s, "h": %s }\n    }',
                str(item.app or "?"), match, str(item.screen or "landscape"),
                num(u.x or 0), num(u.y or 0), num(u.w or 1), num(u.h or 1))
        else
            -- no rectangle: the entry exists only to say which desktop this
            -- window belongs on
            rows[#rows + 1] = string.format('    {\n      "app": %s,%s\n      "screen": %s\n    }',
                str(item.app or "?"), match, str(item.screen or "landscape"))
        end
    end
    if #rows == 0 then return "[]" end
    return "[\n" .. table.concat(rows, ",\n") .. "\n  ]"
end

local function encodeAssign(map)
    local keys = {}
    for k, v in pairs(map or {}) do
        if v == "all" or tonumber(v) then keys[#keys + 1] = k end
    end
    table.sort(keys)
    if #keys == 0 then return '  "assign": {}' end
    local rows = {}
    for _, k in ipairs(keys) do
        local v = map[k]
        rows[#rows + 1] = string.format("    %s: %s", str(k),
            v == "all" and '"all"' or string.format("%d", tonumber(v)))
    end
    return '  "assign": {\n' .. table.concat(rows, ",\n") .. "\n  }"
end

-- One display set's layout as a JSON object at the top-level indent.
local function encodeSet(doc)
    local keys = {}
    for k, v in pairs(doc) do
        if tostring(k):match("^%d+$") and type(v) == "table" then keys[#keys + 1] = tostring(k) end
    end
    table.sort(keys, function(a, b) return tonumber(a) < tonumber(b) end)

    local parts = { '  "all": ' .. encodeLayout(doc.all) }
    for _, k in ipairs(keys) do
        parts[#parts + 1] = string.format('  "%s": %s', k, encodeLayout(doc[k]))
    end
    return "{\n" .. table.concat(parts, ",\n") .. "\n}"
end

-- Save the attached display set's layout, keeping every other set as it is.
-- doc.assign goes to the top of the file. A display set with no layout is not
-- started just because an assignment was saved from it.
function wl.saveAll(doc)
    local file = loadFile()
    if doc.assign then file.assign = doc.assign end
    local set = {}
    local hasContent = type(doc.all) == "table" and #doc.all > 0
    for k, v in pairs(doc) do
        if k ~= "assign" then set[k] = v end
        if tostring(k):match("^%d+$") and type(v) == "table" and #v > 0 then hasContent = true end
    end
    if hasContent or file.displays[wl.displaySet()] then file.displays[wl.displaySet()] = set end
    local names = {}
    for name in pairs(file.displays) do names[#names + 1] = name end
    table.sort(names)
    local sets = {}
    for _, name in ipairs(names) do
        local body = encodeSet(file.displays[name]):gsub("\n", "\n    ")
        sets[#sets + 1] = "    " .. str(name) .. ": " .. body
    end

    local f = io.open(wl.file(), "w")
    if not f then return false end
    local pull = ""
    local p = file.pull
    if type(p) == "table" and tonumber(p.desktop) then
        pull = string.format(',\n  "pull": {\n    "desktop": %d,\n    "windows": %s\n  }',
            tonumber(p.desktop), (encodeLayout(p.windows):gsub("\n", "\n  ")))
    end
    f:write("{\n" .. encodeAssign(file.assign) .. pull .. ',\n  "displays": {\n' .. table.concat(sets, ",\n") .. "\n  }\n}\n")
    f:close()
    return true
end

-- app -> "all" | desktop number. Missing means the assignment is not managed.
function wl.assignMap()
    local a = wl.loadAll().assign
    return type(a) == "table" and a or {}
end

-- Which apps are supposed to be on every desktop.
local function sharedSet(assign)
    local set = {}
    for app, want in pairs(assign or {}) do
        if want == "all" then set[app] = true end
    end
    return set
end

----------Screens and spaces----------

-- Pick a screen by orientation, or nil when none is attached. No fallback to
-- the primary screen: that squeezed every portrait-monitor window onto a
-- laptop's own display.
function wl.screenFor(orientation)
    for _, s in ipairs(hs.screen.allScreens()) do
        local f = s:frame()
        local isPortrait = f.h > f.w
        if (orientation == "portrait") == isPortrait then
            return s
        end
    end
    return nil
end

-- Which numbered desktop is active right now? Returns index, orderedIDs.
-- Every screen shares one set of spaces here ("Displays have separate
-- Spaces" is off), so the primary screen reports the same list as any other.
function wl.spaceIndex()
    local screen = hs.screen.primaryScreen()
    local ids = {}
    for _, id in ipairs(hs.spaces.spacesForScreen(screen) or {}) do
        if hs.spaces.spaceType(id) == "user" then table.insert(ids, id) end
    end
    local active = hs.spaces.activeSpaceOnScreen(screen)
    for i, id in ipairs(ids) do
        if id == active then return i, ids end
    end
    return nil, ids
end

-- Current desktop number as a string key. Prompts only if detection fails,
-- which is the whole point: you should never have to type the number.
function wl.currentKey(action)
    local detected = wl.spaceIndex()
    if detected then
        wl.lastSpace = tostring(detected)
        return wl.lastSpace
    end
    local btn, txt = hs.dialog.textPrompt(
        "Window layout — " .. (action or "save"),
        "Couldn't detect the desktop number. Which desktop is this?",
        tostring(wl.lastSpace or "1"), "OK", "Cancel")
    if btn ~= "OK" then return nil end
    local key = tostring(txt):match("%d+")
    if not key then
        hs.alert.show("Enter a number")
        return nil
    end
    wl.lastSpace = key
    return key
end

----------Capture----------

-- Fractional rect of a window against its own screen's usable frame.
local function unitOf(win)
    local f, wf = win:screen():frame(), win:frame()
    local function round(n) return math.floor(n * 1000 + 0.5) / 1000 end
    return {
        x = round((wf.x - f.x) / f.w),
        y = round((wf.y - f.y) / f.h),
        w = round(wf.w / f.w),
        h = round(wf.h / f.h),
    }, (f.h > f.w) and "portrait" or "landscape"
end

local function entryFor(win)
    local unit, screen = unitOf(win)
    return { app = win:application():name(), screen = screen, unit = unit }
end

-- A window's title, for matching. A Chrome web app's window has no title of its
-- own; the text Chrome draws in its title bar ("Google Calendar - Week of ... -
-- Jason (Acme)") is the title of the window's first group. Without it two
-- windows of one web app, one per browser profile, cannot be told apart.
function wl.titleOf(win)
    local title = win:title() or ""
    if title ~= "" then return title end
    local ok, found = pcall(function()
        local ax = hs.axuielement.windowElement(win)
        for _, c in ipairs(ax and ax:attributeValue("AXChildren") or {}) do
            local t = c:attributeValue("AXTitle")
            if type(t) == "string" and t ~= "" then return t end
        end
        return nil
    end)
    return (ok and found) or ""
end

-- Does this window satisfy an entry's title match? An entry with no match takes
-- any window of its app, which is the common case.
local function titleMatches(item, win)
    if not item.match or item.match == "" then return true end
    return wl.titleOf(win):find(item.match, 1, true) ~= nil
end

-- Every standard window currently visible on this desktop, in stacking order.
-- Every standard window on this desktop.
--
-- hs.window.orderedWindows walks each app's AXWindows list, and the Chromium
-- apps here (Slack, Edge, Teams) answer that list with NOTHING on some reads
-- and one window on the next - `#app:allWindows()` flips between 0 and 1 with
-- no change on screen. A gather that samples at the wrong instant skips the
-- app, which is how Slack sat on desktop 1 with a desktop-2 rectangle and
-- gather kept reporting nothing to move. AXMainWindow keeps answering
-- while AXWindows is empty, so also ask every app for its main/focused window
-- and take the union - held to this desktop so the fallback can't pull in a
-- window that lives elsewhere (orderedWindows is already on-screen only).
local function currentWindows()
    local out, seen = {}, {}
    local idx, ids = wl.spaceIndex()
    local here = idx and ids[idx]
    local function add(win, hereOnly)
        if not win or seen[win:id()] or not win:isStandard() then return end
        if hereOnly then
            local on = false
            for _, id in ipairs(hs.spaces.windowSpaces(win) or {}) do
                if id == here then on = true break end
            end
            if not on then return end
        end
        seen[win:id()] = true
        out[#out + 1] = win
    end
    for _, win in ipairs(hs.window.orderedWindows()) do add(win) end
    for _, app in ipairs(hs.application.runningApplications()) do
        if app:kind() == 1 then
            add(app:mainWindow(), true)
            add(app:focusedWindow(), true)
        end
    end
    return out
end

-- Fold freshly captured entries into an existing list, matching per app and in
-- order, so an app with two saved windows (GLKVM) keeps both slots. Entries for
-- apps that were not captured at all are left alone: that is what lets a
-- desktop-1 recapture keep the shared entry for an app that only happens to be
-- minimised right now, instead of silently deleting it.
local function mergeByApp(existing, captured)
    local queue, order = {}, {}
    for _, e in ipairs(captured) do
        if not queue[e.app] then queue[e.app] = {}; order[#order + 1] = e.app end
        table.insert(queue[e.app], e)
    end
    -- A slot with a title match must be refilled from the window it names, not
    -- from whichever window of that app happened to be enumerated first, or a
    -- recapture would swap two VS Code windows' rectangles.
    local function take(slot)
        local q = queue[slot.app]
        if not q or #q == 0 then return nil end
        local pick = 1
        if slot.match and slot.match ~= "" then
            pick = nil
            for i, e in ipairs(q) do
                if e.title and e.title:find(slot.match, 1, true) then pick = i break end
            end
            if not pick then return nil end
        end
        local e = table.remove(q, pick)
        e.match = slot.match            -- the match is config, not something capture sets
        e.open = slot.open              -- so is what opens it
        e.title = nil
        -- A slot with no rectangle stays that way: recapturing a desktop must
        -- not quietly start managing where a window sits.
        if not slot.unit then e.unit = nil end
        return e
    end
    local out = {}
    for _, e in ipairs(existing or {}) do
        if not queue[e.app] then
            out[#out + 1] = e                       -- app not on screen, keep as saved
        else
            local filled = take(e)
            if filled then out[#out + 1] = filled end   -- else: stale extra slot, dropped
        end
    end
    for _, app in ipairs(order) do
        for _, e in ipairs(queue[app]) do e.title = nil; out[#out + 1] = e end
    end
    return out
end

-- Split what is on screen into the shared layout and this desktop's layout.
-- All-desktops apps are one window seen from everywhere, so they belong in "all" no
-- matter which desktop you happened to press the key on.
local function captureHere(doc)
    local shared_ = sharedSet(doc.assign)
    local shared, per = {}, {}
    for _, win in ipairs(currentWindows()) do
        local e = entryFor(win)
        e.title = wl.titleOf(win)   -- only so mergeByApp can pair on it; never written out
        if shared_[e.app] then shared[#shared + 1] = e else per[#per + 1] = e end
    end
    return shared, per
end

-- RECAPTURE ALL: replace this desktop's layout with what is on screen now, and
-- refresh the shared layout from the same pass.
function wl.snapshot(key)
    key = key or wl.currentKey("recapture all")
    if not key then return end
    local doc = wl.loadAll()
    local shared, per = captureHere(doc)
    -- Merge, never replace. A saved entry carries hand-written config that no
    -- capture can reconstruct - the title match, and whether the window is
    -- positioned at all - so blowing the list away and rebuilding it from the
    -- screen silently deletes that. Merging also means closing an app does not
    -- delete its layout.
    doc.all = mergeByApp(doc.all, shared)
    doc[key] = mergeByApp(doc[key], per)
    if wl.saveAll(doc) then
        hs.alert.show(string.format("Desktop %s: %d window%s, %d on all desktops",
            key, #per, #per == 1 and "" or "s", #shared))
    else
        hs.alert.show("Failed to write " .. wl.file())
    end
    return per
end

-- RECAPTURE ONE APP: leave the rest of the desktop's saved layout alone and
-- update only this app's entries. This is the one you want after nudging a
-- single window: no risk of a half-arranged desktop overwriting good entries.
-- Matching is positional, so an app with two saved windows (GLKVM) keeps both
-- slots in order; extra saved entries are dropped, extra live windows appended.
function wl.snapshotApp(appName, key)
    key = key or wl.currentKey("recapture app")
    if not key then return end
    if not appName then
        local win = hs.window.focusedWindow()
        if not win then hs.alert.show("No focused window") return end
        appName = win:application():name()
    end

    local doc = wl.loadAll()
    local live = {}
    for _, win in ipairs(currentWindows()) do
        if win:application():name() == appName then
            local e = entryFor(win)
            e.title = wl.titleOf(win)
            live[#live + 1] = e
        end
    end
    if #live == 0 then
        hs.alert.show("No " .. appName .. " window on desktop " .. key)
        return
    end

    -- An all-desktops app's rect is shared, so saving it from any desktop updates
    -- the one entry every desktop uses. Everything else is saved per desktop.
    local shared = sharedSet(doc.assign)[appName]
    local target = shared and "all" or key
    doc[target] = mergeByApp(doc[target], live)

    if wl.saveAll(doc) then
        hs.alert.show(string.format("Saved %d %s window%s (%s)",
            #live, appName, #live == 1 and "" or "s",
            shared and "all desktops" or ("desktop " .. key)))
    else
        hs.alert.show("Failed to write " .. wl.file())
    end
    return doc[target]
end

----------Apply----------

-- Move + resize one window using a fractional rect of its target screen.
-- unit = {x, y, w, h} as fractions (0..1) of the screen's usable frame.
local function placeWindow(win, orientation, unit)
    local screen = wl.screenFor(orientation)
    if not (win and screen) then return end
    local f = screen:frame()
    win:setFrame({
        x = f.x + unit.x * f.w,
        y = f.y + unit.y * f.h,
        w = unit.w * f.w,
        h = unit.h * f.h,
    })
    -- Apps with a minimum size can refuse the requested width/height and end
    -- up hanging off the screen edge; shift them back fully on-screen. Deferred
    -- because some apps apply the resize (and their min-size clamp) async.
    wl.after(0.3, function()
        local wf = win:frame()
        local x = math.max(f.x, math.min(wf.x, f.x + f.w - wf.w))
        local y = math.max(f.y, math.min(wf.y, f.y + f.h - wf.h))
        if x ~= wf.x or y ~= wf.y then
            win:setTopLeft({x = x, y = y})
        end
    end)
end

-- Apply a saved desktop's layout to whatever of its apps are running now.
-- Windows must be matched per space, not via app:mainWindow(): that is the
-- app's globally last-focused window, which for one-window-per-space apps
-- (VS Code, Terminal) usually lives on a DIFFERENT space than the one being
-- applied. orderedWindows() only sees the currently visible spaces, so it
-- yields exactly the windows this pass may move; hand each out at most once
-- so duplicate app entries (e.g. two GLKVM windows) get distinct windows.
function wl.apply(key)
    if not wl.layoutHere() then return end
    key = tostring(key)
    local doc = wl.loadAll()
    local per = doc[key]
    if type(per) ~= "table" and type(doc.all) ~= "table" then
        hs.alert.show("No saved layout for desktop " .. key)
        return
    end
    -- Shared entries go FIRST so they get first pick of windows. An All Desktops
    -- window is visible from here too, and a leftover per-desktop entry for the
    -- same app would otherwise claim it and drag it somewhere else.
    -- Entries with no unit are desktop rules, not positions; gather uses them
    -- and apply has nothing to do with them.
    local layout = {}
    for _, e in ipairs(doc.all or {}) do if e.unit then layout[#layout + 1] = e end end
    for _, e in ipairs(per or {}) do if e.unit then layout[#layout + 1] = e end end

    local byApp = {}
    for _, win in ipairs(currentWindows()) do
        local name = win:application():name()
        byApp[name] = byApp[name] or {}
        table.insert(byApp[name], win)
    end
    -- Three matching passes over ALL entries, each handing out at most one
    -- window per entry.
    --   0. entries with a title match take the window they name. A title is a
    --      much stronger signal than a screen, so these get first refusal -
    --      otherwise an unmatched entry could grab the envy VS Code window
    --      simply for being on the right monitor.
    --   1. remaining entries take a window already on their target-orientation
    --      screen.
    --   2. leftovers go cross-screen, which is what recovers from the KVM
    --      dumping every window onto one monitor.
    -- Splitting it this way stops a stale entry (a saved portrait Chrome when no
    -- Chrome is on the portrait screen anymore) from stealing a window that a
    -- later same-app entry would have matched in place.
    local function claim(wins, pred)
        for i, w in ipairs(wins) do
            if pred(w) then return table.remove(wins, i) end
        end
    end
    local assigned = {}
    for idx, item in ipairs(layout) do
        if item.match and item.match ~= "" then
            assigned[idx] = claim(byApp[item.app] or {}, function(w) return titleMatches(item, w) end)
        end
    end
    for idx, item in ipairs(layout) do
        if not assigned[idx] then
            assigned[idx] = claim(byApp[item.app] or {}, function(w)
                local f = w:screen():frame()
                return (item.screen == "portrait") == (f.h > f.w) and titleMatches(item, w)
            end)
        end
    end
    for idx, item in ipairs(layout) do
        if not assigned[idx] then
            assigned[idx] = claim(byApp[item.app] or {}, function(w) return titleMatches(item, w) end)
        end
    end
    -- Log what was placed and what was not, so a window that ends up in the
    -- wrong place can be told from one that was never matched: an entry with
    -- no window on this desktop, and a window of a laid-out app that no entry
    -- claimed (its title matches none of them) and so was left where it was.
    local placed, absent, inLayout = 0, {}, {}
    for idx, item in ipairs(layout) do
        inLayout[item.app] = true
        if assigned[idx] then
            placeWindow(assigned[idx], item.screen, item.unit)
            placed = placed + 1
        else
            absent[#absent + 1] = item.app .. ((item.match and item.match ~= "") and (" (" .. item.match .. ")") or "")
        end
    end
    local unclaimed = {}
    for name, wins in pairs(byApp) do
        if inLayout[name] then
            for _, w in ipairs(wins) do unclaimed[#unclaimed + 1] = name .. " (" .. wl.titleOf(w):sub(-40) .. ")" end
        end
    end
    wl.log("desktop %s: placed %d; no window here for: %s; left alone: %s", key, placed,
        #absent > 0 and table.concat(absent, ", ") or "none",
        #unclaimed > 0 and table.concat(unclaimed, ", ") or "none")
    hs.alert.show(string.format("Applied desktop %s (%d windows)", key, placed))
    return placed
end

-- Apply just this desktop, no walking.
function wl.applyHere()
    local key = wl.currentKey("apply")
    if not key then return end
    wl.gather(function() wl.apply(key) end)
end

-- Switch to the desktop at position i (ids[i] is its space ID).
--
-- Do NOT reach for hs.spaces.gotoSpace as the primary route: it works by
-- opening Mission Control and pressing a desktop button in the Dock's
-- accessibility tree, and on this macOS the Dock's "mc" group is an empty 0x0
-- element with no children (verified via hs.spaces.data_missionControlAXUIElementData),
-- so every call fails with "no display with specified id found". That failure
-- is what stopped the walk after one desktop.
--
-- macOS's own "Switch to Desktop N" shortcut (ctrl+N, System Settings >
-- Keyboard > Shortcuts > Mission Control) DOES fire from a synthesized event,
-- so drive that instead, and keep gotoSpace as the fallback in case the AX
-- route ever comes back. Caveat: a desktop is only reachable this way while its
-- ctrl+N shortcut exists and is enabled — macOS adds one per desktop, but if a
-- switch reports "didn't land", check that list first.
function wl.gotoIndex(i, id)
    if i <= 9 then
        hs.eventtap.keyStroke({"ctrl"}, tostring(i), 0)
        return true
    end
    return hs.spaces.gotoSpace(id) and true or false
end

-- Apply the current desktop's layout, then walk the remaining desktops in
-- Mission Control order, applying each one's saved layout, and finish back on
-- the desktop you started from. AX can't see windows on inactive spaces, so
-- each desktop has to actually be visible when its layout is applied.
--
-- Assignments are repaired FIRST: a window that macOS thinks is on all
-- desktops but has silently stopped following you would otherwise get placed
-- on whichever desktop happens to still hold it, and skipped everywhere else.
--
-- On a display set with no layout this still repairs assignments, gathers and
-- walks every desktop (which is what clears the stuck-on-top bug below), and
-- only the positioning pass is skipped.
--
-- A window whose desktop does not exist on this Mac is never moved and never
-- positioned, with nothing to show why, so say so up front when the layouts
-- name a desktop past the last one here.
local function desktopsNeeded()
    local rules, need = wl.desktopRules(), 0
    for k, list in pairs(rules) do
        local n = tonumber(k)
        if n and type(list) == "table" and #list > 0 and n > need then need = n end
    end
    for _, want in pairs(rules.assign or {}) do
        local n = tonumber(want)
        if n and n > need then need = n end
    end
    return need
end

function wl.applyAll()
    local _, ids = wl.spaceIndex()
    local need = desktopsNeeded()
    if need > #ids then
        wl.log("the layouts use %d desktops and this Mac has %d", need, #ids)
        hs.alert.show(string.format(
            "The layouts use %d desktops and this Mac has %d.\nWindows for the missing ones are left where they are.",
            need, #ids), 6)
    end
    wl.fixAssign({ quiet = true, then_ = wl.applyAllNow })
end

-- Visit every desktop in Mission Control order, run fn(i) while standing on it,
-- then come home and call done(). Anything that needs a desktop's windows - or
-- needs macOS to think "this desktop" means that one - has to actually be there.
-- fn(i, next) is called standing on desktop i and must call next() when it is
-- finished, which is what lets a step do its own desktop switching (gather has
-- to). wl.walk wraps a plain fn(i) for the synchronous case.
-- Switch to desktop i and call fn() once the switch has landed, or onFail()
-- if it never does. Running before the switch lands would act on the WRONG
-- desktop. The extra settle after arrival is for the switch animation: the
-- space ID flips as it starts, before that desktop's windows are all
-- enumerable.
local function whenOn(i, fn, onFail)
    local _, ids = wl.spaceIndex()
    if wl.spaceIndex() ~= i then wl.gotoIndex(i, ids[i]) end
    local tries = 0
    local function check()
        if wl.spaceIndex() == i then
            wl.after(0.4, fn)
        elseif tries < 12 then
            tries = tries + 1
            wl.after(0.25, check)
        else
            hs.alert.show("Switch to desktop " .. i .. " didn't land")
            if onFail then onFail() end
        end
    end
    wl.after(0.3, check)
end

function wl.walkAsync(fn, done)
    local startIdx, ids = wl.spaceIndex()
    if not startIdx then
        hs.alert.show("Can't tell which desktop this is")
        if done then done() end
        return
    end
    local remaining = {}
    for i = 1, #ids do
        if i ~= startIdx then table.insert(remaining, i) end
    end
    local pos = 0
    local step
    step = function()
        pos = pos + 1
        local i = remaining[pos]
        if not i then
            wl.log("walk done, returning to desktop %d", startIdx)
            wl.gotoIndex(startIdx, ids[startIdx])
            if done then wl.after(0.5, done) end
            return
        end
        wl.log("walk -> desktop %d", i)
        whenOn(i, function() fn(i, step) end, step)
    end
    fn(startIdx, step)
end

function wl.walk(fn, done)
    wl.walkAsync(function(i, next_) fn(i) next_() end, done)
end

-- Which desktop does this window belong on? Sources, in order:
--   the app's assignment, then a rectangle whose title match fits this window,
--   then the one desktop that has an entry for the app with no title match,
--   then - if the app has rectangles on exactly one desktop - that one.
-- Anything ambiguous returns nil and the window is left where it is. Two
-- Personal Calendar entries on different desktops with no match is ambiguous;
-- three VS Code entries with distinct matches is not.
--
-- The entry with no match is "every other window of this app". It is how a
-- browser keeps one named profile on one desktop and the rest on another
-- without naming the rest: what a profile is called in the title differs from
-- Mac to Mac, and a Mac with a single profile puts no name in the title at all.
function wl.targetDesktop(win, doc)
    doc = doc or wl.desktopRules()
    local app = win:application():name()
    local want = (doc.assign or {})[app]
    if want == "all" then return nil end
    if want then return tonumber(want) end

    local title = wl.titleOf(win)
    local matched, matchedN = {}, 0
    local plain, plainN = {}, 0
    local desktops, desktopN = {}, 0
    for k, list in pairs(doc) do
        if tostring(k):match("^%d+$") and type(list) == "table" then
            for _, item in ipairs(list) do
                if item.app == app then
                    local n = tonumber(k)
                    if not desktops[n] then
                        desktops[n] = true
                        desktopN = desktopN + 1
                    end
                    -- counted per desktop: the same entry in two display sets is
                    -- one answer, not an ambiguity
                    if item.match and item.match ~= "" then
                        if title:find(item.match, 1, true) and not matched[n] then
                            matched[n] = true
                            matchedN = matchedN + 1
                        end
                    elseif not plain[n] then
                        plain[n] = true
                        plainN = plainN + 1
                    end
                end
            end
        end
    end
    if matchedN == 1 then for d in pairs(matched) do return d end end
    if matchedN > 1 then return nil end
    if plainN == 1 then for d in pairs(plain) do return d end end
    if plainN > 1 then return nil end
    if desktopN == 1 then for d in pairs(desktops) do return d end end
    return nil
end

-- Move ONE window to another desktop.
--
-- hs.spaces.moveWindowToSpace is the obvious call and it is a lie on this macOS:
-- it returns true and the window does not move (verified - windowSpaces reports
-- the same space before and after). The private CGS call behind it no longer
-- does anything here.
--
-- So do what a person does. macOS carries a window that is mid-drag when you
-- press its "switch to desktop N" shortcut, and that shortcut is already the
-- one wl.gotoIndex leans on. Grab the title bar, hold, switch, let go.
--
-- Grab point: the title strip is not uniformly draggable. A press on a control
-- in it (Slack's search box, VS Code's command centre) focuses the control
-- instead of lifting the window - the drag ran, the desktop switched, the
-- window stayed put. Fixed fractions of the width stop being safe every time
-- an app rearranges its header: Slack's search box was 17%-80% of the header
-- when 30% was chosen and is 29%-68% now, with history buttons to its left
-- and Slackbot/agent buttons to its right, so 30% pressed search on
-- 2026-09-30 and the two fixed fallbacks did not move it either. So read the
-- header through accessibility and grab the widest strip that has no control
-- in it, with the old fixed spots kept as the fallback for an app whose
-- header AX cannot see. Each attempt is verified, and a failed one has already
-- switched desktops, so come home before the next. The drag is a few pixels
-- so macOS reads it as a drag and not a click on whatever is under the cursor.
--
-- Before pressing, ask what is under the cursor. Two windows can share a
-- rectangle here (a Slack stranded on desktop 1 sits exactly where Messages
-- does, and the all-desktops Claude window overlaps its right third), and a
-- press that lands on the wrong one would carry THAT window away - so a
-- point covered by another app is skipped without pressing, and every press
-- logs what it landed on, which is what tells the next failure apart.
local CONTROL_ROLES = {
    AXButton = true, AXPopUpButton = true, AXMenuButton = true, AXTextField = true,
    AXSearchField = true, AXComboBox = true, AXCheckBox = true, AXRadioButton = true,
    AXTabGroup = true, AXRadioGroup = true, AXSlider = true, AXLink = true, AXTextArea = true,
}

-- Controls in the top 44px of a window, as x ranges relative to the window's
-- left edge. Walks only the branches that reach the strip, and gives up after
-- a bounded number of nodes or seconds: Slack's whole header is ~50 nodes, and
-- a Chromium app builds its AX tree lazily on the first query. Teams' search
-- box sits 18 levels below its window, so the depth limit has room past that.
local function headerControls(win)
    local f = win:frame()
    local ax = hs.axuielement.windowElement(win)
    if not ax then return nil end
    local t0 = hs.timer.secondsSinceEpoch()
    local ranges, queue, n = {}, { { ax, 0 } }, 0
    while #queue > 0 and n < 400 and hs.timer.secondsSinceEpoch() - t0 < 3 do
        local item = table.remove(queue, 1)
        local el, depth = item[1], item[2]
        n = n + 1
        local fr = el:attributeValue("AXFrame")
        local reachesStrip = not fr or fr.y <= f.y + 44
        if fr and depth > 0 and reachesStrip and fr.y + fr.h >= f.y + 4 and fr.h < 80
            and CONTROL_ROLES[el:attributeValue("AXRole") or ""] then
            ranges[#ranges + 1] = { fr.x - f.x, fr.x - f.x + fr.w }
        end
        if reachesStrip and depth < 24 then
            for _, c in ipairs(el:attributeValue("AXChildren") or {}) do queue[#queue + 1] = { c, depth + 1 } end
        end
    end
    return ranges
end

-- Where to grab: the centre of each control-free strip of the header, widest
-- first, from just right of the traffic lights to just left of the window's
-- edge. Strips narrower than 40px are not worth a press. Falls back to the
-- fixed spots (30% across, just right of the traffic lights, 85% across) when
-- the header cannot be read or has no gap.
function wl.grabPoints(win)
    local f = win:frame()
    local points = {}
    local controls = headerControls(win)
    if controls and #controls > 0 then
        table.sort(controls, function(a, b) return a[1] < b[1] end)
        local gaps, cursor = {}, 80
        for _, c in ipairs(controls) do
            if c[1] - 12 - cursor >= 40 then gaps[#gaps + 1] = { cursor, c[1] - 12 } end
            cursor = math.max(cursor, c[2] + 12)
        end
        if f.w - 30 - cursor >= 40 then gaps[#gaps + 1] = { cursor, f.w - 30 } end
        table.sort(gaps, function(a, b) return (a[2] - a[1]) > (b[2] - b[1]) end)
        for i = 1, math.min(2, #gaps) do
            local g = gaps[i]
            points[#points + 1] = { string.format("gap %d-%d", g[1], g[2]), math.floor((g[1] + g[2]) / 2) }
        end
    end
    for _, p in ipairs({
        { "30%",   math.min(f.w - 30, math.max(100, f.w * 0.3)) },
        { "left",  math.min(f.w - 30, 120) },
        { "right", math.max(100, f.w * 0.85) },
    }) do points[#points + 1] = p end
    -- then every 60px across the header, for an app that marks only part of
    -- its empty strip as draggable (Teams); dragToDesktop tests each in place
    for x = 140, f.w - 40, 60 do points[#points + 1] = { "scan", x } end
    return points
end

-- The app and element under a screen point, for the pre-press check and the
-- log: "Slack AXToolbar", "Claude AXWindow", "Slack AXButton Search".
local function underCursor(x, y)
    local el = hs.axuielement.systemElementAtPosition(x, y)
    if not el then return nil, "nothing" end
    local app = hs.application.applicationForPID(el:pid() or 0)
    local role = el:attributeValue("AXRole") or "?"
    local label = el:attributeValue("AXDescription") or el:attributeValue("AXTitle") or ""
    local text = (app and app:name() or "?") .. " " .. role
    if label ~= "" then text = text .. " " .. tostring(label):sub(1, 30) end
    return app, text, CONTROL_ROLES[role] or false
end

local function dragOnce(win, n, ids, x, y)
    local ev = hs.eventtap.event
    local at = function(dx, dy) return hs.geometry.point(x + (dx or 0), y + (dy or 0)) end

    win:focus()
    win:raise()
    hs.timer.usleep(250000)
    local app, what, isControl = underCursor(x, y)
    if app and app:pid() ~= win:application():pid() then
        return false, what .. " (skipped, not this window)"
    end
    ev.newMouseEvent(ev.types.leftMouseDown, at()):post()
    hs.timer.usleep(150000)
    ev.newMouseEvent(ev.types.leftMouseDragged, at(10, 4)):post()
    hs.timer.usleep(250000)
    wl.gotoIndex(n, ids[n])
    hs.timer.usleep(900000)
    ev.newMouseEvent(ev.types.leftMouseDragged, at(12, 6)):post()
    hs.timer.usleep(150000)
    ev.newMouseEvent(ev.types.leftMouseUp, at(12, 6)):post()

    -- windowSpaces lags the drop by a beat, so poll rather than take one late
    -- reading as a failure - it was reporting "no move" for moves that worked.
    for _ = 1, 8 do
        hs.timer.usleep(250000)
        local after = hs.spaces.windowSpaces(win) or {}
        if after[1] == ids[n] then return true, what end
    end
    return false, what, isControl
end

-- Does a press-and-drag here lift the window? A control-free spot is not
-- always a draggable one: Teams' header is a web page that only marks some
-- of its empty strip as the window's drag region, so the widest gap (right of
-- its search box) takes the press and does nothing, while the strip left of
-- the search box drags. Pressing, dragging a few pixels and reading the frame
-- answers it on this desktop, with no desktop switch to undo; the window is
-- put back before the real drag.
local function dragsHere(win, x, y)
    local ev = hs.eventtap.event
    local f = win:frame()
    ev.newMouseEvent(ev.types.leftMouseDown, hs.geometry.point(x, y)):post()
    hs.timer.usleep(150000)
    ev.newMouseEvent(ev.types.leftMouseDragged, hs.geometry.point(x + 10, y + 6)):post()
    hs.timer.usleep(100000)
    ev.newMouseEvent(ev.types.leftMouseDragged, hs.geometry.point(x + 20, y + 12)):post()
    hs.timer.usleep(250000)
    local g = win:frame()
    ev.newMouseEvent(ev.types.leftMouseUp, hs.geometry.point(x + 20, y + 12)):post()
    hs.timer.usleep(200000)
    local lifted = g.x ~= f.x or g.y ~= f.y
    if lifted then
        win:setTopLeft({ x = f.x, y = f.y })
        hs.timer.usleep(200000)
    end
    return lifted
end

-- A press that did not lift the window went into something. Slack's header
-- search opens its command palette over the whole title strip, and after
-- that no point on the strip drags, so every later attempt fails too. Escape
-- closes what the press opened; it goes to this app only.
local function dismissPress(win)
    hs.eventtap.keyStroke({}, "escape", 0, win:application())
    hs.timer.usleep(300000)
end

-- Try the grab points in order. A point covered by another window or by a
-- control is skipped without pressing, and a point that does not lift the
-- window in place is skipped before any desktop switch, so only a point
-- known to drag is used for the real move. A press that did not lift the
-- window is followed by Escape before the next point is tried. A real move
-- that still fails has switched desktops, so come home before the next.
function wl.dragToDesktop(win, n)
    local home, ids = wl.spaceIndex()
    if not (win and home and ids[n]) then return false end
    local f = win:frame()
    local name = win:application():name()
    local probes, drags = 0, 0
    for _, g in ipairs(wl.grabPoints(win)) do
        if probes >= 14 or drags >= 2 then break end
        local x, y = f.x + g[2], f.y + 10
        win:focus()
        win:raise()
        hs.timer.usleep(250000)
        local app, what, isControl = underCursor(x, y)
        local verdict
        if app and app:pid() ~= win:application():pid() then
            verdict = "skipped, not this window"
        elseif isControl then
            verdict = "skipped, a control"
        else
            probes = probes + 1
            if not dragsHere(win, x, y) then
                verdict = "does not lift the window"
                dismissPress(win)
            else
                drags = drags + 1
                local ok = dragOnce(win, n, ids, x, y)
                wl.log("drag %s -> desktop %d at %s (x+%d, on %s): %s (%s)", name, n, g[1],
                    math.floor(g[2]), what or "?", ok and "ok" or "no move", wl.titleOf(win):sub(1, 40))
                if ok then return true end
                wl.gotoIndex(home, ids[home])
                hs.timer.usleep(800000)
            end
        end
        if verdict then
            wl.log("drag %s at %s (x+%d, on %s): %s", name, g[1], math.floor(g[2]), what or "?", verdict)
        end
    end
    return false
end

-- Windows a pull (below) brought onto its desktop, by window id, with the
-- desktop each came from. Kept in hs.settings so a config reload between the
-- pull and the Ctrl+Shift+L that undoes it does not forget them.
local PULLED_KEY = "wl.pulled"

function wl.pulledMap()
    local m = hs.settings.get(PULLED_KEY)
    return type(m) == "table" and m or {}
end

local function setPulled(id, desktop)
    local m = wl.pulledMap()
    m[tostring(id)] = desktop
    hs.settings.set(PULLED_KEY, m)
end

-- Which windows visible from here are on the wrong desktop? A pulled window
-- goes back where the pull took it from, ahead of every other rule: that is
-- the only record of where it lives when the config cannot tell (two
-- untitled windows of one web app on two desktops).
function wl.gatherPlan()
    local doc = wl.desktopRules()
    local pulled = wl.pulledMap()
    local _, ids = wl.spaceIndex()
    local plan = {}
    for _, win in ipairs(currentWindows()) do
        local sp = hs.spaces.windowSpaces(win) or {}
        if #sp < #ids then                       -- an all-desktops window is already everywhere
            local back = tonumber(pulled[tostring(win:id())])
            local target = back or wl.targetDesktop(win, doc)
            if target and ids[target] and not (#sp == 1 and sp[1] == ids[target]) then
                plan[#plan + 1] = { win = win, target = target,
                    moved = back and function() setPulled(win:id(), nil) end }
            elseif back then
                setPulled(win:id(), nil)         -- already home
            end
        end
    end
    return plan
end

-- Drag each planned window to its desktop, coming back between moves, then
-- call done(moved). Each drag leaves you standing on the target, so it returns
-- home between moves, otherwise the rest of the plan would no longer be on
-- screen. A job's optional moved() runs after its window has gone.
local function moveWindows(plan, done)
    local home, ids = wl.spaceIndex()
    if #plan == 0 then
        if done then done(0) end
        return
    end
    wl.log("moving %d window(s) from desktop %s", #plan, tostring(home))
    local i, moved = 0, 0
    local function step()
        i = i + 1
        local job = plan[i]
        if not job then
            if wl.spaceIndex() ~= home then wl.gotoIndex(home, ids[home]) end
            wl.after(0.6, function() if done then done(moved) end end)
            return
        end
        if wl.dragToDesktop(job.win, job.target) then
            moved = moved + 1
            if job.moved then job.moved() end
        end
        wl.gotoIndex(home, ids[home])
        wl.after(0.8, step)
    end
    step()
end

-- Send every window visible from here to the desktop the config names, then
-- come back. This is the login fix: VS Code reopens all of its windows on one
-- desktop, and that desktop is the only place anything can see all of them.
function wl.gather(done)
    moveWindows(wl.gatherPlan(), done)
end

----------Open what is not open----------
-- An entry with "open" says what to start when it has no window (the forms
-- are in the file-shape notes at the top of this section). Windows on other
-- desktops are invisible from here, so "has no window" needs every desktop's
-- titles: the gather walk notes them as it goes and the opening happens once
-- it is back home, at no extra walk. What opens lands on this desktop, and a
-- second gather from here sends it to the desktop the config names.

-- The names an entry's app may go by: the one in the entry, and the one
-- "open" starts it by. A Chrome web app renamed on one Mac runs under a
-- different name on another while its app file is called the same on both.
local function appNames(item)
    local names = { item.app }
    local how = type(item.open) == "table" and item.open or {}
    if type(how.app) == "string" and how.app ~= "" and how.app ~= item.app then names[#names + 1] = how.app end
    return names
end

-- hs.application.get matches substrings ("Code" finds "T3 Code (Beta)"), so
-- compare exactly: the name it runs under, or the name of its app file.
local function isRunning(item)
    for _, app in ipairs(hs.application.runningApplications()) do
        -- path() raises for a process that has no app bundle
        local ok, path = pcall(function() return app:path() end)
        local file = (ok and type(path) == "string") and path:match("([^/]+)%.app/?$") or nil
        for _, name in ipairs(appNames(item)) do
            if app:name() == name or file == name then return true end
        end
    end
    return false
end

-- Add the titles of this desktop's windows to seen[app]. A minimised window
-- counts: it is not on screen, so currentWindows leaves it out, and without it
-- a minimised browser profile would be opened a second time.
local function noteWindows(seen)
    local done = {}
    local function add(win)
        if not win or done[win:id()] then return end
        done[win:id()] = true
        local name = win:application():name()
        seen[name] = seen[name] or {}
        table.insert(seen[name], wl.titleOf(win))
    end
    for _, win in ipairs(currentWindows()) do add(win) end
    for _, app in ipairs(hs.application.runningApplications()) do
        if app:kind() == 1 then
            for _, win in ipairs(app:allWindows()) do
                if win:isMinimized() then add(win) end
            end
        end
    end
    return seen
end

local function hasWindow(seen, item)
    for _, name in ipairs(appNames(item)) do
        for _, title in ipairs(seen[name] or {}) do
            if not item.match or item.match == "" or title:find(item.match, 1, true) then return true end
        end
    end
    return false
end

local function hasAnyWindow(seen, item)
    for _, name in ipairs(appNames(item)) do
        if #(seen[name] or {}) > 0 then return true end
    end
    return false
end

-- Can this entry's "open" start one particular window? Only with arguments or
-- a file. Naming just the app starts whichever windows the app chooses, so
-- such an entry is judged by whether its app is running, title match or not.
local function opensWindow(item)
    if not (item.match and item.match ~= "") then return false end
    local how = type(item.open) == "table" and item.open or {}
    return (type(how.args) == "table" and #how.args > 0) or (type(how.file) == "string" and how.file ~= "")
end

-- The arguments for /usr/bin/open, or nil when the entry names a file this
-- Mac does not have. -g keeps what opens from taking the keyboard, and from
-- pulling the view to another desktop when the Dock assigns the app to one.
local function openArgs(item)
    local how = type(item.open) == "table" and item.open or {}
    local app = (type(how.app) == "string" and how.app ~= "") and how.app or item.app
    if type(how.file) == "string" and how.file ~= "" then
        local path = how.file:gsub("^~", os.getenv("HOME") or "~")
        if not hs.fs.attributes(path) then return nil end
        -- The path goes in as an argument, not as a document: `open -a app
        -- file` resolves a link first, and a VS Code workspace opened by its
        -- real path is a second window whose folders do not resolve.
        return { "-g", "-n", "-a", app, "--args", path }
    end
    if type(how.args) == "table" and #how.args > 0 then
        local args = { "-g", "-n", "-a", app, "--args" }
        for _, a in ipairs(how.args) do args[#args + 1] = tostring(a) end
        return args
    end
    return { "-g", "-a", app }
end

-- Entries whose title match never showed up after being opened, until the
-- next config reload. A match that fits no window on this Mac (a profile that
-- is named differently here) would otherwise open one more window on every
-- run; this way it opens one, says so, and stops.
wl.openGaveUp = {}

-- What a run would open: the attached display set's entries that carry "open"
-- and have no window, given the titles seen on every desktop. An entry with
-- no match is missing only when its app is not running. Each app and match is
-- listed once, however many desktops name it.
function wl.openPlan(seen)
    seen = seen or noteWindows({})
    local doc, plan, did = wl.loadAll(), {}, {}
    local keys = {}
    for k, list in pairs(doc) do
        if (k == "all" or tostring(k):match("^%d+$")) and type(list) == "table" then keys[#keys + 1] = tostring(k) end
    end
    table.sort(keys)
    for _, k in ipairs(keys) do
        for _, item in ipairs(doc[k]) do
            local id = tostring(item.app) .. "\0" .. tostring(item.match or "")
            if item.open and not did[id] then
                did[id] = true
                local missing
                if opensWindow(item) then missing = not hasWindow(seen, item) else missing = not isRunning(item) end
                if missing and wl.openGaveUp[id] then
                    wl.log("not opening %s again: the window it opened last time never showed \"%s\" in its title",
                        tostring(item.app), tostring(item.match))
                elseif missing then
                    local args = openArgs(item)
                    if args then plan[#plan + 1] = { item = item, args = args, id = id } end
                end
            end
        end
    end
    return plan
end

local function planLabel(job)
    local item = job.item
    return item.app .. ((item.match and item.match ~= "") and (" (" .. item.match .. ")") or "")
end

local openTasks = {}

-- Start everything in the plan, a second apart so two windows of one app do
-- not race its start-up, wait until each has a window on this desktop (or 30 s
-- have gone), then call done(opened).
--
-- The layouts are shared by every Mac that sits at these monitors, so an entry
-- can name an app this Mac does not have. `open` says so by failing, and that
-- entry is dropped instead of waited for. An app the Dock assigns to another
-- desktop opens its window there, where nothing here can see it, so an entry
-- with no title match also counts as open once its app has been running for a
-- few seconds.
function wl.openMissing(seen, done)
    local plan = wl.openPlan(seen)
    if #plan == 0 then
        if done then done(0) end
        return
    end
    local names = {}
    for _, job in ipairs(plan) do names[#names + 1] = planLabel(job) end
    wl.log("opening %s", table.concat(names, ", "))
    hs.alert.show("Opening " .. table.concat(names, ", "))

    local function waitForWindows()
        local tries = 0
        local function check()
            tries = tries + 1
            local now, left, opened = noteWindows({}), {}, 0
            for _, job in ipairs(plan) do
                local item = job.item
                if not job.failed and not job.arrived then
                    if opensWindow(item) then
                        job.arrived = hasWindow(now, item)
                    elseif hasAnyWindow(now, item) then
                        job.arrived = true
                    elseif isRunning(item) then
                        job.running = (job.running or 0) + 1
                        if job.running >= 8 then job.arrived = true end
                    end
                end
                if not job.failed then
                    opened = opened + 1
                    if not job.arrived then left[#left + 1] = planLabel(job) end
                end
            end
            if #left == 0 or tries >= 40 then
                for _, job in ipairs(plan) do
                    if not job.failed and not job.arrived and opensWindow(job.item) then
                        wl.openGaveUp[job.id] = true
                    end
                end
                if #left > 0 then
                    wl.log("no window yet for %s", table.concat(left, ", "))
                    hs.alert.show("No window yet: " .. table.concat(left, ", "))
                end
                -- a window is listed before it has finished drawing
                wl.after(opened > 0 and 1.5 or 0, function() if done then done(opened) end end)
            else
                wl.after(0.75, check)
            end
        end
        wl.after(1, check)
    end

    local i = 0
    local function start()
        i = i + 1
        local job = plan[i]
        if not job then return waitForWindows() end
        local task
        task = hs.task.new("/usr/bin/open", function(code)
            openTasks[task] = nil
            if code ~= 0 then
                job.failed = true
                wl.log("could not open %s on this Mac", planLabel(job))
            end
        end, job.args)
        openTasks[task] = true      -- held until it exits, like the timers
        task:start()
        wl.after(1, start)
    end
    start()
end

-- Gather from EVERY desktop first, then lay everything out. Two passes on
-- purpose: a window gathered onto a desktop that was already positioned would
-- otherwise sit unplaced until the next run. Between the two, back on the
-- starting desktop, whatever the layout says to open and has no window is
-- opened and sent to its desktop.
function wl.applyAllNow()
    local total, seen = 0, {}
    local function layOut()
        if not wl.hasLayout() then
            wl.log("gathered %d window(s), no layout for %s so positions are left alone", total, wl.displaySet())
            hs.alert.show(string.format("Desktops sorted (%d moved), no window layout for %s", total, wl.displaySet()))
            return
        end
        wl.log("gathered %d window(s), now applying", total)
        wl.walk(function(i) wl.apply(tostring(i)) end)
    end
    local noted = 0
    wl.walkAsync(function(_, next_)
        noteWindows(seen)
        noted = noted + 1
        wl.gather(function(n) total = total + n; next_() end)
    end, function()
        -- "No window anywhere" is only known when every desktop was seen. The
        -- walk sees none when it cannot tell which desktop is in front (a
        -- full-screen app) and skips one whose switch did not land; opening
        -- then would start second copies of windows that exist.
        local _, ids = wl.spaceIndex()
        if noted < #ids then
            wl.log("not opening anything: the walk saw %d of %d desktops", noted, #ids)
            return layOut()
        end
        wl.openMissing(seen, function(opened)
            if opened == 0 then return layOut() end
            wl.gather(function(n) total = total + n; layOut() end)
        end)
    end)
end

-- This desktop only: send away anything that belongs elsewhere, then lay out
-- what is left.
function wl.gatherHere()
    wl.gather(function(moved)
        hs.alert.show(moved > 0 and ("Moved " .. moved .. " window" .. (moved == 1 and "" or "s"))
            or "Nothing to move from here")
    end)
end

----------Pull onto one desktop----------
-- With one screen gone (the KVM showing it another machine), windows that
-- normally sit in the same slot on different desktops are wanted side by side
-- on ONE desktop. "pull", at the top of the file, names that desktop and the
-- windows to bring, each with the desktop it is taken from and where it sits
-- once there. It is not tied to a display set: its rectangles are on the
-- portrait screen, which is attached either way, so it can be run before the
-- KVM switches as well as after:
--
--   "pull": { "desktop": 1,
--             "windows": [ {app, from, screen, unit}, ... ] }
--
-- "from" picks the window rather than a title match because Chrome web apps
-- report no window title: two profiles' windows of one web app are told apart
-- only by the desktop each lives on. "from" may be left out to take the app's
-- first window from any desktop.

--
-- "press" names a button inside the window to click once it is placed, by
-- its accessibility label: "Calendar" switches Outlook's web app from mail to
-- its calendar.
--
-- Each window moved is remembered with the desktop it came from, and gather
-- sends it back there, so Ctrl+Shift+L undoes a pull. The "all" layout of the
-- display set is applied on the pull desktop first, then the pulled windows
-- are placed and raised over it.
-- Click the control in a window whose accessibility title or description is
-- exactly `label`. A real click at its centre, not AXPress: Outlook's
-- Calendar switch reports AXPress as done and stays on Mail. Web apps build
-- their tree lazily and deep (that switch is 19 levels down), so the walk is
-- bounded by nodes and seconds rather than depth alone. The pointer is put
-- back where it was.
local PRESSABLE = { AXButton = true, AXCheckBox = true, AXRadioButton = true, AXLink = true, AXTab = true }

function wl.pressLabel(win, label)
    local ax = win and hs.axuielement.windowElement(win)
    if not ax then return false end
    local t0 = hs.timer.secondsSinceEpoch()
    local queue, n = { { ax, 0 } }, 0
    while #queue > 0 and n < 2000 and hs.timer.secondsSinceEpoch() - t0 < 5 do
        local item = table.remove(queue, 1)
        local el, depth = item[1], item[2]
        n = n + 1
        if PRESSABLE[el:attributeValue("AXRole") or ""]
            and (el:attributeValue("AXDescription") == label or el:attributeValue("AXTitle") == label) then
            local fr = el:attributeValue("AXFrame")
            if not fr then return false end
            local back = hs.mouse.absolutePosition()
            win:focus()
            hs.timer.usleep(200000)
            hs.eventtap.leftClick({ x = fr.x + fr.w / 2, y = fr.y + fr.h / 2 })
            hs.mouse.absolutePosition(back)
            return true
        end
        if depth < 30 then
            for _, c in ipairs(el:attributeValue("AXChildren") or {}) do queue[#queue + 1] = { c, depth + 1 } end
        end
    end
    return false
end

function wl.pull()
    local p = loadFile().pull
    if type(p) ~= "table" or not tonumber(p.desktop) or type(p.windows) ~= "table" then
        wl.log("pull: no \"pull\" in %s", wl.file())
        hs.alert.show("No pull layout in window_layouts.json")
        return
    end
    local target = tonumber(p.desktop)
    local chosen, taken, moved = {}, {}, 0
    wl.walkAsync(function(i, next_)
        local _, ids = wl.spaceIndex()
        local wins, plan = currentWindows(), {}
        -- On the pull desktop, a window an earlier pull already brought from
        -- the entry's desktop counts as found, so pressing it twice does not
        -- go looking for a second window to carry over.
        local pulled = wl.pulledMap()
        local function fits(item, win, sp)
            if #sp ~= 1 or sp[1] ~= ids[i] or win:application():name() ~= item.app or not titleMatches(item, win) then
                return false
            end
            local from = tonumber(item.from)
            if not from or from == i then return true end
            return i == target and tonumber(pulled[tostring(win:id())]) == from
        end
        for idx, item in ipairs(p.windows) do
            local from = tonumber(item.from)
            if not chosen[idx] and (not from or from == i or i == target) then
                for _, win in ipairs(wins) do
                    local sp = hs.spaces.windowSpaces(win) or {}
                    if not taken[win:id()] and fits(item, win, sp) then
                        taken[win:id()] = true
                        chosen[idx] = win
                        if i ~= target then
                            plan[#plan + 1] = { win = win, target = target,
                                moved = function() setPulled(win:id(), i) end }
                        end
                        break
                    end
                end
            end
        end
        moveWindows(plan, function(n) moved = moved + n; next_() end)
    end, function()
        whenOn(target, function()
            if wl.hasLayout() then wl.apply(tostring(target)) end
            local _, ids = wl.spaceIndex()
            local placed, missing = 0, {}
            for idx, item in ipairs(p.windows) do
                local win = chosen[idx]
                local here = false
                for _, id in ipairs(win and hs.spaces.windowSpaces(win) or {}) do
                    if id == ids[target] then here = true end
                end
                -- a window whose drag failed is still on its own desktop, and
                -- placing it would only rearrange that desktop
                if not here then
                    missing[#missing + 1] = item.app
                else
                    if item.unit then
                        placeWindow(win, item.screen, item.unit)
                        win:raise()
                        placed = placed + 1
                    end
                    if item.press and item.press ~= "" then
                        local pressed = wl.pressLabel(win, item.press)
                        wl.log("pull: press %s in %s: %s", item.press, item.app, pressed and "ok" or "not found")
                    end
                end
            end
            wl.log("pull: %d moved, %d placed on desktop %d, not brought: %s",
                moved, placed, target, table.concat(missing, ", "))
            local msg = string.format("Pulled %d window%s onto desktop %d", placed, placed == 1 and "" or "s", target)
            if #missing > 0 then msg = msg .. "\nNot brought: " .. table.concat(missing, ", ") end
            hs.alert.show(msg)
        end)
    end)
end

----------Desktop assignment (the Dock's "Assign To") ----------
-- Two failure modes this repairs.
--
-- 1. After a KVM flip or enough space shuffling, an app pinned to All Desktops
--    still SHOWS the checkmark in its Dock menu but the window stops following
--    you between desktops. The manual fix is to un-assign it and re-assign All
--    Desktops. Automated below.
-- 2. An app that is supposed to live on one desktop drifts onto another.
-- 3. (Not repaired here.) A macOS bug, usually on desktop 1 after a display
--    reconnect: All Desktops windows get stuck above every single-desktop
--    window, so clicking another app activates it without raising it.
--    Invisible to the detection below; re-pinning frees one app at a time,
--    while switching to another desktop and back clears it at once, which the
--    Ctrl+Shift+L walk already does, on every display set.
--
-- Detection is cheap and needs no menus: hs.spaces.windowSpaces(win) returns
-- every space a window is on, and wl.spaceIndex() gives the space-ID -> desktop
-- number mapping. So "on every space" and "on exactly desktop N" are both
-- directly observable, and a mismatch with "assign" is precisely the bug.
--
-- The repairs drive the Dock's own right-click menu (Options -> All Desktops /
-- This Desktop / None), which is readable and pressable without ever being
-- rendered. macOS resolves "This Desktop" against wherever you are standing, so
-- setting a numbered assignment has to happen while visiting that desktop.
-- (Note this is the Dock's APP menu, which works fine here — unlike the Dock's
-- Mission Control group, the broken one that gotoSpace trips over.)

-- space ID -> desktop position number
local function desktopPositions()
    local _, ids = wl.spaceIndex()
    local pos = {}
    for i, id in ipairs(ids) do pos[id] = i end
    return pos, #ids
end

-- Record what every visible app is doing right now as the intended assignment.
-- Only sees apps with a window open, so it will not invent entries for the rest.
function wl.learnAssign()
    local pos, total = desktopPositions()
    if total < 2 then hs.alert.show("Need more than one desktop") return end
    local assign, seen = {}, {}
    for _, win in ipairs(currentWindows()) do
        local app = win:application():name()
        if not seen[app] then
            seen[app] = true
            local sp = hs.spaces.windowSpaces(win) or {}
            if #sp >= total then
                assign[app] = "all"
            elseif #sp == 1 and pos[sp[1]] then
                assign[app] = pos[sp[1]]
            end
        end
    end
    local doc = wl.loadAll()
    -- Merge rather than replace: apps that are simply not open right now keep
    -- whatever they had, so learning from one desktop cannot wipe the rest.
    doc.assign = doc.assign or {}
    for app, want in pairs(assign) do doc.assign[app] = want end
    wl.saveAll(doc)
    local n = 0
    for _ in pairs(assign) do n = n + 1 end
    hs.alert.show("Recorded assignments for " .. n .. " visible app" .. (n == 1 and "" or "s"))
    return assign
end

-- Apps whose actual desktop does not match "assign". Only judges what is
-- visible from here, which is every all-desktops window plus this desktop's.
-- Each entry: {app, want = "all"|number, have = number|nil, spaces = n}
function wl.brokenAssign()
    local pos, total = desktopPositions()
    if total < 2 then return {} end
    local here = wl.spaceIndex()
    local want = wl.assignMap()
    local out, seen = {}, {}
    for _, win in ipairs(currentWindows()) do
        local app = win:application():name()
        local w = want[app]
        if w and not seen[app] then
            local sp = hs.spaces.windowSpaces(win) or {}
            local on = (#sp == 1) and pos[sp[1]] or nil
            if w == "all" then
                if #sp < total then
                    seen[app] = true
                    out[#out + 1] = { app = app, want = "all", have = on, spaces = #sp }
                end
            elseif tonumber(w) ~= on then
                -- An app wanting desktop N that we can see from desktop M is on the
                -- wrong one, unless we simply cannot tell (multi-space, not all).
                if on ~= nil or #sp > 1 then
                    seen[app] = true
                    out[#out + 1] = { app = app, want = tonumber(w), have = on, spaces = #sp }
                end
            end
        end
    end
    return out
end

function wl.dockItem(name)
    local dock = hs.application.get("Dock")
    if not dock then return nil end
    local ax = hs.axuielement.applicationElement(dock)
    local list = (ax:attributeValue("AXChildren") or {})[1]
    if not list then return nil end
    for _, c in ipairs(list:attributeValue("AXChildren") or {}) do
        if c:attributeValue("AXTitle") == name then return c end
    end
    return nil
end

-- Press one entry under the Dock item's Options submenu ("All Desktops",
-- "This Desktop", "None"). Returns true if it was pressed.
function wl.dockAssign(name, label)
    local item = wl.dockItem(name)
    if not item then return false, "not in Dock" end
    item:performAction("AXShowMenu")
    hs.timer.usleep(400000)
    local menu = (item:attributeValue("AXChildren") or {})[1]
    if not menu then return false, "menu didn't open" end
    local opts
    for _, m in ipairs(menu:attributeValue("AXChildren") or {}) do
        if m:attributeValue("AXTitle") == "Options" then opts = m break end
    end
    local sub = opts and (opts:attributeValue("AXChildren") or {})[1]
    if not sub then
        hs.eventtap.keyStroke({}, "escape", 0)
        return false, "no Options submenu"
    end
    for _, m in ipairs(sub:attributeValue("AXChildren") or {}) do
        if m:attributeValue("AXTitle") == label then
            m:performAction("AXPress")
            hs.timer.usleep(250000)
            return true
        end
    end
    hs.eventtap.keyStroke({}, "escape", 0)
    return false, label .. " not offered"
end

-- The manual All Desktops fix, automated: un-assign, then re-assign.
-- "None" rather than "This Desktop" as the intermediate, so a failure halfway
-- through leaves the app unassigned rather than nailed to the desktop you
-- happened to be standing on.
function wl.repin(name)
    local ok, err = wl.dockAssign(name, "None")
    if not ok then return false, err end
    hs.timer.usleep(300000)
    return wl.dockAssign(name, "All Desktops")
end

-- Move a visible window to the desktop it belongs on. Immediate, and unlike the
-- Dock route it needs no desktop switching or menus.
local function moveToDesktop(win, n)
    local _, ids = wl.spaceIndex()
    if not ids[n] then return false end
    return hs.spaces.moveWindowToSpace(win, ids[n]) and true or false
end

-- Repair what is wrong. opts:
--   quiet   skip the "nothing to do" alert
--   force   act on every assignment, not just the drifted ones
--   dock    also write the Dock's numbered "This Desktop" assignments, which
--           means walking the desktops (/fixAssign?force=1&dock=1 does this;
--           the automatic post-KVM pass does not, so it never steals your
--           desktop)
--   then_   run this when the repair finishes
function wl.log(fmt, ...)
    hs.printf("[wl] " .. fmt, ...)
end

function wl.fixAssign(opts)
    opts = opts or {}
    local finish = function(msg)
        wl.log("fixAssign done: %s", msg or "nothing to report")
        if msg and not opts.quiet then hs.alert.show(msg) end
        if opts.then_ then opts.then_() end
    end

    local want = wl.assignMap()
    local broken = wl.brokenAssign()

    -- Pass 1: shove misplaced numbered windows onto their desktop. No menus.
    local moved = {}
    for _, b in ipairs(broken) do
        if b.want ~= "all" then
            for _, win in ipairs(currentWindows()) do
                if win:application():name() == b.app then
                    if moveToDesktop(win, b.want) then moved[#moved + 1] = b.app end
                    break
                end
            end
        end
    end

    -- Pass 2: the All Desktops un-pin / re-pin cycle, one app per timer tick so
    -- Hammerspoon stays responsive through the menu work.
    local todo = {}
    if opts.force then
        for app, w in pairs(want) do if w == "all" then todo[#todo + 1] = app end end
        table.sort(todo)
    else
        for _, b in ipairs(broken) do if b.want == "all" then todo[#todo + 1] = b.app end end
    end

    wl.log("fixAssign force=%s dock=%s broken=%d moved=%d repin=%d",
        tostring(opts.force), tostring(opts.dock), #broken, #moved, #todo)
    if #todo == 0 and #moved == 0 and not opts.dock then
        return finish("Desktop assignments all healthy")
    end
    if #todo > 0 then
        hs.alert.show("Re-pinning All Desktops: " .. table.concat(todo, ", "))
    end

    local i, fixed = 0, {}
    local function step()
        i = i + 1
        local name = todo[i]
        if not name then
            local bits = {}
            if #fixed > 0 then bits[#bits + 1] = #fixed .. " re-pinned" end
            if #moved > 0 then bits[#bits + 1] = #moved .. " moved" end
            if opts.dock then
                return wl.assignDesktops(function()
                    finish((#bits > 0 and table.concat(bits, ", ") .. ", " or "") .. "assignments written")
                end)
            end
            return finish(#bits > 0 and table.concat(bits, ", ") or nil)
        end
        local ok, err = wl.repin(name)
        wl.log("repin %s -> %s", name, ok and "ok" or tostring(err))
        if ok then fixed[#fixed + 1] = name end
        wl.after(0.2, step)
    end
    wl.after(0, step)
end

-- Write the Dock's numbered assignments. macOS resolves "This Desktop" against
-- the desktop you are standing on, so this walks them.
function wl.assignDesktops(done)
    local byDesktop = {}
    for app, w in pairs(wl.assignMap()) do
        if w ~= "all" then
            local n = tonumber(w)
            byDesktop[n] = byDesktop[n] or {}
            table.insert(byDesktop[n], app)
        end
    end
    local any = false
    for _ in pairs(byDesktop) do any = true break end
    if not any then if done then done() end return end
    for _, list in pairs(byDesktop) do table.sort(list) end

    wl.walk(function(i)
        for _, app in ipairs(byDesktop[i] or {}) do
            local ok, err = wl.dockAssign(app, "This Desktop")
            wl.log("assign %s -> desktop %d: %s", app, i, ok and "ok" or tostring(err))
        end
    end, done)
end

-- Auto-repair after a display change, which is what the KVM flip looks like
-- from here. Debounced: a KVM switch fires several screen events in a row, and
-- the windows need a moment to settle before windowSpaces() tells the truth.
-- Deliberately without dock=true: this fires on its own, and walking the
-- desktops underneath you unprompted would be obnoxious.
wl.screenWatcher = hs.screen.watcher.new(function()
    if wl._assignTimer then wl._assignTimer:stop() end
    wl._assignTimer = hs.timer.doAfter(5, function()
        wl.fixAssign({ quiet = true })
    end)
end)
wl.screenWatcher:start()

----------Visual editor + HTTP control----------
-- The JSON is a pain to hand-edit, so serve a drag-and-drop editor for it off
-- the same local HTTP server the Stream Deck already talks to. The page is a
-- plain file in the repo next to this config; it GETs /state, you drag windows
-- around against correctly-proportioned screen outlines, and it POSTs /state
-- back. Nothing leaves the machine: the listener is bound to localhost.

local function urldecode(s)
    return (s:gsub("+", " "):gsub("%%(%x%x)", function(h) return string.char(tonumber(h, 16)) end))
end

local function parseQuery(path)
    local q = {}
    local qs = path:match("%?(.*)$")
    for k, v in (qs or ""):gmatch("([^&=]+)=([^&]*)") do q[urldecode(k)] = urldecode(v) end
    return path:match("^([^?]*)") or path, q
end

local JSON_HDR = { ["Content-Type"] = "application/json" }

-- Everything the editor needs to draw: saved layouts, real screen proportions,
-- which desktop you're standing on, and what's on it right now.
function wl.state()
    local doc = wl.loadAll()
    local spaces = {}
    for k, v in pairs(doc) do
        if tostring(k):match("^%d+$") and type(v) == "table" then spaces[tostring(k)] = v end
    end
    -- Only the orientations attached now; the editor draws a pane per entry.
    local screens = {}
    for _, orientation in ipairs({ "portrait", "landscape" }) do
        local s = wl.screenFor(orientation)
        if s then
            local f = s:frame()
            screens[orientation] = { w = f.w, h = f.h }
        end
    end
    local idx, ids = wl.spaceIndex()
    local pos = {}
    for i, id in ipairs(ids) do pos[id] = i end
    local live = {}
    for _, win in ipairs(currentWindows()) do
        local e = entryFor(win)
        e.title = wl.titleOf(win)
        local sp = hs.spaces.windowSpaces(win) or {}
        e.on = (#sp >= #ids and "all") or (#sp == 1 and pos[sp[1]]) or nil
        live[#live + 1] = e
    end
    return {
        spaces = spaces,
        shared = doc.all or {},
        assign = doc.assign or {},
        screens = screens,
        activeSpace = idx and tostring(idx) or nil,
        spaceCount = #ids,
        live = live,
        broken = wl.brokenAssign(),
        file = wl.file(),
        displays = wl.displaySet(),
        known = wl.hasLayout(),
    }
end

function wl.editorURL() return "http://localhost:" .. wl.PORT .. "/editor" end

function wl.openEditor()
    hs.urlevent.openURL(wl.editorURL())
end

wl.server = hs.httpserver.new(false, false)
pcall(function() wl.server:setInterface("localhost") end)
wl.server:setPort(wl.PORT)
-- The real handler. Kept separate from setCallback so a mistake in here returns
-- a 500 with the message instead of Hammerspoon logging "an error occurred
-- during callback handling" and the browser seeing an empty reply.
function wl.handle(method, rawPath, headers, body)
    local path, q = parseQuery(rawPath)

    if path == "/editor" or path == "/" then
        local f = io.open(wl.dir() .. "window_layout_editor.html", "r")
        if not f then return "editor html missing next to init.lua", 404, {} end
        local html = f:read("*a")
        f:close()
        return html, 200, { ["Content-Type"] = "text/html; charset=utf-8" }
    end

    if path == "/state" and method == "GET" then
        return hs.json.encode(wl.state()), 200, JSON_HDR
    end

    if path == "/state" and method == "POST" then
        local incoming = hs.json.decode(body or "")
        if type(incoming) ~= "table" or type(incoming.spaces) ~= "table" then
            return hs.json.encode({ ok = false, error = "expected {spaces:{}, shared:[], assign:{}}" }), 400, JSON_HDR
        end
        local doc = {}
        for k, v in pairs(incoming.spaces) do doc[tostring(k)] = v end
        doc.all = incoming.shared or wl.loadAll().all or {}
        doc.assign = incoming.assign or wl.assignMap()
        local ok = wl.saveAll(doc)
        return hs.json.encode({ ok = ok, file = wl.file() }), ok and 200 or 500, JSON_HDR
    end

    -- Actions. Deferred by a tick so the browser gets its reply before
    -- Hammerspoon starts throwing windows around.
    local actions = {
        ["/applyLayouts"] = function() wl.applyAll() end,
        ["/apply"]        = function() wl.apply(q.space or wl.currentKey("apply")) end,
        ["/snapshot"]     = function() wl.snapshot(q.space) end,
        ["/snapshotApp"]  = function() wl.snapshotApp(q.app, q.space) end,
        ["/gather"]       = function() wl.gatherHere() end,
        ["/pull"]         = function() wl.pull() end,
        ["/fixAssign"]    = function() wl.fixAssign({ force = q.force == "1", dock = q.dock == "1" }) end,
        ["/learnAssign"]  = function() wl.learnAssign() end,
        ["/reload"]       = function() hs.reload() end,
    }
    local fn = actions[path]
    if fn then
        wl.after(0, fn)
        return hs.json.encode({ ok = true, action = path }), 200, JSON_HDR
    end

    return hs.json.encode({ ok = false, error = "unknown endpoint " .. path }), 404, JSON_HDR
end

wl.server:setCallback(function(method, path, headers, body)
    local ok, a, b, c = pcall(wl.handle, method, path, headers, body)
    if ok then return a, b, c end
    hs.printf("wl.handle error: %s", tostring(a))
    return hs.json.encode({ ok = false, error = tostring(a) }), 500, JSON_HDR
end)
wl.server:start()

----------Bindings----------
-- Stream Deck note: the Elgato Website action silently drops custom URL schemes
-- (hammerspoon://... never arrives, tested with both "Open with" options), but
-- its "GET request in background" mode does a real HTTP GET — so point keys at
-- http://localhost:21212/<action> with Open with: "GET request in background".
hs.hotkey.bind({"ctrl", "shift"}, "l", wl.applyAll)
-- Only applying everything gets a key. The rest stay reachable through the
-- editor, the HTTP endpoints above and hs -c; uncomment a line to put one back
-- (and its row in hotkeyRef).
-- hs.hotkey.bind({"ctrl", "shift"}, "a", wl.applyHere)
-- hs.hotkey.bind({"ctrl", "shift"}, "s", function() wl.snapshot() end)
-- hs.hotkey.bind({"ctrl", "shift"}, "w", function() wl.snapshotApp() end)
-- hs.hotkey.bind({"ctrl", "shift"}, "e", wl.openEditor)
-- hs.hotkey.bind({"ctrl", "shift"}, "p", function() wl.fixAssign({ force = true, dock = true }) end)
-- hs.hotkey.bind({"ctrl", "shift"}, "g", wl.gatherHere)
hs.urlevent.bind("applyLayouts", wl.applyAll)
