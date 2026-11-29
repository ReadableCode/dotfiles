# Setup Rust

## Setup on Linux

- Using apt

  - Open terminal and run the following commands:

  ```bash
  sudo apt update
  sudo apt install rustc cargo
  ```

## Setup on macOS

- Using Rustup

  - Open terminal and run the following command:

  ```bash
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
  ```

  - Follow the prompts to complete the installation.
  
  ```bash
  source "$HOME/.cargo/env"
  ```

## Setup on Windows

- Using WinGet

  - Open powershell as administrator and run:

  ```bash
  winget install -e --id Rustlang.Rustup
  winget install -e --id Microsoft.VisualStudio.2022.BuildTools --source winget --override "--add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --includeOptional"
  ```
  
  To finish installaion:
  - Visual Studio Build Tools window may open:
    - If it does:
      - select "Desktop Development with C++"
      - press Install
      - wait for installation to finish
      - close the window
    - If it does not:
      - open Visual Studio Installer
      - press Modify
      - check Desktop Development with C++
      - press Modify
  
  - Will need to close and reopen all VSCode windows to make sure the powershell window can access cargo and rustc.

## Setup on Locked-Down Windows (No Admin Rights)

Use this path when you can't run `winget`, can't install the Visual Studio
Build Tools, and can only write to your user profile. We install everything
under `C:\Users\<you>\userapps\rust` (the layout in
[setup_windows_portable_userapps.md](./setup_windows_portable_userapps.md)) and
use the **GNU toolchain** (which links against MinGW gcc) so we don't need MSVC
at all.

Prerequisite: MSYS2 (set it up by following [setup_msys2.md](./setup_msys2.md)) with the
`mingw-w64-x86_64-gcc` package from the `msys2` list in
[app_lists/base_app_lists.yaml](../app_lists/base_app_lists.yaml) installed:

```powershell
C:\msys64\usr\bin\bash.exe -lc "pacman -S --needed --noconfirm mingw-w64-x86_64-gcc"
```

The shared path mod block already adds `C:\msys64\mingw64\bin` to `PATH`,
which is where `gcc.exe` and `ld.exe` live.

### 1. Download the rustup installer

In PowerShell:

```powershell
$dest = "$env:USERPROFILE\userapps\rust"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Invoke-WebRequest `
  -Uri "https://static.rust-lang.org/rustup/dist/x86_64-pc-windows-gnu/rustup-init.exe" `
  -OutFile "$dest\rustup-init.exe"
```

### 2. Point rustup / cargo at userapps and install the GNU toolchain

`RUSTUP_HOME` and `CARGO_HOME` must be set **before** running `rustup-init` so
that the toolchain, registry cache, and installed binaries all land inside
`userapps` (the default is `%USERPROFILE%\.rustup` / `%USERPROFILE%\.cargo`,
which also works without admin but is less tidy).

```powershell
$env:RUSTUP_HOME = "$env:USERPROFILE\userapps\rust\rustup"
$env:CARGO_HOME  = "$env:USERPROFILE\userapps\rust\cargo"

& "$env:USERPROFILE\userapps\rust\rustup-init.exe" `
    -y `
    --no-modify-path `
    --default-host x86_64-pc-windows-gnu `
    --default-toolchain stable `
    --profile minimal
```

Flags explained:

- `-y` — accept defaults (no interactive prompts).
- `--no-modify-path` — don't touch the user `PATH` registry key; the
  PowerShell profile block below handles `PATH` instead.
- `--default-host x86_64-pc-windows-gnu` — install the GNU toolchain so
  builds use MinGW gcc/ld and don't require MSVC Build Tools.
- `--profile minimal` — skip docs/components we don't need on this machine.

### 3. Get it on PATH

Nothing to edit in this repo. `rust\cargo\bin`, `RUSTUP_HOME`, `CARGO_HOME`
and `CC=gcc` (so a crate with a `build.rs` that compiles C picks up MinGW) go in
the hostname-guarded block in that machine's context shard — see
[setup_windows_portable_userapps.md](./setup_windows_portable_userapps.md).
Pull the credentials repo on the machine and restart PowerShell.

The `RUSTUP_HOME` / `CARGO_HOME` you exported by hand in step 2 must match what
that block sets, or rustup installs into `userapps` and later sessions look for
the toolchain in `%USERPROFILE%` instead.

Close and reopen PowerShell (and VS Code), then verify with the commands in
the next section. If `cargo build` later complains about a missing linker,
double-check that `gcc.exe` resolves on `PATH` (`where.exe gcc`) — that's the
MSYS2 mingw64 link that replaces the MSVC `link.exe`.

## Testing and Finishing Installation

- If using VSCode, install the Rust extension by searching for `rust-analyzer` in the extensions tab.

- Close and reopen the terminal to make sure installation is successful and then run the folling commands to verify the versions of rustup and rustc:

  ```bash
  rustup --version
  rustc --version
  cargo --version
  ```

## Compile and Run a Rust Program with Rustc

- Create a new file with the `.rs` extension and write the following code:

  ```rust
  fn main() {
      println!("hello world!");
  }
  ```

- Compile the program using the following command:

  - This will create the compiled program in the same directory as the source file for the operating system you are using to compile it:

  ```bash
  rustc <filename>.rs
  ```

- Run the compiled program using the following command:

  - For Windows this will be a `.exe` file, for Linux it will be the same name as the file:
  
  ```bash
  ./<filename>
  ```

## Compile and Run a Rust Program with Cargo

- Create a new project using the following command:

  - This will create a new directory with the project name and the necessary files for a cargo project:

  ```bash
  cargo new <project_name>
  ```

- Navigate to the project directory and run the following command to  build the project:

  ```bash
  cargo build
  ```

- Run the project manually using the following command:

  ```bash
  cd target/debug
  ./<project_name>
  ```

- Or run the project using the following command:

  ```bash
  cargo run
  ```

## Checking and Formatting

- Run the following command to check without compiling:

  ```bash
  cargo check
  ```

- Run the following command to format the code:

  ```bash
  cargo fmt
  ```
