---
description: Hand a change request to a new T3 Code thread on a fresh worktree of the repo that owns the change, started with /init_worktree. Picks the repo from the request and the context of the thread it is said in; does not do the change itself.
argument-hint: <the change you want made, in your own words>
---

# Spawn thread worker

`$ARGUMENTS` is a change request. The job here is only to start the thread
that will do it: find the repo that owns the change, open a new T3 Code thread
on a new worktree of it, and have that thread run `/init_worktree` before it
starts on the request. Make no change, commit or ticket in this thread.

If `$ARGUMENTS` is empty, ask what the change is and stop.

## Step 1: the context

The context is the one this thread runs in. From this thread's checkout:

```bash
MAIN=$(git worktree list --porcelain | head -1 | cut -d' ' -f2-)
GITDIR=$(dirname "$MAIN")
basename "$MAIN"
ls "$GITDIR"/*_credentials/*_repos.yaml
```

The context is the `<context>_repos.yaml` that lists this repo's directory (an
entry's `dir`, else its `name`); its other entries are the candidates. A
`<context>_credentials` or `<context>_dev` repo of that context is a candidate
too. Never pick a repo another context's file lists: a request said in one
context's thread stays in that context. If this thread is outside every repo,
or the repo is in no context's list, ask which repo and stop.

## Step 2: the repo

Pick the candidate whose code the request changes. Read, do not guess:

- The request's own words first: a repo, app, script or file it names.
- Then `grep -ril` the request's distinctive nouns (the feature, the file
  type, the service, the output it describes) across the candidates' checkouts
  under `$GITDIR`, skipping `.venv`, `node_modules` and `.git`, and read the
  hits until one repo clearly owns the behaviour being changed.
- The repo this thread is in wins a tie only if the request is about it.

One clear owner: go on, and say in one line which repo and the file that
settled it. More than one plausible owner, or none: ask, naming the candidates
and what each hit was. Do not start a thread on a guess.

## Step 3: the T3 project

Look the project up by that repo's main checkout:

```bash
python3 "$GITDIR/dotfiles/src/t3_state.py" "$GITDIR/<repo>"
```

It prints one line holding the project's `id`. Never call `t3_project_list`
for this: it has no filter and returns every project on the machine. "no T3
project has ... as its workspace root": ask before creating one with
`t3_project_create`. Any other failure: report what it printed and stop.

Read the repo's default branch and remote:

```bash
git -C "$GITDIR/<repo>" symbolic-ref --short refs/remotes/origin/HEAD   # e.g. origin/master
```

No `origin/HEAD`: use `git -C "$GITDIR/<repo>" remote` and the local default
branch, with `startFromOrigin: false` when there is no remote.

## Step 4: launch

`t3_thread_launch` with:

- `projectId`: from Step 3.
- `title`: two to four words describing the change, sentence case.
- `workspaceStrategy`: `{type: "worktree", baseRef: "<origin/default>",
  startFromOrigin: true}`. Honor a base the request names instead.
- model, runtime and interaction modes: omitted, so they inherit this thread's.
- `message`, exactly this shape:

```
First run /init_worktree (the init_worktree skill) with --label "<the title>",
and report its table. Then do the following request.

<$ARGUMENTS verbatim, every word, no rewording, no summary, no added
requirements>
```

Pass the request through untouched: it is the spec, and the new thread reads
the repo itself.

## Step 5: report

One line: the repo, the reason (the file or hit that settled it), and the new
thread's `link` exactly as returned. Then stop; do not wait on the thread or
read it back unless asked.
