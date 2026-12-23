# %%
# Imports #

import os

import config_test_utils  # noqa F401
import pytest
import yaml

from src import clone_repos

# %%
# Helpers #


def write_repos_config(directory, context, data):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{context}_repos.yaml")
    with open(path, "w", encoding="utf-8") as file_handle:
        yaml.safe_dump(data, file_handle)
    return path


def write_inventory(directory, context, names):
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"{context}_hosts.json")
    with open(path, "w", encoding="utf-8") as file_handle:
        file_handle.write('{"hosts": [' + ", ".join(f'{{"name": "{name}"}}' for name in names) + "]}\n")
    return path


@pytest.fixture
def git_dir(tmp_path, monkeypatch):
    """A fake gitDir whose only overlay repo is acme_credentials."""
    root = tmp_path / "GitHub"
    os.makedirs(str(root / "acme_credentials"))
    monkeypatch.setattr(clone_repos, "GIT_DIR", str(root))
    return root


# %%
# Host filters #


def test_no_filters_offers_everywhere():
    assert clone_repos.entry_matches_host({"name": "x"}, "ANYBOX")


def test_hosts_allow_list_matches_short_name_case_insensitively():
    entry = {"name": "x", "hosts": ["Envy", "RyzenWhite"]}
    assert clone_repos.entry_matches_host(entry, "ENVY.LOCAL")
    assert clone_repos.entry_matches_host(entry, "ryzenwhite")
    assert not clone_repos.entry_matches_host(entry, "ELITEDESK")


def test_exclude_hosts_blocks_a_machine_that_would_otherwise_match():
    # the elitedesk case: it holds the credentials repo only because the git
    # origin lives there, so it must never be offered that context's repos
    entry = {"name": "x", "exclude_hosts": ["ELITEDESK"]}
    assert not clone_repos.entry_matches_host(entry, "elitedesk.local")
    assert clone_repos.entry_matches_host(entry, "ENVY")
    assert clone_repos.entry_matches_host(entry, "ACME-LAPTOP")


def test_exclude_hosts_wins_over_an_allow_list():
    entry = {"name": "x", "hosts": ["ENVY", "ELITEDESK"], "exclude_hosts": ["ELITEDESK"]}
    assert clone_repos.entry_matches_host(entry, "ENVY")
    assert not clone_repos.entry_matches_host(entry, "ELITEDESK")


# %%
# Validation #


def test_invalid_filter_shapes_are_rejected():
    for field in ("hosts", "exclude_hosts"):
        for bad in ("ENVY", [5], {"host": "ENVY"}):
            with pytest.raises(ValueError, match=field):
                clone_repos.validate_entry({"name": "x", "provider": "github", "org": "o", field: bad}, "cfg.yaml")


def test_unknown_hosts_name_fails_loudly(git_dir):
    write_inventory(str(git_dir / "acme_credentials"), "acme", ["ACMEBOX"])
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {"defaults": {"provider": "github", "org": "acme"}, "repos": [{"name": "widget", "hosts": ["NOSUCHBOX"]}]},
    )
    with pytest.raises(ValueError, match="NOSUCHBOX"):
        clone_repos.load_repo_entries()


def test_unknown_exclude_hosts_name_loads_fine(git_dir):
    """
    A block list names machines of ANOTHER context, which the reading machine's
    inventories know nothing about. Validating it would make a client-only
    machine fail to load the config at all - the opposite of what the block
    list is for.
    """
    write_inventory(str(git_dir / "acme_credentials"), "acme", ["ACMEBOX"])
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {
            "defaults": {"provider": "github", "org": "acme", "exclude_hosts": ["SOMEONE-ELSES-BOX"]},
            "repos": [{"name": "widget"}],
        },
    )
    entries = clone_repos.load_repo_entries()
    assert entries[0]["exclude_hosts"] == ["SOMEONE-ELSES-BOX"]
    assert not clone_repos.entry_matches_host(entries[0], "SOMEONE-ELSES-BOX")
    assert clone_repos.entry_matches_host(entries[0], "ACMEBOX")


def test_defaults_supply_the_block_list_to_every_entry(git_dir):
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {
            "defaults": {"provider": "github", "org": "acme", "exclude_hosts": ["ELITEDESK"]},
            "repos": [{"name": "one"}, {"name": "two", "exclude_hosts": []}],
        },
    )
    entries = {entry["name"]: entry for entry in clone_repos.load_repo_entries()}
    assert not clone_repos.entry_matches_host(entries["one"], "ELITEDESK")
    # an entry can opt back in by overriding the default with an empty list
    assert clone_repos.entry_matches_host(entries["two"], "ELITEDESK")


# %%
# The real configs #


def test_repos_of_a_context_the_host_record_is_not_in_are_not_offered(git_dir, monkeypatch, capsys):
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {"defaults": {"provider": "github", "org": "acme"}, "repos": [{"name": "acme-app"}]},
    )
    write_inventory(str(git_dir / "acme_credentials"), "acme", ["ACMEBOX"])
    write_inventory(str(git_dir / "personal_credentials"), "personal", ["HUB"])
    monkeypatch.setattr(clone_repos, "get_uppercase_hostname", lambda: "HUB")
    assert clone_repos.run(list_only=True) == 0
    out = capsys.readouterr().out
    assert "skipping acme repos" in out and "acme-app" not in out
    # the record naming the context is what makes the offer
    with open(str(git_dir / "personal_credentials" / "personal_hosts.json"), "w", encoding="utf-8") as file_handle:
        file_handle.write('{"hosts": [{"name": "HUB", "contexts": ["acme"]}]}')
    assert clone_repos.run(list_only=True) == 0
    assert "acme-app" in capsys.readouterr().out


def test_a_repo_cloned_while_the_prompt_waits_is_not_a_failure(git_dir, monkeypatch, capsys):
    # the nukbuntu case: the host's own `clone_repos.py --yes` cron cloned the
    # repo between the list and the answer, and git refused the existing folder
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {"defaults": {"provider": "github", "org": "acme"}, "repos": [{"name": "acme-app"}]},
    )
    monkeypatch.setattr(clone_repos, "get_uppercase_hostname", lambda: "ANYBOX")
    monkeypatch.setattr(clone_repos.sys.stdin, "isatty", lambda: True)

    def answer_after_the_cron_cloned_it(question):
        os.makedirs(str(git_dir / "acme-app"))
        return "y"

    monkeypatch.setattr(clone_repos, "prompt_yes_no_quit", answer_after_the_cron_cloned_it)
    monkeypatch.setattr(clone_repos, "clone_repo", lambda entry: pytest.fail("cloned over an existing checkout"))
    assert clone_repos.run() == 0
    assert "acme-app was cloned meanwhile" in capsys.readouterr().out


# %%
# Commit identity #

OWN = {"git_user_name": "me", "git_user_email": "me@own.test"}
THEIRS = {"git_user_name": "My Name", "git_user_email": "me@acme.test"}


def make_checkout(root, name, email=None):
    git(root, "init", "-q", name)
    if email:
        git(root / name, "config", "user.name", "old")
        git(root / name, "config", "user.email", email)
    return root / name


def commits_as(checkout):
    return [git(checkout, "config", "--local", key).strip() for key in ("user.name", "user.email")]


@pytest.fixture
def listed_checkouts(git_dir, monkeypatch):
    """acme's list: a repo it owns, one checked out with an old email, one of my own, and one not cloned here."""
    monkeypatch.setattr(clone_repos, "get_uppercase_hostname", lambda: "ANYBOX")
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {
            "own_identity": OWN,
            "defaults": {"provider": "github", "org": "acme", **THEIRS},
            "repos": [
                {"name": "theirs"},
                {"name": "stale", "hosts": ["OTHERBOX"]},
                {"name": "absent"},
                {"name": "mine", "org": "me", "git_user_name": None, "git_user_email": None},
            ],
        },
    )
    make_checkout(git_dir, "acme_credentials")
    make_checkout(git_dir, "theirs")
    make_checkout(git_dir, "stale", "me@old.test")
    make_checkout(git_dir, "mine")
    make_checkout(git_dir, "unlisted", "someone@else.test")
    return git_dir


def test_a_run_sets_who_commits_in_every_existing_checkout(listed_checkouts, capsys):
    assert clone_repos.run() == 0
    for name in ("theirs", "stale"):
        assert commits_as(listed_checkouts / name)[1] == "me@acme.test"
    for name in ("mine", "acme_credentials"):
        assert commits_as(listed_checkouts / name)[1] == "me@own.test"
    assert commits_as(listed_checkouts / "theirs")[0] == "My Name"
    assert commits_as(listed_checkouts / "unlisted") == ["old", "someone@else.test"]  # no list names it
    assert capsys.readouterr().out.count("now commits as") == 4
    clone_repos.run()
    assert "commits as" not in capsys.readouterr().out  # a second run finds nothing to do


def test_list_only_reports_who_would_commit(listed_checkouts, capsys):
    assert clone_repos.run(list_only=True) == 0
    assert "stale: would commit as My Name <me@acme.test>" in capsys.readouterr().out
    assert commits_as(listed_checkouts / "stale") == ["old", "me@old.test"]


def test_without_an_own_identity_my_repos_keep_what_they_have(git_dir):
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {"defaults": {"provider": "github", "org": "acme"}, "repos": [{"name": "mine"}]},
    )
    make_checkout(git_dir, "mine", "me@old.test")
    assert clone_repos.pin_identities(clone_repos.load_repo_entries()) == 0
    assert commits_as(git_dir / "mine") == ["old", "me@old.test"]


def test_half_an_identity_or_two_different_own_ones_fail_loudly(git_dir):
    entry = {"name": "x", "provider": "github", "org": "o", "git_user_email": "me@acme.test"}
    with pytest.raises(ValueError, match="both git_user_name and git_user_email"):
        clone_repos.validate_entry(entry, "cfg.yaml")
    write_repos_config(str(git_dir / "acme_credentials"), "acme", {"own_identity": OWN})
    write_repos_config(str(git_dir / "home_credentials"), "home", {"own_identity": OWN})
    assert clone_repos.load_own_identity() == {"user.name": "me", "user.email": "me@own.test"}
    write_repos_config(str(git_dir / "home_credentials"), "home", {"own_identity": {**OWN, "git_user_name": "other"}})
    with pytest.raises(ValueError, match="own_identity differs"):
        clone_repos.load_own_identity()


# %%
# Fetch scope #


def git(cwd, *args):
    return clone_repos.subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def wide_clone(tmp_path):
    """A clone of a repo with main, two other branches and a tag on one of them, fetching every branch."""
    origin = tmp_path / "origin"
    git(tmp_path, "init", "-q", "-b", "main", str(origin))
    git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "one")
    for branch in ("feature-a", "feature-b"):
        git(origin, "checkout", "-q", "-b", branch, "main")
        git(origin, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", branch)
    git(origin, "tag", "v1", "feature-a")
    git(origin, "checkout", "-q", "main")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    return clone


def test_an_entry_without_branches_is_never_touched(wide_clone):
    assert clone_repos.fetch_scope_drift({"name": "x"}, str(wide_clone)) is None
    assert clone_repos.narrow_fetch({"name": "x"}, str(wide_clone)) is None
    assert "feature-a" in git(wide_clone, "branch", "-r")


def test_narrow_fetch_keeps_the_declared_branches_and_every_tag(wide_clone):
    entry = {"name": "x", "branches": ["main"]}
    assert clone_repos.narrow_fetch(entry, str(wide_clone)) == 2
    assert git(wide_clone, "config", "--get-all", "remote.origin.fetch").split() == [
        "+refs/heads/main:refs/remotes/origin/main"
    ]
    assert git(wide_clone, "branch", "-r").split() == ["origin/HEAD", "->", "origin/main", "origin/main"]
    git(wide_clone, "tag", "-d", "v1")
    git(wide_clone, "fetch", "-q")
    assert "v1" in git(wide_clone, "tag").split()
    assert "feature-a" not in git(wide_clone, "branch", "-r")
    # a second run finds nothing to do
    assert clone_repos.narrow_fetch(entry, str(wide_clone)) is None


def test_narrow_fetch_sends_the_deletes_as_bytes_with_bare_newlines(wide_clone, monkeypatch):
    real_run = clone_repos.subprocess.run
    sent = []

    def spy_run(cmd, *args, **kwargs):
        if "update-ref" in cmd:
            sent.append(kwargs)
        return real_run(cmd, *args, **kwargs)

    monkeypatch.setattr(clone_repos.subprocess, "run", spy_run)
    assert clone_repos.narrow_fetch({"name": "x", "branches": ["main"]}, str(wide_clone)) == 2
    assert len(sent) == 1
    assert not sent[0].get("text") and isinstance(sent[0]["input"], bytes)
    assert b"\r" not in sent[0]["input"] and sent[0]["input"].endswith(b"\n")


def test_list_mode_reports_the_narrowing_without_doing_it(wide_clone, capsys):
    entry = {"name": "x", "branches": ["main"]}
    assert clone_repos.scope_existing_checkout(entry, str(wide_clone), list_only=True) == 0
    assert "would narrow to main" in capsys.readouterr().out
    assert "feature-a" in git(wide_clone, "branch", "-r")


def test_invalid_branches_are_rejected():
    with pytest.raises(ValueError, match="invalid branches"):
        clone_repos.validate_entry({"name": "x", "provider": "github", "org": "o", "branches": "main"}, "p")


def test_narrow_only_narrows_existing_checkouts_and_offers_no_clones(git_dir, monkeypatch, wide_clone):
    write_repos_config(
        str(git_dir / "acme_credentials"),
        "acme",
        {
            "defaults": {"provider": "github", "org": "acme"},
            "repos": [{"name": "clone", "dir": str(wide_clone), "branches": ["main"]}, {"name": "never-cloned"}],
        },
    )
    monkeypatch.setattr(clone_repos, "get_uppercase_hostname", lambda: "ANYBOX")
    monkeypatch.setattr(clone_repos, "clone_repo", lambda entry: pytest.fail("offered a clone"))
    assert clone_repos.narrow() == 0
    assert "feature-a" not in git(wide_clone, "branch", "-r")
