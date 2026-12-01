# Android Termux

Every step is written out here, in the order to do it, the same order as
[setup_mac_workstation.md](./setup_mac_workstation.md) where Termux has the
step. The sections after the steps are the detail they link to.

## On the phone

### 1. Set up storage

[Set up storage](#set-up-storage).

### 2. Turn on the ssh server

[Set up SSHD](#set-up-sshd). Termux listens on port 8022.

### 3. Authorize a set-up machine's key on it

Add the set-up machine's public key to `~/.ssh/authorized_keys` in Termux,
then check from the set-up machine that no password is asked:

```bash
ssh -p 8022 <user>@<phone address> uname -n
```

From here every terminal step below can be run from that machine over ssh.

### 4. Make its own ssh key and register it

In Termux. Press Enter at each prompt to accept the defaults:

```bash
ssh-keygen -t rsa -b 4096
cat ~/.ssh/id_rsa.pub
```

Register the public key (the line `cat` printed) with **GitHub**, from the
set-up machine, whose browser is already signed in. Print the key there with
`ssh -p 8022 <user>@<phone address> cat .ssh/id_rsa.pub`, then in its browser:
profile picture → Settings → SSH and GPG keys → New SSH key, paste it.
Bootstrap clones dotfiles over ssh with this key.

### 5. Run bootstrap

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/ReadableCode/dotfiles/master/scripts/bootstrap.sh)" bootstrap
```

Add `--dry-run` first to see what it would do without changing anything. Bootstrap
detects Termux, installs git if missing, clones dotfiles to `~/GitHub` over ssh
with the key from step 4 (without that key it stops there), and runs
`scripts/install_android_termux_apps.sh` for the `termux` list in
`app_lists/base_app_lists.yaml`, which reports what is already installed and prompts once
for the rest.

**Bootstrap does not set up uv on Termux** (Termux does package it, `pkg install uv`),
so it skips the python steps there: `uv sync`, `clone_repos.py` and `deploy_configs.py`
do not run, and it says so. The package installer reads its list through
`src/app_lists.py --packages termux`, which runs under uv too, so it needs uv and a
synced dotfiles environment before it can install anything. Configs are not
deployed on Termux; treat it as a shell-and-tools machine.

### 6. Link the shell config

[Deploy Config](#deploy-config): the `.bashrc` and `.bash_aliases` links, made
by hand.

## Set up storage

If runnning android 14 or later might need to run this for storage to work:

```bash
apt update
apt install termux-api termux-am
```

Run Setup Storage:

```bash
termux-setup-storage
```

## Set default start directory

```bash
nano /data/data/com.termux/files/usr/etc/bash.bashrc
```

Add the following to the end of the file:

```bash
cd /storage/emulated/0/
```

## Deploy Config

The `.bashrc` / `.bash_aliases` mappings live in `deploy_manifest.yaml`
(entries `bashrc` and `bash_aliases` — Termux reports itself as Linux; see
[repo_deploy_configs.md](./repo_deploy_configs.md)). Termux usually has no `uv`, so the
same links from the manifest are created by hand here:

```bash
cd ~
ln -s /storage/emulated/0/Documents/
ln -s /storage/emulated/0/GitHub/
ln -s GitHub/dotfiles/
ln -s dotfiles/application_configs/bash/.bashrc
ln -s dotfiles/application_configs/bash/.bash_aliases
source .bashrc
```

## Install packages

```bash
pkg update
pkg upgrade
bash ~/GitHub/dotfiles/scripts/install_android_termux_apps.sh
pip install --upgrade pipenv
pip3 install setuptools wheel packaging pyproject_metadata cython meson-python versioneer
MATHLIB=m LDFLAGS="-lpython3.11" pip3 install --no-build-isolation --no-cache-dir numpy
LDFLAGS="-lpython3.11" pip3 install --no-build-isolation --no-cache-dir pandas
```

## Install a Python Environment

- Cannot install multiple versions of python with pyenv on android so need to ignore version specified in Pipfile

```bash
export PIPENV_PYTHON=$(which python3.11)
pipenv install --ignore-pipfile
```

## Set up SSHD

Generate Host RSA key:
  
  ```bash
  ssh-keygen -A
  ```

Generate key pair on client machine:

```bash
ssh-keygen
```

Copy public key and add to authorized keys on server:

```bash
nano ~/.ssh/authorized_keys
```

Start sshd:

```bash
sshd
```

SSH into Server:

- Default port is 8022

```bash
ssh <user>@<phone address> -p 8022
```

Turn off password authentication:

```bash
nano /data/data/com.termux/files/usr/etc/ssh/sshd_config
```
