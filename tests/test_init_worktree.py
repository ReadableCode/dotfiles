"""Unit tests for src/init_worktree.py — bringing a git worktree up to parity with its main checkout."""

import os
import pathlib
import subprocess
import sys

import config_test_utils  # noqa F401
import pytest

from src import init_worktree

# ---------------------------------------------------------------- helpers

WORKSPACE = """{
  "folders": [
    {
      "name": "──  TOOLING  ──",
      "path": "personal_credentials/vscode/groups/tooling",
    },
    {
      "name": "│ dotfiles",
      "path": "dotfiles",
    },
    {
      "name": "│ acme-app",
      "path": "acme-app",
    },
    {
      "name": "│ acme_tools",
      "path": "acme_tools",
    },
  ],
  "settings": {
    "files.exclude": {
      "**/.gitkeep": true,
    },
  },
}
"""


def git(args, cwd):
    subprocess.check_call(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def write(path, content=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file_handle:
        file_handle.write(content)
    return path


@pytest.fixture
def repos(tmp_path):
    """
    <tmp>/GitHub/acme-app as a main checkout with the deploy-style gitignored
    links, plus a worktree at <tmp>/.t3/worktrees/acme-app/abc. Returns
    (repo_parent, main, worktree).
    """
    repo_parent = tmp_path / "GitHub"
    main = repo_parent / "acme-app"
    creds = repo_parent / "acme_credentials"
    write(str(creds / "acme_app.env"), "SECRET=1\n")
    write(str(creds / "acme_app_claude_settings.json"), "{}\n")
    write(str(main / ".gitignore"), ".env\n.mcp.json\n.claude/\nconfiguration.json\ntoken.json\n")
    write(str(main / "uv.lock"), "")
    git(["init", "-q", "-b", "master"], str(main))
    git(["add", "."], str(main))
    git(["commit", "-q", "-m", "init"], str(main))
    os.symlink("../acme_credentials/acme_app.env", str(main / ".env"))  # relative, like the real deploy
    os.makedirs(str(main / ".claude"))
    os.symlink(str(creds / "acme_app_claude_settings.json"), str(main / ".claude" / "settings.local.json"))
    write(str(main / "token.json"), "{}")  # gitignored plain file: reported, never mirrored
    write(str(main / ".DS_Store"), "")  # noise: not even reported
    worktree = tmp_path / ".t3" / "worktrees" / "acme-app" / "abc"
    os.makedirs(str(worktree.parent))
    git(["worktree", "add", "-q", "-b", "feature/ACME-2482-thing", str(worktree)], str(main))
    return str(repo_parent), os.path.realpath(str(main)), os.path.realpath(str(worktree))


# ---------------------------------------------------------------- git discovery


def test_main_checkout_is_found_from_inside_the_worktree(repos):
    _, main, worktree = repos
    assert init_worktree.main_checkout(worktree) == main
    assert init_worktree.worktree_root(worktree) == worktree


def test_label_comes_from_the_branch_then_from_commits_ahead_of_master_else_none(repos):
    _, main, worktree = repos
    assert init_worktree.derive_label(worktree) == "ACME-2482"
    git(["checkout", "-q", "-b", "t3code/deadbeef"], worktree)
    assert init_worktree.derive_label(worktree) is None
    git(["commit", "-q", "--allow-empty", "-m", "ACME-9: from the subject"], worktree)
    assert init_worktree.derive_label(worktree) == "ACME-9"


def test_masters_own_tip_ticket_is_not_mistaken_for_the_worktrees(repos):
    """T3 cuts worktrees from master on a placeholder branch; master's last merged ticket is not ours."""
    _, main, worktree = repos
    git(["commit", "-q", "--allow-empty", "-m", "ACME-1: something already merged"], main)
    fresh = os.path.join(os.path.dirname(worktree), "fresh")
    git(["worktree", "add", "-q", "-b", "t3code/cafe", fresh, "master"], main)
    assert init_worktree.derive_label(fresh) is None


# ---------------------------------------------------------------- local-only links


def test_ignored_links_are_mirrored_with_absolute_targets_and_plain_files_are_not(repos):
    repo_parent, main, worktree = repos
    entries = init_worktree.local_only_entries(main)
    statuses = {entry[0]: init_worktree.mirror_entry(entry, worktree) for entry in entries}
    assert statuses == {
        ".env": "linked",
        os.path.join(".claude", "settings.local.json"): "linked",
        "token.json": "not mirrored",
    }
    env_link = os.path.join(worktree, ".env")
    assert os.path.islink(env_link)
    assert os.path.isabs(os.readlink(env_link))
    env_file = os.path.join(repo_parent, "acme_credentials", "acme_app.env")
    assert os.path.realpath(env_link) == os.path.realpath(env_file)
    assert not os.path.exists(os.path.join(worktree, "token.json"))


def test_an_ignored_link_below_the_root_is_mirrored_and_an_ignored_folder_is_not_walked(repos):
    """A monorepo's apps/<name>/.env links into the credentials repo like the root .env does."""
    repo_parent, main, worktree = repos
    env_file = os.path.join(repo_parent, "acme_credentials", "acme_app.env")
    os.makedirs(os.path.join(main, "apps", "web"))
    os.symlink("../../../acme_credentials/acme_app.env", os.path.join(main, "apps", "web", ".env"))
    write(os.path.join(main, "apps", "web", ".gitignore"), ".venv/\n")
    os.makedirs(os.path.join(main, "apps", "web", ".venv"))
    os.symlink(sys.executable, os.path.join(main, "apps", "web", ".venv", "python"))
    entries = {e[0]: e for e in init_worktree.local_only_entries(main)}
    nested = os.path.join("apps", "web", ".env")
    assert entries[nested][1] == "link"
    assert not any(".venv" in relpath for relpath in entries)
    assert init_worktree.mirror_entry(entries[nested], worktree) == "linked"
    assert os.path.realpath(os.path.join(worktree, nested)) == os.path.realpath(env_file)


def test_a_linked_project_skill_is_mirrored_into_its_folder(repos):
    repo_parent, main, worktree = repos
    source = os.path.join(repo_parent, "acme_dev", "claude", "skills", "acme_thing", "SKILL.md")
    write(source, "---\nname: acme_thing\n---\n")
    skill = os.path.join(".claude", "skills", "acme_thing", "SKILL.md")
    os.makedirs(os.path.dirname(os.path.join(main, skill)))
    os.symlink(source, os.path.join(main, skill))
    entry = [e for e in init_worktree.local_only_entries(main) if e[0] == skill][0]
    assert entry == (skill, "link", os.path.realpath(source))
    assert init_worktree.mirror_entry(entry, worktree) == "linked"
    assert os.path.realpath(os.path.join(worktree, skill)) == os.path.realpath(source)


def test_a_linked_command_is_mirrored_beside_the_repos_own_commands(repos):
    repo_parent, main, worktree = repos
    own = os.path.join(".claude", "commands", "own.md")
    write(os.path.join(main, own), "# tracked here\n")
    git(["add", "-f", own], main)
    git(["commit", "-q", "-m", "own command"], main)
    source = os.path.join(repo_parent, "acme_dev", "claude", "commands", "acme_x.md")
    write(source, "# acme x\n")
    linked = os.path.join(".claude", "commands", "acme_x.md")
    os.symlink(source, os.path.join(main, linked))
    entries = {e[0]: e for e in init_worktree.local_only_entries(main)}
    assert own not in entries
    assert entries[linked] == (linked, "link", os.path.realpath(source))
    assert init_worktree.mirror_entry(entries[linked], worktree) == "linked"
    assert os.path.realpath(os.path.join(worktree, linked)) == os.path.realpath(source)


def test_a_linked_rules_file_is_mirrored(repos):
    repo_parent, main, worktree = repos
    source = os.path.join(repo_parent, "acme_dev", "claude", "CLAUDE.acme.md")
    write(source, "# acme rules\n")
    linked = os.path.join(".claude", "rules", "acme.md")
    os.makedirs(os.path.join(main, ".claude", "rules"))
    os.symlink(source, os.path.join(main, linked))
    entries = {e[0]: e for e in init_worktree.local_only_entries(main)}
    assert entries[linked] == (linked, "link", os.path.realpath(source))
    assert init_worktree.mirror_entry(entries[linked], worktree) == "linked"
    assert os.path.realpath(os.path.join(worktree, linked)) == os.path.realpath(source)


def test_second_run_is_a_no_op(repos):
    _, main, worktree = repos
    entries = init_worktree.local_only_entries(main)
    for entry in entries:
        init_worktree.mirror_entry(entry, worktree)
    assert {init_worktree.mirror_entry(entry, worktree) for entry in entries} == {"ok", "not mirrored"}


def test_existing_different_file_is_a_conflict_and_left_alone(repos):
    _, main, worktree = repos
    write(os.path.join(worktree, ".env"), "MINE=1\n")
    entry = [e for e in init_worktree.local_only_entries(main) if e[0] == ".env"][0]
    assert init_worktree.mirror_entry(entry, worktree) == "conflict"
    with open(os.path.join(worktree, ".env"), encoding="utf-8") as file_handle:
        assert file_handle.read() == "MINE=1\n"


def moved_settings_entry(repo_parent, main, worktree):
    """Mirror the settings link, then move its source the way a deploy relink would."""
    entry = [e for e in init_worktree.local_only_entries(main) if e[0].endswith("settings.local.json")][0]
    init_worktree.mirror_entry(entry, worktree)
    moved = os.path.join(repo_parent, "acme_dev", "settings.local.json")
    write(moved, "{}\n")
    os.remove(entry[2])
    link = os.path.join(main, ".claude", "settings.local.json")
    os.remove(link)
    os.symlink(moved, link)
    return [e for e in init_worktree.local_only_entries(main) if e[0] == entry[0]][0], moved


def test_a_link_left_dangling_by_a_moved_source_is_relinked(repos):
    repo_parent, main, worktree = repos
    entry, moved = moved_settings_entry(repo_parent, main, worktree)
    dest = os.path.join(worktree, ".claude", "settings.local.json")
    assert init_worktree.mirror_entry(entry, worktree, dry_run=True) == "would relink"
    assert not os.path.exists(dest)
    assert init_worktree.mirror_entry(entry, worktree) == "relinked"
    assert os.path.realpath(dest) == os.path.realpath(moved)
    assert init_worktree.mirror_entry(entry, worktree) == "ok"


def test_a_live_link_to_somewhere_else_is_still_a_conflict(repos):
    repo_parent, main, worktree = repos
    entry, _ = moved_settings_entry(repo_parent, main, worktree)
    dest = os.path.join(worktree, ".claude", "settings.local.json")
    mine = os.path.join(repo_parent, "mine.json")
    write(mine, "{}\n")
    os.remove(dest)
    os.symlink(mine, dest)
    assert init_worktree.mirror_entry(entry, worktree) == "conflict"
    assert init_worktree.absolute_link_target(dest) == mine


def test_plain_file_env_is_copied(repos):
    _, main, worktree = repos
    os.remove(os.path.join(main, ".env"))
    write(os.path.join(main, ".env"), "PLAIN=1\n")
    entry = [e for e in init_worktree.local_only_entries(main) if e[0] == ".env"][0]
    assert entry[1] == "env"
    assert init_worktree.mirror_entry(entry, worktree) == "copied"
    assert not os.path.islink(os.path.join(worktree, ".env"))
    assert init_worktree.mirror_entry(entry, worktree) == "ok"


def test_dry_run_changes_nothing(repos):
    _, main, worktree = repos
    for entry in init_worktree.local_only_entries(main):
        init_worktree.mirror_entry(entry, worktree, dry_run=True)
    assert not os.path.lexists(os.path.join(worktree, ".env"))


# ---------------------------------------------------------------- workspace file


def test_folder_entry_lands_right_after_the_main_checkout_with_matching_indent():
    text, status = init_worktree.add_workspace_folder(
        WORKSPACE, "acme-app", "│ acme-app · ACME-2482", "../.t3/worktrees/acme-app/abc"
    )
    assert status == "added"
    expected = (
        '    {\n      "name": "│ acme-app",\n      "path": "acme-app",\n    },\n'
        '    {\n      "name": "│ acme-app · ACME-2482",\n      "path": "../.t3/worktrees/acme-app/abc",\n    },\n'
        '    {\n      "name": "│ acme_tools",\n'
    )
    assert expected in text


def test_adding_twice_is_idempotent_and_missing_anchor_is_reported():
    once, _ = init_worktree.add_workspace_folder(WORKSPACE, "acme-app", "x", "../wt")
    twice, status = init_worktree.add_workspace_folder(once, "acme-app", "x", "../wt")
    assert status == "present" and twice == once
    relabeled, status = init_worktree.add_workspace_folder(once, "acme-app", "│ acme-app · ACME-2", "../wt")
    assert status == "relabeled"
    assert '"name": "│ acme-app · ACME-2",\n      "path": "../wt"' in relabeled
    assert relabeled.count('"path": "../wt"') == 1
    same, status = init_worktree.add_workspace_folder(WORKSPACE, "not-here", "x", "../wt")
    assert status == "no anchor" and same == WORKSPACE


def test_remove_restores_the_original_text():
    added, _ = init_worktree.add_workspace_folder(WORKSPACE, "acme-app", "x", "../wt")
    removed, status = init_worktree.remove_workspace_folder(added, "../wt")
    assert status == "removed" and removed == WORKSPACE
    assert init_worktree.remove_workspace_folder(WORKSPACE, "../wt") == (WORKSPACE, "absent")


def test_update_workspace_uses_the_hosts_file_next_to_the_checkouts(repos):
    repo_parent, main, worktree = repos
    ws = write(os.path.join(repo_parent, "envy.code-workspace"), WORKSPACE)
    statuses = init_worktree.update_workspace(main, worktree, "ACME-2482", hostname="Envy.local")
    assert statuses == ["added (envy.code-workspace: ../.t3/worktrees/acme-app/abc)"]
    with open(ws, encoding="utf-8") as file_handle:
        assert '"name": "│ acme-app · ACME-2482"' in file_handle.read()
    assert init_worktree.update_workspace(main, worktree, None, remove=True, hostname="envy")[0].startswith("removed")
    with open(ws, encoding="utf-8") as file_handle:
        assert file_handle.read() == WORKSPACE


def test_update_workspace_puts_the_worktree_only_in_the_context_workspace_that_holds_the_repo(repos):
    repo_parent, main, worktree = repos
    host_wide = write(os.path.join(repo_parent, "envy.code-workspace"), WORKSPACE)
    holds = write(os.path.join(repo_parent, "envy-acme.code-workspace"), WORKSPACE)
    other_repo = WORKSPACE.replace("acme-app", "another-app")
    lacks = write(os.path.join(repo_parent, "envy-other.code-workspace"), other_repo)
    not_this_host = write(os.path.join(repo_parent, "envylaptop-acme.code-workspace"), WORKSPACE)
    statuses = init_worktree.update_workspace(main, worktree, "ACME-2482", hostname="envy")
    assert [status.split(" (")[0] for status in statuses] == [
        "skipped, its context's workspace holds it",
        "added",
        "skipped, repo not in this workspace",
    ]
    with open(host_wide, encoding="utf-8") as file_handle:
        assert file_handle.read() == WORKSPACE
    with open(holds, encoding="utf-8") as file_handle:
        assert '"name": "│ acme-app · ACME-2482"' in file_handle.read()
    with open(lacks, encoding="utf-8") as file_handle:
        assert file_handle.read() == other_repo
    with open(not_this_host, encoding="utf-8") as file_handle:
        assert file_handle.read() == WORKSPACE
    statuses = init_worktree.update_workspace(main, worktree, None, remove=True, hostname="envy")
    assert [status.split(" (")[0] for status in statuses] == ["absent", "removed", "absent"]
    with open(holds, encoding="utf-8") as file_handle:
        assert file_handle.read() == WORKSPACE


def test_removal_also_clears_an_entry_left_in_the_host_wide_file(repos):
    repo_parent, main, worktree = repos
    stale, _ = init_worktree.add_workspace_folder(WORKSPACE, "acme-app", "x", "../.t3/worktrees/acme-app/abc")
    host_wide = write(os.path.join(repo_parent, "envy.code-workspace"), stale)
    write(os.path.join(repo_parent, "envy-acme.code-workspace"), WORKSPACE)
    statuses = init_worktree.update_workspace(main, worktree, None, remove=True, hostname="envy")
    assert [status.split(" (")[0] for status in statuses] == ["removed", "absent"]
    with open(host_wide, encoding="utf-8") as file_handle:
        assert file_handle.read() == WORKSPACE


def test_a_commented_out_main_checkout_is_not_an_anchor():
    hidden = WORKSPACE.replace(
        '    {\n      "name": "│ acme-app",\n      "path": "acme-app",\n    },\n',
        '    // {\n    //   "name": "│ acme-app",\n    //   "path": "acme-app",\n    // },\n',
    )
    assert hidden != WORKSPACE
    assert init_worktree.add_workspace_folder(hidden, "acme-app", "x", "../wt") == (hidden, "no anchor")


def test_update_workspace_skips_the_host_file_when_the_repo_is_commented_out_there(repos):
    repo_parent, main, worktree = repos
    hidden = WORKSPACE.replace(
        '    {\n      "name": "│ acme-app",\n      "path": "acme-app",\n    },\n',
        '    // {\n    //   "name": "│ acme-app",\n    //   "path": "acme-app",\n    // },\n',
    )
    host_wide = write(os.path.join(repo_parent, "envy.code-workspace"), hidden)
    own_context = write(os.path.join(repo_parent, "envy-acme.code-workspace"), WORKSPACE)
    statuses = init_worktree.update_workspace(main, worktree, "ACME-2482", hostname="envy")
    assert [status.split(" (")[0] for status in statuses] == ["skipped, repo not in this workspace", "added"]
    with open(host_wide, encoding="utf-8") as file_handle:
        assert file_handle.read() == hidden
    with open(own_context, encoding="utf-8") as file_handle:
        assert '"name": "│ acme-app · ACME-2482"' in file_handle.read()


def test_update_workspace_without_a_host_file_says_so(repos):
    _, main, worktree = repos
    assert init_worktree.update_workspace(main, worktree, "x", hostname="nowhere")[0].startswith("no workspace file")


# ---------------------------------------------------------------- cli


def test_main_refuses_the_main_checkout(repos, capsys):
    _, main, _ = repos
    assert init_worktree.main(["--worktree", main, "--no-sync", "--no-workspace"]) == 2
    assert "not a worktree" in capsys.readouterr().out


def test_main_without_a_ticket_labels_with_the_directory_and_says_so(repos, capsys):
    repo_parent, main, worktree = repos
    write(os.path.join(repo_parent, "envy.code-workspace"), WORKSPACE)
    git(["checkout", "-q", "-b", "t3code/deadbeef"], worktree)
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert "no ticket in the branch" in out
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--hostname", "envy", "--label", "X-1"]) == 0
    assert "workspace: relabeled" in capsys.readouterr().out
    with open(os.path.join(repo_parent, "envy.code-workspace"), encoding="utf-8") as file_handle:
        text = file_handle.read()
    assert '"name": "│ acme-app · X-1"' in text and '"name": "│ acme-app · abc"' not in text


def test_main_end_to_end_reports_and_exits_zero(repos, capsys):
    repo_parent, main, worktree = repos
    write(os.path.join(repo_parent, "envy.code-workspace"), WORKSPACE)
    code = init_worktree.main(["--worktree", worktree, "--no-sync", "--hostname", "envy"])
    out = capsys.readouterr().out
    assert code == 0
    assert "linked       .env" in out and "not mirrored token.json" in out
    assert "workspace: added" in out
    assert os.path.islink(os.path.join(worktree, ".claude", "settings.local.json"))


# ---------------------------------------------------------------- sibling sources


PYPROJECT_WITH_SIBLING = """[project]
name = "acme-app"
dependencies = ["acme-lib", "acme-utils", "vendored"]

[tool.uv.sources]
acme-lib = { path = "../acme-lib", editable = true }
acme-utils = { git = "https://example.com/acme/utils.git", tag = "v1" }
vendored = { path = "vendor/vendored" }

[dependency-groups]
dev = ["pytest"]
"""


def with_sibling(repo_parent, main):
    """Give the main checkout a pyproject that installs ../acme-lib by path, and create that sibling."""
    lib = os.path.join(repo_parent, "acme-lib")
    write(os.path.join(lib, "pyproject.toml"), '[project]\nname = "acme-lib"\n')
    write(os.path.join(main, "pyproject.toml"), PYPROJECT_WITH_SIBLING)
    git(["add", "pyproject.toml"], main)
    git(["commit", "-q", "-m", "add pyproject"], main)
    return lib


def test_sibling_sources_lists_only_relative_path_entries(tmp_path):
    checkout = str(tmp_path / "app")
    write(os.path.join(checkout, "pyproject.toml"), PYPROJECT_WITH_SIBLING)
    assert init_worktree.sibling_sources(checkout) == [("acme-lib", "../acme-lib"), ("vendored", "vendor/vendored")]
    write(os.path.join(checkout, "pyproject.toml"), '[project]\nname = "app"\n')
    assert init_worktree.sibling_sources(checkout) == []
    assert init_worktree.sibling_sources(str(tmp_path / "nowhere")) == []


def test_sibling_source_is_linked_beside_the_worktree_and_an_inside_path_is_left_to_git(repos):
    repo_parent, main, worktree = repos
    lib = with_sibling(repo_parent, main)
    git(["merge", "-q", "--ff-only", "master"], worktree)  # pick up the pyproject in the worktree
    dest, status = init_worktree.mirror_sibling(main, worktree, ("acme-lib", "../acme-lib"))
    assert status == "linked"
    assert dest == os.path.join(os.path.dirname(worktree), "acme-lib")
    assert os.path.islink(dest) and os.path.realpath(dest) == os.path.realpath(lib)
    assert init_worktree.mirror_sibling(main, worktree, ("acme-lib", "../acme-lib"))[1] == "ok"
    _, status = init_worktree.mirror_sibling(main, worktree, ("vendored", "vendor/vendored"))
    assert status == "inside the worktree, nothing to do"


def test_sibling_source_conflict_and_missing_sibling_are_reported_not_forced(repos):
    repo_parent, main, worktree = repos
    with_sibling(repo_parent, main)
    dest = os.path.join(os.path.dirname(worktree), "acme-lib")
    os.makedirs(dest)
    assert init_worktree.mirror_sibling(main, worktree, ("acme-lib", "../acme-lib"))[1] == "conflict"
    os.rmdir(dest)
    _, status = init_worktree.mirror_sibling(main, worktree, ("acme-other", "../acme-other"))
    assert status.startswith("missing beside the main checkout too")
    assert not os.path.lexists(os.path.join(os.path.dirname(worktree), "acme-other"))


def test_main_links_sibling_sources_and_dry_run_does_not(repos, capsys):
    repo_parent, main, worktree = repos
    with_sibling(repo_parent, main)
    git(["merge", "-q", "--ff-only", "master"], worktree)
    dest = os.path.join(os.path.dirname(worktree), "acme-lib")
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--no-workspace", "--dry-run"]) == 0
    assert "would link   acme-lib" in capsys.readouterr().out
    assert not os.path.lexists(dest)
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--no-workspace"]) == 0
    assert "linked       acme-lib" in capsys.readouterr().out
    assert os.path.islink(dest)


# ---------------------------------------------------------------- leaving


def with_remote(main, worktree, tmp_path):
    """Give the fixture a bare origin and push the worktree's branch to it with an upstream."""
    bare = str(tmp_path / "origin.git")
    git(["init", "-q", "--bare", bare], str(tmp_path))
    git(["remote", "add", "origin", bare], main)
    git(["push", "-q", "-u", "origin", "feature/ACME-2482-thing"], worktree)


def test_remove_refuses_uncommitted_tracked_changes_and_untracked_files(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    with_remote(main, worktree, tmp_path)
    write(os.path.join(worktree, "uv.lock"), "changed\n")
    write(os.path.join(worktree, "new_file.py"), "x = 1\n")
    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 1
    out = capsys.readouterr().out
    assert "refusing to remove" in out and "uv.lock" in out and "new_file.py" in out
    assert os.path.isdir(worktree)


def test_remove_refuses_without_upstream_and_with_unpushed_commits(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    write(os.path.join(worktree, "uv.lock"), "unique\n")
    git(["commit", "-q", "-am", "only here"], worktree)
    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 1
    assert "no upstream" in capsys.readouterr().out
    git(["reset", "-q", "--hard", "HEAD~1"], worktree)
    with_remote(main, worktree, tmp_path)
    write(os.path.join(worktree, "uv.lock"), "changed\n")
    git(["commit", "-q", "-am", "local only"], worktree)
    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 1
    assert "1 commit(s) that origin/feature/ACME-2482-thing does not" in capsys.readouterr().out
    assert os.path.isdir(worktree)


def test_remove_deletes_only_this_worktree_and_its_workspace_entry(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    with_remote(main, worktree, tmp_path)
    write(os.path.join(repo_parent, "envy.code-workspace"), WORKSPACE)
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--hostname", "envy"]) == 0
    # ignored build output, the kind of thing that accumulates
    write(os.path.join(worktree, ".venv", "lib", "x.py"), "")
    with open(os.path.join(worktree, ".gitignore"), "a", encoding="utf-8") as file_handle:
        file_handle.write(".venv/\n")
    git(["add", ".gitignore"], worktree)
    git(["commit", "-q", "-m", "ignore the venv"], worktree)
    git(["push", "-q"], worktree)
    other = str(tmp_path / ".t3" / "worktrees" / "acme-app" / "other")
    git(["worktree", "add", "-q", "-b", "feature/ACME-9999-other", other], main)
    write(os.path.join(other, "dirty.txt"), "unsaved work in the other worktree")
    capsys.readouterr()
    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert "workspace: removed" in out
    assert "worktree:  removed" in out
    assert "feature/ACME-2482-thing left in place" in out
    assert not os.path.exists(worktree)
    assert os.path.isfile(os.path.join(other, "dirty.txt"))
    registered = subprocess.check_output(["git", "worktree", "list", "--porcelain"], cwd=main, text=True)
    # git prints worktree paths with forward slashes on every platform
    assert pathlib.Path(other).as_posix() in registered and pathlib.Path(worktree).as_posix() not in registered
    assert "feature/ACME-2482-thing" in subprocess.check_output(["git", "branch"], cwd=main, text=True)
    with open(os.path.join(repo_parent, "envy.code-workspace"), encoding="utf-8") as file_handle:
        assert file_handle.read() == WORKSPACE


def test_remove_dry_run_changes_nothing(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    with_remote(main, worktree, tmp_path)
    write(os.path.join(repo_parent, "envy.code-workspace"), WORKSPACE)
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--hostname", "envy"]) == 0
    assert init_worktree.main(["--worktree", worktree, "--remove", "--dry-run", "--hostname", "envy"]) == 0
    assert "would remove" in capsys.readouterr().out
    assert os.path.isdir(worktree)
    with open(os.path.join(repo_parent, "envy.code-workspace"), encoding="utf-8") as file_handle:
        assert "acme-app · ACME-2482" in file_handle.read()


def test_remove_refuses_a_path_that_is_not_a_worktree_of_main(repos):
    _, main, worktree = repos
    with pytest.raises(RuntimeError):
        init_worktree.remove_worktree(main, main)
    with pytest.raises(RuntimeError):
        init_worktree.remove_worktree(main, os.path.dirname(worktree))


def test_remove_settled_placeholder_worktree_and_deletes_its_branch(repos, tmp_path, capsys):
    """A placeholder worktree that never left master: no upstream, nothing unique, safe to drop with its branch."""
    repo_parent, main, worktree = repos
    placeholder = str(tmp_path / ".t3" / "worktrees" / "acme-app" / "settled")
    git(["worktree", "add", "-q", "-b", "t3code/deadbeef", placeholder], main)
    write(os.path.join(placeholder, "token.json"), "{}")  # gitignored, the kind of thing that accumulates
    assert init_worktree.main(["--worktree", placeholder, "--remove", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert "worktree:  removed" in out and "t3code/deadbeef deleted (merged into master, no remote branch)" in out
    assert not os.path.exists(placeholder)
    assert "t3code/deadbeef" not in subprocess.check_output(["git", "branch"], cwd=main, text=True)
    assert os.path.isdir(worktree)  # the other worktree is untouched


def test_remove_keeps_a_placeholder_branch_that_has_its_own_commits(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    placeholder = str(tmp_path / ".t3" / "worktrees" / "acme-app" / "wip")
    git(["worktree", "add", "-q", "-b", "t3code/cafe", placeholder], main)
    write(os.path.join(placeholder, "uv.lock"), "work\n")
    git(["commit", "-q", "-am", "work on the placeholder"], placeholder)
    assert init_worktree.main(["--worktree", placeholder, "--remove", "--hostname", "envy"]) == 1
    assert "no upstream" in capsys.readouterr().out
    assert os.path.isdir(placeholder)


# ---------------------------------------------------------------- squash merges


def squash_onto_master(main, worktree, relpath, content):
    """Land the worktree branch's net diff on master as ONE new commit, as a squash merge does."""
    write(os.path.join(main, relpath), content)
    git(["add", "--", relpath], main)  # exactly the branch's diff: anything else changes the patch-id
    git(["commit", "-q", "-m", "ACME-2482: the squashed PR (#1030)"], main)


def test_squash_merged_branch_is_not_treated_as_unpushed_work(repos, tmp_path):
    """The real shape after a squash merge: branch not an ancestor of master, remote branch deleted."""
    _, main, worktree = repos
    write(os.path.join(worktree, "feature.py"), "one\n")
    git(["add", "--", "feature.py"], worktree)
    git(["commit", "-q", "-m", "ACME-2482: first"], worktree)
    write(os.path.join(worktree, "feature.py"), "one\ntwo\n")
    git(["add", "--", "feature.py"], worktree)
    git(["commit", "-q", "-m", "ACME-2482: second"], worktree)
    squash_onto_master(main, worktree, "feature.py", "one\ntwo\n")

    assert not init_worktree.is_ancestor("HEAD", "master", worktree)  # the squash rewrote them
    assert init_worktree.is_squash_merged(worktree, "master")
    assert init_worktree.unpushed_work(worktree) == []


def test_squash_probe_does_not_clear_a_branch_whose_work_never_landed(repos):
    """Unique commits with no upstream stay refused — squash detection is evidence, not a bypass."""
    _, main, worktree = repos
    write(os.path.join(worktree, "feature.py"), "only here\n")
    git(["add", "--", "feature.py"], worktree)
    git(["commit", "-q", "-m", "ACME-2482: never merged"], worktree)

    assert not init_worktree.is_squash_merged(worktree, "master")
    assert any("no upstream" in reason for reason in init_worktree.unpushed_work(worktree))


def test_squash_probe_ignores_a_branch_that_changes_nothing(repos):
    """No diff versus the merge base means there is no squash to look for, whatever master did."""
    _, main, worktree = repos
    assert not init_worktree.is_squash_merged(worktree, "master")


def test_squash_merged_worktree_can_then_be_removed(repos, tmp_path, capsys):
    """End to end: the case that blocked two real worktrees now tears down."""
    repo_parent, main, worktree = repos
    write(os.path.join(worktree, "feature.py"), "landed\n")
    git(["add", "--", "feature.py"], worktree)
    git(["commit", "-q", "-m", "ACME-2482: landed"], worktree)
    squash_onto_master(main, worktree, "feature.py", "landed\n")

    assert init_worktree.main([f"--worktree={worktree}", "--remove", "--hostname=envy"]) == 0
    assert not os.path.exists(worktree)
    assert "feature/ACME-2482-thing deleted (merged into master" in capsys.readouterr().out
    assert "feature/ACME-2482-thing" not in subprocess.check_output(["git", "branch"], cwd=main, text=True)


# ---------------------------------------------------------------- the branch and the main checkout


def with_origin_master(main, tmp_path):
    """A bare origin holding master, with main's master tracking it and origin/HEAD set, as a clone has."""
    bare = str(tmp_path / "origin.git")
    git(["init", "-q", "--bare", bare], str(tmp_path))
    git(["remote", "add", "origin", bare], main)
    git(["push", "-q", "-u", "origin", "master"], main)
    git(["remote", "set-head", "origin", "master"], main)


def land_on_origin_master(worktree, relpath, content):
    """Commit in the worktree and push straight to origin's master, the way a worktree lands a change."""
    write(os.path.join(worktree, relpath), content)
    git(["add", "--", relpath], worktree)
    git(["commit", "-q", "-m", "landed from the worktree"], worktree)
    git(["push", "-q", "origin", "HEAD:master"], worktree)


def test_branch_with_a_live_remote_branch_is_left_to_go_with_it(repos, tmp_path):
    _, main, worktree = repos
    with_remote(main, worktree, tmp_path)
    note = init_worktree.retire_branch(main, "feature/ACME-2482-thing", dry_run=True)
    assert note == "feature/ACME-2482-thing left in place (its remote branch still exists; it goes when that does)"


def test_squash_merged_branch_whose_remote_branch_is_gone_would_be_deleted(repos):
    """The real post-squash shape: no remote branch left to follow, and the work is on master."""
    _, main, worktree = repos
    write(os.path.join(worktree, "feature.py"), "landed\n")
    git(["add", "--", "feature.py"], worktree)
    git(["commit", "-q", "-m", "ACME-2482: landed"], worktree)
    squash_onto_master(main, worktree, "feature.py", "landed\n")

    note = init_worktree.retire_branch(main, "feature/ACME-2482-thing", dry_run=True)
    assert note == "feature/ACME-2482-thing would be deleted (merged into master, no remote branch)"


def test_branch_that_never_landed_is_left_in_place(repos):
    _, main, worktree = repos
    write(os.path.join(worktree, "feature.py"), "only here\n")
    git(["add", "--", "feature.py"], worktree)
    git(["commit", "-q", "-m", "ACME-2482: never merged"], worktree)

    note = init_worktree.retire_branch(main, "feature/ACME-2482-thing")
    assert "left in place (no remote branch and not on master - check it)" in note
    assert "feature/ACME-2482-thing" in subprocess.check_output(["git", "branch"], cwd=main, text=True)


def test_the_default_branch_is_never_deleted(repos):
    _, main, _ = repos
    assert init_worktree.retire_branch(main, "master") == "master left in place (the default branch)"


def test_remove_fast_forwards_main_and_deletes_the_branch_it_pushed_to_master(repos, tmp_path, capsys):
    """The usual worktree flow: commit, push HEAD:master, tear down. Main catches up and the branch goes."""
    _, main, worktree = repos
    with_origin_master(main, tmp_path)
    land_on_origin_master(worktree, "feature.py", "landed\n")
    assert init_worktree.main(["--worktree", worktree, "--remove", "--dry-run", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert "would fast-forward master by 1 commit(s) to origin/master" in out
    assert "feature/ACME-2482-thing would be deleted (merged into origin/master, no remote branch)" in out

    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert "main:      fast-forwarded master by 1 commit(s)" in out
    assert "branch:    feature/ACME-2482-thing deleted (merged into origin/master, no remote branch)" in out
    assert os.path.isfile(os.path.join(main, "feature.py"))
    assert "feature/ACME-2482-thing" not in subprocess.check_output(["git", "branch"], cwd=main, text=True)


def test_remove_sees_a_merge_made_elsewhere_because_it_fetches_first(repos, tmp_path, capsys):
    """A push from another clone is invisible until fetched; teardown fetches before deciding anything."""
    _, main, worktree = repos
    with_origin_master(main, tmp_path)
    other = str(tmp_path / "elsewhere")
    git(["clone", "-q", str(tmp_path / "origin.git"), other], str(tmp_path))
    write(os.path.join(other, "theirs.py"), "x\n")
    git(["add", "theirs.py"], other)
    git(["commit", "-q", "-m", "someone else's change"], other)
    git(["push", "-q", "origin", "master"], other)

    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 0
    assert "main:      fast-forwarded master by 1 commit(s)" in capsys.readouterr().out
    assert os.path.isfile(os.path.join(main, "theirs.py"))


def test_main_checkout_is_left_as_is_off_the_default_branch_or_ahead_of_it(repos, tmp_path):
    _, main, worktree = repos
    with_origin_master(main, tmp_path)
    land_on_origin_master(worktree, "feature.py", "landed\n")
    git(["fetch", "-q", "origin"], main)
    git(["checkout", "-q", "-b", "elsewhere"], main)
    assert init_worktree.update_main_checkout(main) == "left as is (on elsewhere, not master)"
    git(["checkout", "-q", "master"], main)
    write(os.path.join(main, "mine.py"), "x\n")
    git(["add", "mine.py"], main)
    git(["commit", "-q", "-m", "a commit of main's own"], main)
    assert init_worktree.update_main_checkout(main) == "left as is (master has 1 commit(s) origin/master does not)"


def test_main_checkout_with_a_clashing_uncommitted_edit_is_reported_not_forced(repos, tmp_path):
    """Other threads leave edits in the main checkout; one the update would overwrite stops it."""
    _, main, worktree = repos
    with_origin_master(main, tmp_path)
    land_on_origin_master(worktree, "uv.lock", "from the worktree\n")
    git(["fetch", "-q", "origin"], main)
    write(os.path.join(main, "uv.lock"), "another thread's edit\n")
    status = init_worktree.update_main_checkout(main)
    assert status.startswith("not fast-forwarded (") and "uv.lock" in status
    with open(os.path.join(main, "uv.lock"), encoding="utf-8") as file_handle:
        assert file_handle.read() == "another thread's edit\n"


def test_remove_drops_the_sibling_link_only_with_the_last_worktree_beside_it(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    with_sibling(repo_parent, main)
    git(["merge", "-q", "--ff-only", "master"], worktree)
    with_remote(main, worktree, tmp_path)
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--no-workspace"]) == 0
    dest = os.path.join(os.path.dirname(worktree), "acme-lib")
    other = str(tmp_path / ".t3" / "worktrees" / "acme-app" / "other")
    git(["worktree", "add", "-q", "--detach", other], main)
    assert init_worktree.main(["--worktree", other, "--no-sync", "--no-workspace"]) == 0
    assert "ok           acme-lib" in capsys.readouterr().out
    assert init_worktree.main(["--worktree", worktree, "--remove", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert "kept (another worktree beside it still uses it)" in out
    assert os.path.islink(dest) and not os.path.exists(worktree)
    git(["checkout", "-q", "-b", "feature/last", "master"], other)
    git(["push", "-q", "-u", "origin", "feature/last"], other)  # origin already exists from the first worktree
    assert init_worktree.main(["--worktree", other, "--remove", "--hostname", "envy"]) == 0
    out = capsys.readouterr().out
    assert f"sibling:   {dest} removed" in out
    assert not os.path.lexists(dest) and not os.path.exists(other)
    assert os.path.isdir(os.path.join(repo_parent, "acme-lib"))  # the real sibling is untouched


def test_remove_dry_run_leaves_the_sibling_link(repos, tmp_path, capsys):
    repo_parent, main, worktree = repos
    with_sibling(repo_parent, main)
    git(["merge", "-q", "--ff-only", "master"], worktree)
    with_remote(main, worktree, tmp_path)
    assert init_worktree.main(["--worktree", worktree, "--no-sync", "--no-workspace"]) == 0
    dest = os.path.join(os.path.dirname(worktree), "acme-lib")
    assert init_worktree.main(["--worktree", worktree, "--remove", "--dry-run", "--hostname", "envy"]) == 0
    assert "would be removed" in capsys.readouterr().out
    assert os.path.islink(dest) and os.path.isdir(worktree)
