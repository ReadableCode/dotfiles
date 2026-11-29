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

- Logi Options
- Logitech G Hub

## App Store apps

- WireGuard
- GLKVM

## Xcode (MacBookProM5 and Fuji)

Xcode-beta and its iOS and watchOS simulator runtimes, for building iPhone,
iPad and Apple Watch apps. Installed on MacBookProM5 and Fuji, the two Macs
with the internal space for it: Envy and any other Mac keep only the Command
Line Tools Homebrew brings. Steps and the reason for the scope in
`docs/setup_xcode_beta.md`.
