# Setup Git

## Install Git

### Install Git on Windows

* To install using winget:
  * Open Powershell as Admin by right clicking on the start menu and selecting "Windows Powershell (Admin)"
  * Verify winget is installed by typing:

  ```bash
  winget --version
  ```

  * If winget is not installed, open Microsoft store and update "app installer" and verify with the above command

* To Install using chocolatey:
  * Open Powershell as Admin by right clicking on the start menu and selecting "Windows Powershell (Admin)"
  * Verify chocolatey is installed by typing:

  ```bash
  choco --version
  ```

  * If chocolatey is not installed, follow the instructions in [setup_windows_chocolatey.md](setup_windows_chocolatey.md)
  
  * Run the following command to install Git:

    ```bash
    choco install git.install
    ```

* Run the following command to install Git:

    ```bash
    winget install Git.Git
    ```

### Install Git on Linux

* Git is installed in most distributions by default, but if it is not, you can install it with the following command:

  ```bash
  sudo apt install -y git-all
  ```

* To verify Git is installed, run the following command:

  ```bash
  git --version
  ```

### Install Git on macOS

* Git is installed in macOS by default but the first Git command you run may error with the message:
  
    ```bash
    No Developer Tools were found
    ```
  
  * If this happens you may get a popup icon in the bottom right corner asking if you want to install the developer tools. Click "Install" and follow the prompts.

## Set Up Git

The `user.name` and `user.email` set below are for a machine that has not run
`gitpullall` yet. From then on each repo's own come from the
`<context>_repos.yaml` that lists it (see
[repo_context_credentials.md](repo_context_credentials.md), "Commit identity").

### Set Up Git on Windows

* Open Git bash: right click on desktop or in the empty space in a folder you want your code in and select "Git Bash Here"
  * On windows 11 you will need to click "Show More Options"
* Run the following commands (one line at a time) to set up Git:

  ```bash
  git config --global user.email "emailaddress@gmail.com"
  git config --global user.name "your_username_or_name"
  git config --global core.fileMode false
  git config --global core.autocrlf false
  ```

* If you want to check your configuration settings, you can use:

  ```bash
  git config --list
  ```

### Set Up Git on Linux

* open terminal and run commands:

  ```bash
  sudo apt install -y git-all
  git config --global user.email "emailaddress@gmail.com"
  git config --global user.name "your_username_or_name"
  git config --global core.editor nano
  git config --global core.fileMode false
  git config --global core.autocrlf false
  ```

* If you want to check your configuration settings, you can use:

  ```bash
  git config --list
  ```

### Set Up Git on macOS

* open terminal and run:

```bash
git --version
```

* You will be prompted to install developer tools, install them

* open terminal and run commands:

  ```bash
  git config --global user.email "emailaddress@gmail.com"
  git config --global user.name "your_username_or_name"
  git config --global core.fileMode false
  git config --global core.autocrlf false
  ```

* If you want to check your configuration settings, you can use:

  ```bash
  git config --list
  ```

## Generate SSH Keys

### Windows

* copy public key from target and put it on GitHub using Git bash

    ```bash
    cd ~
    ls
    ```

* if .ssh directory doesn't exist:

    ```bash
    mkdir .ssh
    ```

* enter .ssh directory

    ```bash
    cd .ssh
    ```

* if .pub key doesn't exist:

    ```bash
    ssh-keygen -t rsa -b 4096
    # press enter to accept defaults
    ```

* To create an additional key or with a different name, note that in
  PowerShell `~` is NOT expanded when passed to native commands like
  `ssh-keygen` (it fails with `Saving key "~/.ssh/..." failed: No such file
  or directory`) — use an explicit path instead:

  ```powershell
  ssh-keygen -t rsa -b 4096 -f "$env:USERPROFILE\.ssh\key_name"
  ```

  In Git Bash `~` works fine:

  ```bash
  ssh-keygen -t rsa -b 4096 -f ~/.ssh/key_name
  ```

* Run the following command and copy just the key to GitHub:

    ```bash
    cat ~/.ssh/id_rsa.pub
    ```

### Linux or macOS

* open terminal and run commands:

  ```bash
  cd ~
  ls -a
  ```
  
* if .ssh directory doesn't exist:

  ```bash
  mkdir .ssh
  ```
  
* enter .ssh directory

  ```bash
  cd .ssh
  ```
  
* if .pub key doesn't exist:

  ```bash
  ssh-keygen -t rsa -b 4096
  # press enter to accept defaults
  ```

* To create an additional key or with a different name:

  ```bash
  ssh-keygen -t rsa -b 4096 -f ~/.ssh/key_name
  ```
  
* Run the following command and copy just the key to GitHub:

  ```bash
  cat ~/.ssh/id_rsa.pub
  ```

## Put the public SSH key to GitHub

* add key to GitHub:
  * <https://github.com/settings/keys>
  * click "New SSH Key"
  * paste key into "Key" field
  * click "Add SSH Key"
  * Enable SSO if needed

## Cloning with a specific SSH key

```bash
git clone -c "core.sshCommand=ssh -i ~/.ssh/key_name" git@github.com:repo/name.git
```

## Clone into an existing folder

* open terminal or Git bash and navigate to the folder you want to clone into

* Run the following command to clone the repository:

  ```bash
  # Initialize Git if not already initialized
  git init

  # Add the remote repository (skip if already set)
  git remote add origin <repo-url>

  # Fetch the remote branches without modifying local files
  git fetch origin

  # Create and checkout the 'master' branch from remote without overwriting files
  git checkout -b master origin/master --track

  # Pull the latest changes from the remote master branch
  git pull
  ```

## Cloning from a local directory

* You can clone from a local or accessible remote directory and treat it as a Git remote. This is useful for private data (e.g., secrets) you don’t want on GitHub.

```bash
git clone 192.168.xx.xx:/mnt/user/GitHub/test_clone_local
# or to use a different user
git clone root@192.168.xx.xx:/mnt/user/GitHub/test_clone_local
```

* To allow pushing to a non-bare repository, run this in the target repository:

```bash
git config receive.denyCurrentBranch updateInstead
```

## Using Separate Git Directories

* Useful for putting code into a synced directory but keeping .git folder out of synced directory

* If you want to use a separate Git directory (e.g., for a private repository), you can set it up as follows:

  * cd to location where worktree will be

  ```bash
  git init --separate-git-dir path/to/folder/for/.git/contents
  ```

* Clone existing repository into the separate Git directory:

  ```bash
  git clone --separate-git-dir path/to/folder/for/.git/contents <repo-url>
  ```

## Ignore untracked local-only files without touching .gitignore (.git/info/exclude)

* Every repo has a per-clone ignore file at `.git/info/exclude`. It works
  exactly like `.gitignore` but is never committed and never leaves the
  machine — use it for files that only exist on your clone (e.g.
  manifest-deployed `CLAUDE.md` / `.claude/` / `.mcp.json` symlinks in client
  repos whose tracked `.gitignore` you can't add rules to).

* This is per-repo and per-machine: setting it up on one machine does nothing
  for another machine, and a fresh clone starts with an empty exclude file.
  Repos whose tracked `.gitignore` already covers the files (e.g. a root
  `/*.md` rule) need nothing.

* To add the overlay rules in a repo that lacks the tracked rules, run in the
  repo root:

  ```bash
  cat >> .git/info/exclude <<'EOF'

  # --- claude overlay (local only, never committed) ---
  # Ignore locally-deployed CLAUDE.md / .claude/ / .mcp.json symlinks so they
  # cannot be committed here. Kept in .git/info/exclude rather than .gitignore
  # because these files only ever exist on this machine.
  /*.md
  /*.json
  /.*/
  EOF
  ```

* To verify a file is ignored and see which rule/file is doing it:

  ```bash
  git check-ignore -v CLAUDE.md
  ```

* Note the rules only ignore **untracked** files — if the file is already
  tracked/committed, ignore rules have no effect on it.

## Resolve Common Problems

### Git diff and Git status don't show the updated files as changed

* To check for non-obviouse changes:

  ```bash
  git status -vvv
  ```

* Use input method of crlf and `git add --renormalize .` to fix the issue if the difference is due to line endings:

  * To tell Git to ignore line ending differences and use lf always:

  ```bash
  git config core.autocrlf input
  ```

  * Then set all the files correct

  ```bash
  git add --renormalize .
  ```

* Run the following command to fix the issue temporarily:

  ```bash
  git update-index --really-refresh
  ```

* To fix for a single file:

  ```bash
  git rm --cached <filename>
  git add <filename>
  git status
  ```

* To fix for all files:

  * **Warning**: Possibly destructive!
  
    ```bash
    git rm --cached -r .
    git add .
    git status
    ```

### Cannot pull because of changes locally but there are no changes locally

* **Warning**: Possibly destructive!

  ```bash
  git rm --cached -r .
  git reset --hard
  git pull
  ```

### Convert repository to SSH instead of https

```bash
# cd to the root of the repository
sed -i -E 's/url = https:\/\/github\.com\/(.*)\.git/url = git@github.com:\1\.git/g' .git/config
```
