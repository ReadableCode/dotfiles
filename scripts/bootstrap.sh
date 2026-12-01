#!/bin/bash
# Bare machine -> cloned, synced, deployed, packages installed.
#
# Covers macOS, Linux, WSL and Termux. Every step is idempotent, so this doubles
# as a repair tool: a second run on a working machine should change nothing.
#
# From a bare machine (as an argument, never piped into bash: the script asks
# questions, and a piped script reads its own text as the answers):
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/ReadableCode/dotfiles/master/scripts/bootstrap.sh)" bootstrap
#
# From an existing clone:
#   bash scripts/bootstrap.sh --dry-run
#
# Options:
#   --credentials URL   clone this credentials repo (repeatable). These are ssh
#                       working repos on specific machines, so the URLs are not
#                       stored here - see notes/cloning_credentials_repos.md in the
#                       personal credentials repo for the list.
#   --root DIR          repos root (default: $HOME/GitHub, or $HOME/GitHubWSL if
#                       that already exists and $HOME/GitHub does not)
#   --dry-run           report what would happen and change nothing
#   --yes               never prompt
#   --skip-apps         skip the package install step
#   --only STEP         run one dependency step and exit, to install a tool on
#                       demand instead of bootstrapping a whole machine.
#                       `--list-steps` names what it accepts. refresh_machine
#                       uses this when a step's `needs` is missing, so a tool
#                       has one installer and not two.
#   --list-steps        print the steps --only accepts, one per line
#   --help

set -o pipefail

DOTFILES_URL="git@github.com:ReadableCode/dotfiles.git"

DRY_RUN=""
ASSUME_YES=""
SKIP_APPS=""
REPOS_ROOT=""
CREDENTIALS_URLS=""
ONLY_STEP=""
# What --only accepts; each name has an ensure_<name> function below.
ONLY_STEPS="git uv claude"
MANUAL_NOTES=""

# %%
# Output helpers #

if [ -t 1 ] && [ -z "$NO_COLOR" ]; then
    C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_GREEN=$'\033[32m'
    C_YELLOW=$'\033[33m'; C_RED=$'\033[31m'; C_CYAN=$'\033[36m'
else
    C_RESET=""; C_BOLD=""; C_GREEN=""; C_YELLOW=""; C_RED=""; C_CYAN=""
fi

step() { printf '\n%s==> %s%s\n' "$C_BOLD$C_CYAN" "$*" "$C_RESET"; }
ok()   { printf '    %sok%s      %s\n' "$C_GREEN" "$C_RESET" "$*"; }
skip() { printf '    %sskip%s    %s\n' "$C_GREEN" "$C_RESET" "$*"; }
todo() { printf '    %swould%s   %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
warn() { printf '    %swarn%s    %s\n' "$C_YELLOW" "$C_RESET" "$*"; }
fail() { printf '    %sfail%s    %s\n' "$C_RED" "$C_RESET" "$*" >&2; }

have() { command -v "$1" >/dev/null 2>&1; }

note_manual() { MANUAL_NOTES="$MANUAL_NOTES$1
"; }

# Run a command unless this is a dry run. Prints what it is about to do.
run() {
    if [ -n "$DRY_RUN" ]; then
        todo "$*"
        return 0
    fi
    "$@"
}

confirm() {
    [ -n "$ASSUME_YES" ] && return 0
    [ -n "$DRY_RUN" ] && return 0
    printf '    %s [y/N] ' "$1"
    read -r reply
    case "$reply" in [Yy]*) return 0 ;; *) return 1 ;; esac
}

# %%
# Arguments #

while [ $# -gt 0 ]; do
    case "$1" in
        --credentials) CREDENTIALS_URLS="$CREDENTIALS_URLS $2"; shift 2 ;;
        --root)        REPOS_ROOT="$2"; shift 2 ;;
        --dry-run)     DRY_RUN=1; shift ;;
        --yes|-y)      ASSUME_YES=1; shift ;;
        --skip-apps)   SKIP_APPS=1; shift ;;
        --only)        ONLY_STEP="$2"; shift 2 ;;
        --list-steps)  printf '%s\n' $ONLY_STEPS; exit 0 ;;
        --help|-h)     sed -n '2,31p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *)             fail "unknown option: $1"; exit 2 ;;
    esac
done

# %%
# Platform #

detect_platform() {
    if [ -n "$TERMUX_VERSION" ] || [ -d /data/data/com.termux ]; then
        echo termux
    elif [ "$(uname)" = "Darwin" ]; then
        echo mac
    elif [ "$(uname)" = "Linux" ]; then
        if grep -qi microsoft /proc/version 2>/dev/null; then echo wsl; else echo linux; fi
    else
        echo unsupported
    fi
}

PLATFORM="$(detect_platform)"

step "Platform"
if [ "$PLATFORM" = "unsupported" ]; then
    fail "unsupported platform: $(uname). Use scripts/bootstrap.ps1 on Windows."
    exit 1
fi
ok "$PLATFORM ($(uname -s) $(uname -m))"
[ -n "$DRY_RUN" ] && warn "dry run: nothing will be changed"

# %%
# Dependency steps #
#
# One implementation per tool, called both by the linear run below and by
# `--only <tool>`. The second entrypoint is why refresh_machine can offer to
# install a missing `needs` without carrying its own copy of the command: a tool
# this repo's tooling depends on is installed HERE or nowhere.
#
# The dispatch sits above every step that changes the machine, so `--only uv` on
# a Pi does not also reach the package-manager or clone steps.

ensure_git() {
    if have git; then
        skip "git present ($(git --version))"
        return 0
    fi
    warn "git missing"
    case "$PLATFORM" in
        mac)        run brew install git ;;
        linux|wsl)  run sudo apt update && run sudo apt install -y git ;;
        termux)     run pkg install -y git ;;
    esac
}

ensure_uv() {
    if have uv; then
        skip "uv present ($(uv --version 2>/dev/null))"
        return 0
    fi
    if [ "$PLATFORM" = "termux" ]; then
        # termux packages uv (pkg install uv), but this script has never set up
        # the src/ tooling there, so those steps are skipped instead of failing.
        warn "uv is not set up on termux by this script - skipping the python steps"
        note_manual "termux: src/ tooling (clone_repos, deploy_configs) needs uv and is not run here; the app installer reads its list through uv too"
        return 0
    fi
    warn "uv missing"
    # INSTALLER_NO_MODIFY_PATH: without it the installer appends a PATH line to
    # ~/.bashrc, and that file is a SYMLINK INTO THIS REPO, so it writes through
    # into tracked application_configs/bash/.bashrc and the checkout goes dirty -
    # which then blocks every future `git pull --ff-only` on that machine. Found
    # on two Pis whose checkouts had been stuck for a year for exactly this
    # reason. The line is redundant anyway: .bashrc already puts ~/.local/bin on
    # PATH itself.
    if confirm "install uv?"; then
        run sh -c 'curl -LsSf https://astral.sh/uv/install.sh | env INSTALLER_NO_MODIFY_PATH=1 sh'
        [ -x "$HOME/.local/bin/uv" ] && PATH="$HOME/.local/bin:$PATH"
    else
        note_manual "install uv: curl -LsSf https://astral.sh/uv/install.sh | env INSTALLER_NO_MODIFY_PATH=1 sh"
    fi
}

ensure_claude() {
    if have claude; then
        skip "claude present ($(claude --version 2>/dev/null))"
        return 0
    fi
    case "$PLATFORM" in
        mac)
            # The cask claude-code@latest in the app lists tracks the same channel.
            warn "claude missing - install_mac_apps.sh (cask claude-code@latest) owns it on mac"
            return 0 ;;
        termux)
            warn "claude has no termux build - skipping"
            return 0 ;;
    esac
    warn "claude missing"
    # Anthropic's own installer, not apt or a snap: those repackage releases
    # days late and T3 Code rejects a stale claude outright. It self-updates on
    # launch. ~/.local/bin is on PATH here already (see ensure_uv), so the
    # installer has no reason to touch the rc files that symlink into this repo.
    if confirm "install claude code?"; then
        run sh -c 'curl -fsSL https://claude.ai/install.sh | bash'
        [ -x "$HOME/.local/bin/claude" ] && PATH="$HOME/.local/bin:$PATH"
    else
        note_manual "install claude code: curl -fsSL https://claude.ai/install.sh | bash"
    fi
}

if [ -n "$ONLY_STEP" ]; then
    case " $ONLY_STEPS " in
        *" $ONLY_STEP "*)
            step "$ONLY_STEP"
            "ensure_$ONLY_STEP" || exit 1
            if [ -z "$DRY_RUN" ] && ! have "$ONLY_STEP"; then
                fail "$ONLY_STEP is still not on PATH"
                exit 1
            fi
            exit 0
            ;;
        *)
            fail "--only takes one of: $ONLY_STEPS"
            exit 2
            ;;
    esac
fi

# %%
# Repos root #

step "Repos root"
if [ -z "$REPOS_ROOT" ]; then
    # Task 03 keeps GitHubWSL as a legacy root; use it only if it already exists
    # and the standard root does not, so no machine gets migrated by surprise.
    if [ ! -d "$HOME/GitHub" ] && [ -d "$HOME/GitHubWSL" ]; then
        REPOS_ROOT="$HOME/GitHubWSL"
    else
        REPOS_ROOT="$HOME/GitHub"
    fi
fi
if [ -d "$REPOS_ROOT" ]; then
    skip "$REPOS_ROOT exists"
else
    run mkdir -p "$REPOS_ROOT" && ok "created $REPOS_ROOT"
fi
DOTFILES_DIR="$REPOS_ROOT/dotfiles"

# %%
# Prerequisites #


step "Package manager"
case "$PLATFORM" in
    mac)
        if have brew; then
            skip "homebrew present ($(brew --version 2>/dev/null | head -1))"
        else
            warn "homebrew missing"
            if confirm "install homebrew?"; then
                run /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
                # Apple silicon puts brew outside the default PATH until a shell restart.
                [ -x /opt/homebrew/bin/brew ] && eval "$(/opt/homebrew/bin/brew shellenv)"
            else
                note_manual "install homebrew: https://brew.sh"
            fi
        fi
        ;;
    linux|wsl)
        if have apt; then
            skip "apt present"
        elif have dnf; then
            skip "dnf present (fedora family)"
        else
            warn "neither apt nor dnf found - packages will be skipped"
        fi
        ;;
    termux)
        if have pkg; then skip "pkg present"; else fail "pkg not found in termux"; fi
        ;;
esac

step "git"
ensure_git

step "uv"
ensure_uv

step "claude"
ensure_claude

# %%
# dotfiles #

step "dotfiles clone"
if [ -d "$DOTFILES_DIR/.git" ]; then
    skip "$DOTFILES_DIR already cloned"
else
    # Over ssh, so the checkout can push: the setup guide registers this
    # machine's key with GitHub before bootstrap runs. accept-new records
    # GitHub's host key on first contact instead of prompting for it.
    run env GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=accept-new" git clone "$DOTFILES_URL" "$DOTFILES_DIR" || {
        fail "could not clone dotfiles over ssh: this machine's key must be registered with GitHub first (its setup guide's key step)"
        exit 1
    }
    ok "cloned dotfiles"
fi

# %%
# Credentials repos #

step "Credentials repos"
found_any=""
for dir in "$REPOS_ROOT"/*_credentials; do
    [ -d "$dir/.git" ] || continue
    skip "$(basename "$dir") already cloned"
    found_any=1
done

for url in $CREDENTIALS_URLS; do
    name="$(basename "$url" .git)"
    if [ -d "$REPOS_ROOT/$name/.git" ]; then
        continue
    fi
    run git clone "$url" "$REPOS_ROOT/$name" && ok "cloned $name"
    found_any=1
done

if [ -z "$found_any" ] && [ -z "$CREDENTIALS_URLS" ]; then
    warn "no credentials repo cloned - configs and repo lists that ride them will be missing"
    note_manual "clone your credentials repo(s): bootstrap.sh --credentials <ssh-url> (see notes/cloning_credentials_repos.md)"
fi

# %%
# Python tooling #

# The read-only reports (clone_repos --list, deploy_configs status) are run for
# real even in a dry run - that report is the point of the dry run.
uv_ready() {
    if ! have uv; then
        warn "skipped (uv unavailable)"
        return 1
    fi
    if [ ! -d "$DOTFILES_DIR" ]; then
        warn "skipped (no dotfiles clone yet)"
        return 1
    fi
    return 0
}

step "Dependencies"
if uv_ready; then
    if [ -n "$DRY_RUN" ]; then
        todo "uv sync (in $DOTFILES_DIR)"
    elif ( cd "$DOTFILES_DIR" && uv sync ); then
        ok "dependencies synced"
    else
        fail "uv sync failed - the steps below will not work"
    fi
fi

step "Sibling repos"
if uv_ready; then
    if [ -n "$DRY_RUN" ]; then
        ( cd "$DOTFILES_DIR" && uv run python src/clone_repos.py --list ) || warn "could not list repos (are deps synced?)"
    elif ! ( cd "$DOTFILES_DIR" && uv run python src/clone_repos.py ${ASSUME_YES:+--yes} ); then
        fail "clone_repos failed - sibling repos may be missing"
    fi
fi

step "Python environments"
if uv_ready; then
    if [ -n "$DRY_RUN" ]; then
        ( cd "$DOTFILES_DIR" && uv run python src/sync_python_envs.py --list ) || warn "could not list uv projects (are deps synced?)"
    elif ! ( cd "$DOTFILES_DIR" && uv run python src/sync_python_envs.py ); then
        fail "some uv projects did not sync (listed above)"
    fi
fi

step "Deploy configs"
if uv_ready; then
    if [ -n "$DRY_RUN" ]; then
        # status exits non-zero when there is drift; that is a report, not a failure.
        ( cd "$DOTFILES_DIR" && uv run python src/deploy_configs.py status ) || true
    else
        ( cd "$DOTFILES_DIR" && uv run python src/deploy_configs.py ) &&
            ( cd "$DOTFILES_DIR" && uv run python src/deploy_configs.py status ) || true
    fi
fi

# %%
# Packages #

step "Packages"
if [ -n "$SKIP_APPS" ]; then
    skip "--skip-apps given"
else
    installers=""
    case "$PLATFORM" in
        mac)    installers="install_mac_apps.sh" ;;
        wsl)    installers="install_linux_apps.sh" ;;
        termux) installers="install_android_termux_apps.sh" ;;
        linux)
            # Debian and Fedora families take different lists; flatpak is separate
            # again and only runs where it is actually installed.
            if have apt; then installers="install_linux_apps.sh"; fi
            if have dnf; then installers="$installers install_linux_apps_dnf.sh"; fi
            if have flatpak; then installers="$installers install_linux_apps_flatpak.sh"; fi
            [ -z "$installers" ] && warn "no supported package manager found"
            ;;
    esac

    for installer in $installers; do
        installer_path="$DOTFILES_DIR/scripts/$installer"
        if [ ! -f "$installer_path" ]; then
            fail "installer not found: $installer_path (is this clone up to date?)"
            continue
        fi
        # ASSUME_YES only when the caller asked for it; otherwise the installer's
        # own per-app questions still give a chance to deselect.
        if [ -n "$DRY_RUN" ]; then
            DRY_RUN=1 ASSUME_YES=1 bash "$installer_path"
        else
            ASSUME_YES="$ASSUME_YES" bash "$installer_path"
        fi
    done
fi

# %%
# Go toolchain #

# The app lists carry go, so on most platforms the step above already installed
# it. This one is the guarantee: it also covers --skip-apps, a machine whose
# package manager has no go, and a distro package too old to build go_apps/*.
step "go"
ENSURE_GO="$DOTFILES_DIR/scripts/ensure_go.sh"
if [ ! -f "$ENSURE_GO" ]; then
    fail "not found: $ENSURE_GO (is this clone up to date?)"
elif [ -n "$DRY_RUN" ]; then
    if go_path="$(bash "$ENSURE_GO" --check --quiet)"; then
        skip "go present ($go_path)"
    else
        todo "install a go toolchain"
    fi
elif go_path="$(bash "$ENSURE_GO")"; then
    ok "go ready ($go_path)"
else
    warn "no go toolchain - the go_apps cannot be built"
    note_manual "install go by hand: docs/setup_go.md"
fi

# %%
# What is left #

step "Still manual"
case "$PLATFORM" in
    mac)
        note_manual "app_lists/mac_apps_non_brew.md: Logitech vendor installers, App Store apps"
        ;;
    linux|wsl)
        note_manual "app_lists/linux_apps_non_apt.md: uv script, VS Code dnf repo, flatpak apps"
        ;;
esac
note_manual "OS settings (keyboard, display, power) are not managed - see the docs/setup_*_workstation.md guide for this platform"

if [ -z "$MANUAL_NOTES" ]; then
    ok "nothing outstanding"
else
    printf '%s' "$MANUAL_NOTES" | while IFS= read -r line; do
        [ -n "$line" ] && printf '    %s-%s %s\n' "$C_YELLOW" "$C_RESET" "$line"
    done
fi

step "Done"
if [ -n "$DRY_RUN" ]; then
    ok "dry run complete - re-run without --dry-run to apply"
else
    ok "bootstrap complete. Open a new shell to pick up the deployed shell config."
fi
