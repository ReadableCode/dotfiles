# Bare Windows machine -> cloned, synced, deployed, packages installed.
#
# Every step is idempotent, so this doubles as a repair tool: a second run on a
# working machine should change nothing.
#
# From a bare machine (elevated PowerShell):
#   iwr -useb https://raw.githubusercontent.com/ReadableCode/dotfiles/master/scripts/bootstrap.ps1 | iex
#
# From an existing clone:
#   .\scripts\bootstrap.ps1 -DryRun
#
# Parameters:
#   -Credentials URL[]  clone these credentials repos. They are ssh working repos on
#                       specific machines, so the URLs are not stored here - see
#                       cloning_credentials_repos.md in the personal credentials repo.
#   -Root DIR           repos root (default: $HOME\GitHub)
#   -DryRun             report what would happen and change nothing
#   -AssumeYes          never prompt
#   -SkipApps           skip the package install step
#   -Only TOOL          install one tool (git, uv or claude) and exit, without
#                       touching anything else; refresh_machine.py offers this
#                       when a step needs a tool the machine lacks

param(
    [string[]]$Credentials = @(),
    [string]$Root,
    [switch]$DryRun,
    [switch]$AssumeYes,
    [switch]$SkipApps,
    [ValidateSet('git', 'uv', 'claude')]
    [string]$Only
)

$DotfilesUrl = 'git@github.com:ReadableCode/dotfiles.git'
$script:ManualNotes = @()

# %%
# Output helpers #

function Write-Step { param($m) Write-Host "`n==> $m" -ForegroundColor Cyan }
function Write-Ok   { param($m) Write-Host "    ok      $m" -ForegroundColor Green }
function Write-Skip { param($m) Write-Host "    skip    $m" -ForegroundColor Green }
function Write-Todo { param($m) Write-Host "    would   $m" -ForegroundColor Yellow }
function Write-Warn { param($m) Write-Host "    warn    $m" -ForegroundColor Yellow }
function Write-Fail { param($m) Write-Host "    fail    $m" -ForegroundColor Red }
function Add-Manual { param($m) $script:ManualNotes += $m }

function Confirm-Step {
    param($Question)
    if ($AssumeYes -or $DryRun) { return $true }
    $answer = Read-Host "    $Question [y/N]"
    return $answer -match '^\s*[Yy]'
}

function Test-Have { param($Name) return [bool](Get-Command $Name -ErrorAction SilentlyContinue) }

function Test-Elevated {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$identity).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# %%
# Tool steps #

# Each is idempotent: present means skip. The full run calls them in order
# below; -Only calls one and exits before anything else changes.

function Install-GitTool {
    Write-Step "git"
    if (Test-Have git) {
        Write-Skip "git present ($(git --version))"
    } elseif ($DryRun) {
        Write-Todo "winget install --id Git.Git"
    } elseif (Test-Have winget) {
        winget install --id Git.Git --exact --accept-package-agreements --accept-source-agreements
    } else {
        Write-Fail "cannot install git without winget"
    }
}

# From Chocolatey, whose app list names uv and whose upgrades keep it current.
# uv's own installer would put a second copy in ~\.local\bin that nothing
# upgrades (deploy_removals.yaml retires the ones it left).
function Install-UvTool {
    Write-Step "uv"
    if (Test-Have uv) {
        Write-Skip "uv present ($(uv --version))"
    } elseif ($DryRun) {
        Write-Todo "choco install uv"
    } elseif (-not (Test-Have choco)) {
        Write-Fail "cannot install uv without chocolatey - run the whole bootstrap from an elevated PowerShell"
    } elseif (-not (Test-Elevated)) {
        Write-Fail "cannot install uv from this shell - chocolatey needs an elevated PowerShell"
    } elseif (Confirm-Step "install uv?") {
        choco install uv -y --no-progress
    }
}

# Anthropic's own installer, not the choco or winget package: both repackage
# releases days late and T3 Code rejects a stale claude outright (see the
# claude_code_choco entry in app_removals.yaml). It self-updates on launch.
function Install-ClaudeTool {
    Write-Step "claude"
    if (Test-Have claude) {
        Write-Skip "claude present ($(claude --version))"
    } elseif ($DryRun) {
        Write-Todo "install claude code"
    } elseif (Confirm-Step "install claude code?") {
        Invoke-Expression (Invoke-RestMethod https://claude.ai/install.ps1)
        $claudeBin = Join-Path $HOME '.local\bin'
        if (Test-Path $claudeBin) { $env:PATH = "$claudeBin;$env:PATH" }
    }
}

if ($Only) {
    switch ($Only) {
        'git'    { Install-GitTool }
        'uv'     { Install-UvTool }
        'claude' { Install-ClaudeTool }
    }
    if (Test-Have $Only) { exit 0 }
    Write-Fail "$Only is still not on PATH"
    exit 1
}

# %%
# Environment #

Write-Step "Platform"
Write-Ok "windows $([System.Environment]::OSVersion.Version) / PowerShell $($PSVersionTable.PSVersion)"
if ($DryRun) { Write-Warn "dry run: nothing will be changed" }

$isAdmin = Test-Elevated
if ($isAdmin) {
    Write-Ok "elevated shell"
} else {
    # Say so now rather than failing halfway through the package step.
    Write-Warn "not elevated - chocolatey, uv and the choco package step cannot be installed"
    Add-Manual "re-run this script from an elevated PowerShell to install chocolatey, uv and the choco packages"
}

# deploy_configs.py falls back to hard links without Developer Mode, but symlinks
# are the intended result, so surface it here.
$devModeKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\AppModelUnlock'
$devMode = (Get-ItemProperty -Path $devModeKey -Name AllowDevelopmentWithoutDevLicense -ErrorAction SilentlyContinue).AllowDevelopmentWithoutDevLicense
if ($devMode -eq 1) {
    Write-Ok "developer mode on (symlinks available)"
} else {
    Write-Warn "developer mode off - deploy_configs will fall back to hard links"
    Add-Manual "enable Developer Mode (Settings > System > For developers) so configs deploy as symlinks"
}

# %%
# Repos root #

Write-Step "Repos root"
if (-not $Root) { $Root = Join-Path $HOME 'GitHub' }
if (Test-Path $Root) {
    Write-Skip "$Root exists"
} elseif ($DryRun) {
    Write-Todo "create $Root"
} else {
    New-Item -ItemType Directory -Force -Path $Root | Out-Null
    Write-Ok "created $Root"
}
$DotfilesDir = Join-Path $Root 'dotfiles'

# %%
# Prerequisites #

Write-Step "Package managers"
if (Test-Have winget) { Write-Skip "winget present" } else { Write-Warn "winget missing - install App Installer from the Microsoft Store"; Add-Manual "install winget (App Installer) from the Microsoft Store" }

if (Test-Have choco) {
    Write-Skip "chocolatey present"
} elseif (-not $isAdmin) {
    Write-Warn "chocolatey missing and shell is not elevated - skipping"
} elseif ($DryRun) {
    Write-Todo "install chocolatey"
} elseif (Confirm-Step "install chocolatey?") {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-Expression ((New-Object System.Net.WebClient).DownloadString('https://chocolatey.org/install.ps1'))
    Write-Ok "chocolatey installed"
}

Install-GitTool

Install-UvTool

Install-ClaudeTool

# %%
# dotfiles #

Write-Step "dotfiles clone"
if (Test-Path (Join-Path $DotfilesDir '.git')) {
    Write-Skip "$DotfilesDir already cloned"
} elseif ($DryRun) {
    Write-Todo "git clone $DotfilesUrl $DotfilesDir"
} else {
    # Over ssh, so the checkout can push: the setup guide registers this
    # machine's key with GitHub before bootstrap runs. accept-new records
    # GitHub's host key on first contact instead of prompting for it.
    $env:GIT_SSH_COMMAND = 'ssh -o StrictHostKeyChecking=accept-new'
    git clone $DotfilesUrl $DotfilesDir
    $cloneExit = $LASTEXITCODE
    Remove-Item Env:GIT_SSH_COMMAND
    if ($cloneExit -ne 0) { Write-Fail "could not clone dotfiles over ssh: this machine's key must be registered with GitHub first (its setup guide's key step)"; exit 1 }
    Write-Ok "cloned dotfiles"
}

# %%
# Credentials repos #

Write-Step "Credentials repos"
$foundAny = $false
Get-ChildItem -Path $Root -Directory -Filter '*_credentials' -ErrorAction SilentlyContinue | ForEach-Object {
    if (Test-Path (Join-Path $_.FullName '.git')) { Write-Skip "$($_.Name) already cloned"; $foundAny = $true }
}
foreach ($url in $Credentials) {
    $name = [IO.Path]::GetFileNameWithoutExtension($url)
    $dest = Join-Path $Root $name
    if (Test-Path (Join-Path $dest '.git')) { continue }
    if ($DryRun) { Write-Todo "git clone $url $dest" } else { git clone $url $dest; Write-Ok "cloned $name" }
    $foundAny = $true
}
if (-not $foundAny -and $Credentials.Count -eq 0) {
    Write-Warn "no credentials repo cloned - configs and repo lists that ride them will be missing"
    Add-Manual "clone your credentials repo(s): bootstrap.ps1 -Credentials <ssh-url> (see cloning_credentials_repos.md)"
}

# %%
# Python tooling #

function Test-UvReady {
    if (-not (Test-Have uv)) { Write-Warn "skipped (uv unavailable)"; return $false }
    if (-not (Test-Path $DotfilesDir)) { Write-Warn "skipped (no dotfiles clone yet)"; return $false }
    return $true
}

Write-Step "Dependencies"
if (Test-UvReady) {
    if ($DryRun) {
        Write-Todo "uv sync (in $DotfilesDir)"
    } else {
        Push-Location $DotfilesDir; uv sync; Pop-Location
        if ($LASTEXITCODE -eq 0) { Write-Ok "dependencies synced" } else { Write-Fail "uv sync failed - the steps below will not work" }
    }
}

# The read-only reports are run for real even in a dry run - that report is the
# point of the dry run.
Write-Step "Sibling repos"
if (Test-UvReady) {
    Push-Location $DotfilesDir
    if ($DryRun) { uv run python src/clone_repos.py --list }
    elseif ($AssumeYes) { uv run python src/clone_repos.py --yes }
    else { uv run python src/clone_repos.py }
    if ($LASTEXITCODE -ne 0) {
        # In a dry run this usually just means dependencies are not synced yet.
        if ($DryRun) { Write-Warn "could not list repos (are dependencies synced?)" }
        else { Write-Fail "clone_repos failed - sibling repos may be missing" }
    }
    Pop-Location
}

Write-Step "Python environments"
if (Test-UvReady) {
    Push-Location $DotfilesDir
    if ($DryRun) { uv run python src/sync_python_envs.py --list }
    else { uv run python src/sync_python_envs.py }
    if ($LASTEXITCODE -ne 0) {
        if ($DryRun) { Write-Warn "could not list uv projects (are dependencies synced?)" }
        else { Write-Fail "some uv projects did not sync (listed above)" }
    }
    Pop-Location
}

Write-Step "Deploy configs"
if (Test-UvReady) {
    Push-Location $DotfilesDir
    # status exits non-zero when there is drift; that is a report, not a failure.
    if (-not $DryRun) { uv run python src/deploy_configs.py }
    uv run python src/deploy_configs.py status
    Pop-Location
}

# %%
# Packages #

Write-Step "Packages"
if ($SkipApps) {
    Write-Skip "-SkipApps given"
} elseif (-not (Test-Path $DotfilesDir)) {
    Write-Warn "skipped (no dotfiles clone yet)"
} else {
    $chocoScript = Join-Path $DotfilesDir 'scripts\install_windows_apps_with_chocolatey.ps1'
    $wingetScript = Join-Path $DotfilesDir 'scripts\install_windows_apps_with_winget.ps1'

    # Check before calling: a stale clone silently produced nothing here, because
    # invoking a missing script only writes to the error stream.
    if (-not (Test-Path $chocoScript)) {
        Write-Fail "installer not found: $chocoScript (is this clone up to date?)"
    } elseif (-not $isAdmin) {
        Write-Warn "choco packages skipped (needs an elevated shell)"
    } else {
        & $chocoScript -AssumeYes:$AssumeYes -DryRun:$DryRun
    }

    if (-not (Test-Path $wingetScript)) {
        Write-Fail "installer not found: $wingetScript (is this clone up to date?)"
    } else {
        & $wingetScript -AssumeYes:$AssumeYes -DryRun:$DryRun
    }
}

# %%
# Go toolchain #

# The choco list carries golang, so the step above usually already installed it.
# This one is the guarantee: it also covers -SkipApps and an unelevated shell,
# where the choco step is skipped but winget still works.
Write-Step "go"
$ensureGo = Join-Path $DotfilesDir 'scripts\ensure_go.ps1'
if (-not (Test-Path $ensureGo)) {
    Write-Fail "not found: $ensureGo (is this clone up to date?)"
} elseif ($DryRun) {
    $goPath = & $ensureGo -Check -Quiet
    if ($LASTEXITCODE -eq 0) { Write-Skip "go present ($goPath)" } else { Write-Todo "install a go toolchain" }
} else {
    $goPath = & $ensureGo
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "go ready ($goPath)"
    } else {
        Write-Warn "no go toolchain - the go_apps cannot be built"
        Add-Manual "install go by hand: docs/setup_go.md"
    }
}

# %%
# What is left #

Write-Step "Still manual"
Add-Manual "OS settings (keyboard, display, power) are not managed - see docs/setup_windows_workstation_personal.md"
if ($script:ManualNotes.Count -eq 0) {
    Write-Ok "nothing outstanding"
} else {
    $script:ManualNotes | ForEach-Object { Write-Host "    - $_" -ForegroundColor Yellow }
}

Write-Step "Done"
if ($DryRun) {
    Write-Ok "dry run complete - re-run without -DryRun to apply"
} else {
    Write-Ok "bootstrap complete. Open a new shell to pick up the deployed profile."
}
