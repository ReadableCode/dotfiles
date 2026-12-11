# macOS installs that are not a Homebrew list entry

Everything that *is* a plain Homebrew formula or cask lives in a list with an installer:

| List | Installer |
|------|-----------|
| `brew` and `cask` in `app_lists/base_app_lists.yaml` | `scripts/install_mac_apps.sh` |

What is left here needs a vendor installer or the App Store, neither of which a
package list can express. `scripts/bootstrap.sh` prints a pointer
to this file at the end of a run.

## Logitech apps

Installed from Logitech's own installers, not Homebrew:

- Logi Options+: <https://www.logitech.com/software/logi-options-plus.html>
- Logitech G HUB: <https://www.logitechg.com/innovation/g-hub.html>

## Claude Duet

Installed from Anthropic's own DMG, not Homebrew, until a cask exists:

- Claude Duet: <https://claude.com/download> (the macOS button)

When `brew search claude-duet` finds a cask, add it to the `cask:` list that
names `claude`, reinstall through Homebrew with `brew install --cask --force`
so it takes over the existing app, and drop this section.

## App Store apps

- WireGuard
- GLKVM

## Xcode (MacBookProM5 and Fuji)

Xcode and its iOS and watchOS simulator runtimes, for building iPhone, iPad
and Apple Watch apps: the release on a release macOS, the matching beta on a
beta macOS. Installed on MacBookProM5 and Fuji, the two Macs with the internal
space for it: Envy and any other Mac keep only the Command Line Tools Homebrew
brings. The steps are in `docs/setup_mac_workstation.md`, and the external-SSD
layout and the reason for the scope in `docs/setup_xcode_beta.md`.
