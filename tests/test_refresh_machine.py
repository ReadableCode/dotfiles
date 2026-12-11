"""Unit tests for src/refresh_machine.py, the one implementation of pullrepos, gitpullall and myupdater."""

import io
import os
import subprocess
import sys

import config_test_utils  # noqa F401
import pytest

from src import refresh_machine, refresh_report, terminal_style


def make_git_dir(tmp_path):
    os.makedirs(tmp_path / "dotfiles" / ".git")
    return str(tmp_path)


def titles(steps):
    return [step.title for step in steps]


# ---------------------------------------------------------------- where it runs


def test_resolve_git_dir_prefers_the_exported_git_dir(tmp_path):
    git_dir = make_git_dir(tmp_path)
    assert refresh_machine.resolve_git_dir({"gitDir": git_dir + "/"}, "/elsewhere/dotfiles/src/x.py") == git_dir


def test_resolve_git_dir_falls_back_to_this_checkouts_parent(tmp_path):
    git_dir = make_git_dir(tmp_path)
    script = os.path.join(git_dir, "dotfiles", "src", "refresh_machine.py")
    assert refresh_machine.resolve_git_dir({}, script) == git_dir


def test_resolve_git_dir_refuses_a_directory_without_dotfiles(tmp_path):
    assert refresh_machine.resolve_git_dir({"gitDir": str(tmp_path)}) is None


@pytest.mark.parametrize(
    "system, machine, suffix",
    [
        ("Darwin", "arm64", "git_puller_mac_arm"),
        ("Darwin", "x86_64", "git_puller_mac_x86"),
        ("Linux", "aarch64", "git_puller_arm"),
        ("Linux", "x86_64", "git_puller"),
        ("Windows", "AMD64", "git_puller.exe"),
    ],
)
def test_git_puller_binary_per_platform(system, machine, suffix):
    assert os.path.basename(refresh_machine.git_puller_binary("/g", system, machine)) == suffix


# ---------------------------------------------------------------- which steps


def test_default_steps_in_order(tmp_path):
    steps = refresh_machine.build_steps(make_git_dir(tmp_path), "Darwin", "arm64", which=lambda name: None)
    assert titles(steps) == [
        "pulling every repo",
        "checking for repos to clone",
        "syncing python environments",
        "deploying configs",
        "setting the remote desktop login",
        "advertising the tailscale routes",
        "setting the rustdesk direct ip options",
        "pruning removed configs",
    ]
    assert steps[-1].argv[-3:] == [os.path.join(tmp_path, "dotfiles", "src", "deploy_configs.py"), "prune", "--apply"]


def test_packages_run_between_the_pull_and_the_clone(tmp_path):
    steps = refresh_machine.build_steps(make_git_dir(tmp_path), "Linux", "x86_64", packages=True, which=lambda n: None)
    assert titles(steps)[:3] == ["pulling every repo", "updating os packages", "checking for repos to clone"]
    assert steps[1].argv == ["bash", os.path.join(tmp_path, "dotfiles", "scripts", "my_updater.sh")]


def test_pull_only_is_just_the_pull(tmp_path):
    assert titles(refresh_machine.build_steps(make_git_dir(tmp_path), "Darwin", "arm64", pull_only=True)) == [
        "pulling every repo"
    ]


def test_windows_uses_powershell_for_packages_and_adds_autohotkey(tmp_path):
    git_dir = make_git_dir(tmp_path)
    os.makedirs(tmp_path / "dotfiles" / "scripts")
    (tmp_path / "dotfiles" / "scripts" / "ensure_autohotkey_v2.ps1").write_text("", encoding="utf-8")
    steps = refresh_machine.build_steps(git_dir, "Windows", "AMD64", packages=True, which=lambda n: "C:/pwsh.exe")
    assert steps[1].argv[0] == "C:/pwsh.exe" and steps[1].argv[-1].endswith("my_updater.ps1")
    assert titles(steps)[-1] == "checking autohotkey"
    assert steps[-1].argv[-2:] == ["-AutoFix", "-Full"]


def test_windows_looks_for_doubled_installs_again_after_installing(tmp_path):
    git_dir = make_git_dir(tmp_path)
    steps = refresh_machine.build_steps(git_dir, "Windows", "AMD64", packages=True, which=lambda n: "C:/pwsh.exe")
    names = titles(steps)
    twice = names.index("checking for apps installed twice")
    assert twice > max(index for index, name in enumerate(names) if name.startswith("installing chosen"))
    assert steps[twice].argv[-2:] == [os.path.join(git_dir, "dotfiles", "src", "app_removals.py"), "--duplicates"]
    mac = refresh_machine.build_steps(git_dir, "Darwin", "arm64", packages=True, which=lambda n: None)
    assert "checking for apps installed twice" not in titles(mac)


# ---------------------------------------------------------------- running them


def test_execute_keeps_going_after_a_failure_and_reports_it():
    steps = [
        refresh_machine.Step("pulling every repo", ["puller"], pull=True),
        refresh_machine.Step("deploying configs", ["deploy"]),
        refresh_machine.Step("pruning removed configs", ["prune"]),
    ]
    ran = []

    def run(argv):
        ran.append(argv[0])
        return 2 if argv[0] == "deploy" else 0

    out = io.StringIO()
    failed = refresh_machine.execute(steps, out, False, run=run, pull=lambda argv, o: (0, 0), which=lambda n: "x")
    assert failed == ["deploying configs"]
    assert ran == ["deploy", "prune"]
    assert "failed with exit code 2" in out.getvalue()


def test_execute_warns_about_unpulled_repos_without_failing():
    steps = [refresh_machine.Step("pulling every repo", ["puller"], pull=True)]
    out = io.StringIO()
    failed = refresh_machine.execute(steps, out, False, pull=lambda argv, o: (0, 3))
    assert failed == []
    assert "3 repo(s) could not be pulled" in out.getvalue()


def test_the_pull_narrows_the_fetch_scopes_first(tmp_path):
    steps = refresh_machine.build_steps(make_git_dir(tmp_path), "Darwin", "arm64", pull_only=True)
    assert steps[0].before[-2:] == [os.path.join(tmp_path, "dotfiles", "src", "clone_repos.py"), "--narrow"]
    order = []

    def pull(argv, out):
        order.append("pull")
        return 0, 0

    out = io.StringIO()
    failed = refresh_machine.execute(
        steps, out, False, run=lambda argv: order.append("narrow") or 1, pull=pull, which=lambda n: "x"
    )
    assert order == ["narrow", "pull"]
    assert failed == []
    assert "narrowing the fetch scopes failed; pulling anyway" in out.getvalue()


def test_the_pull_runs_without_uv_and_says_it_did_not_narrow(tmp_path):
    steps = refresh_machine.build_steps(make_git_dir(tmp_path), "Darwin", "arm64", pull_only=True)
    out = io.StringIO()
    failed = refresh_machine.execute(
        steps, out, False, run=lambda argv: pytest.fail("ran"), pull=lambda argv, o: (0, 0), which=lambda n: None
    )
    assert failed == []
    assert "fetch scopes were not narrowed first" in out.getvalue()


def test_execute_reports_a_missing_tool_without_running_the_step():
    steps = [refresh_machine.Step("deploying configs", ["uv", "run"], needs="uv")]
    out = io.StringIO()
    failed = refresh_machine.execute(steps, out, False, run=lambda argv: pytest.fail("ran"), which=lambda n: None)
    assert failed == ["deploying configs"]
    assert "uv is not installed" in out.getvalue()


def test_unpulled_tags_match_git_pullers_output():
    assert refresh_machine.UNPULLED.match("[AUTH REQUIRED] some_repo")
    assert not refresh_machine.UNPULLED.match("[PULLED] some_repo")


def test_execute_records_every_step_with_its_outcome_time_and_family():
    steps = [
        refresh_machine.Step("deploying configs", ["deploy"], family="deploy"),
        refresh_machine.Step("pruning removed configs", ["prune"], family="prune"),
    ]
    recorded = []
    out = io.StringIO()
    refresh_machine.execute(
        steps,
        out,
        False,
        run=lambda argv: 2 if argv[0] == "deploy" else 0,
        record=lambda *cells: recorded.append(cells),
    )
    assert [cells[:2] for cells in recorded] == [("step", "deploying configs"), ("step", "pruning removed configs")]
    assert recorded[0][2].startswith("failed ") and recorded[0][2].endswith(" deploy")
    assert recorded[1][2].startswith("ok ") and recorded[1][2].endswith(" prune")


def test_a_missing_tool_is_recorded_as_a_failed_step():
    steps = [refresh_machine.Step("deploying configs", ["uv", "run"], needs="uv", family="deploy")]
    recorded = []
    refresh_machine.execute(steps, io.StringIO(), False, which=lambda n: None, record=lambda *c: recorded.append(c))
    assert recorded == [("step", "deploying configs", "failed 0.0 deploy")]


# ---------------------------------------------------------------- reading the pull


PULLER_OUTPUT = """[DIRTY] /home/me/GitHub/dotfiles (2 uncommitted):
\tsrc/a.py
\tsrc/b.py

=== No Changes ===
[NO CHANGES] /home/me/GitHub/personal_credentials

=== Pull Results ===
[UPDATED] /home/me/GitHub/dotfiles:
Updating 47942b8..9c1e2f0
Fast-forward
 src/refresh_machine.py | 10 +++---
 docs/x.md              |  2 +-
 2 files changed, 8 insertions(+), 4 deletions(-)

=== Pulled Repos ===
[PULLED] /home/me/GitHub/dotfiles

=== Errors ===
[AUTH REQUIRED] /home/me/GitHub/acme_private (Skipping)
[FAILED] /home/me/GitHub/old_repo: fatal: couldn't find remote ref master

=== Skipped: local edits overlap incoming changes (WIP protected) ===
[WIP PROTECTED] /home/me/GitHub/acme_dev:
\terror: Your local changes to the following files would be overwritten by merge:
\t\tsrc/thing.py
"""


def test_pull_log_records_one_line_per_repo_from_git_pullers_stream():
    recorded = []
    log = refresh_machine.PullLog(commits=lambda path, old, new: 3)
    for line in PULLER_OUTPUT.splitlines(keepends=True):
        log.feed(line)
    log.record(record=lambda *cells: recorded.append(cells))
    assert ("pull.dirty", "dotfiles", "2 uncommitted") in recorded
    assert ("pull.pulled", "dotfiles", "47942b8 -> 9c1e2f0  3 commits  2 files") in recorded
    assert ("pull.current", "personal_credentials", "") in recorded
    assert ("pull.auth", "acme_private", "") in recorded
    assert ("pull.failed", "old_repo", "fatal: couldn't find remote ref master") in recorded
    wip = [cells for cells in recorded if cells[0] == "pull.wip"]
    assert wip[0][1] == "acme_dev" and "src/thing.py" in wip[0][2]
    assert len(recorded) == 6


def test_pull_log_keeps_windows_repos_apart_past_the_drive_colon():
    recorded = []
    log = refresh_machine.PullLog(commits=lambda *a: 0)
    for line in [
        "[DIRTY] C:\\Users\\me\\GitHub\\dotfiles (1 uncommitted):\n",
        "[NO CHANGES] C:\\Users\\me\\GitHub\\dotfiles\n",
        "[UPDATED] C:\\Users\\me\\GitHub\\web_app:\n",
        "[PULLED] C:\\Users\\me\\GitHub\\web_app\n",
        "[FAILED] C:\\Users\\me\\GitHub\\game: fatal: no such ref was fetched\n",
    ]:
        log.feed(line)
    log.record(record=lambda *cells: recorded.append(cells))
    assert sorted(recorded) == [
        ("pull.current", "dotfiles", ""),
        ("pull.dirty", "dotfiles", "1 uncommitted"),
        ("pull.failed", "game", "fatal: no such ref was fetched"),
        ("pull.pulled", "web_app", ""),
    ]


def test_pull_log_without_a_fast_forward_line_still_reports_the_pull():
    recorded = []
    log = refresh_machine.PullLog(commits=lambda *a: 0)
    for line in ["[UPDATED] /g/repo:\n", "Already up to date.\n", "[PULLED] /g/repo\n"]:
        log.feed(line)
    log.record(record=lambda *cells: recorded.append(cells))
    assert recorded == [("pull.pulled", "repo", "")]


def test_run_pull_feeds_the_stream_to_the_log(tmp_path, monkeypatch):
    script = tmp_path / "puller.py"
    script.write_text("print('[NO CHANGES] /g/a')\nprint('[FAILED] /g/b: boom')\n")
    recorded = []
    monkeypatch.setattr(refresh_machine.refresh_report, "record", lambda *cells: recorded.append(cells))
    out = io.StringIO()
    code, unpulled = refresh_machine.run_pull([os.fspath(refresh_machine.sys.executable), str(script)], out)
    assert (code, unpulled) == (0, 1)
    assert "[FAILED] /g/b: boom" in out.getvalue()
    assert ("pull.current", "a", "") in recorded and ("pull.failed", "b", "boom") in recorded


# ---------------------------------------------------------------- the command line


def test_help_is_the_page(capsys):
    with pytest.raises(SystemExit) as exited:
        refresh_machine.main(["--help"], environ={})
    assert exited.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("\u276f refresh_machine\n")
    assert "\n// what happens\n" in out and "\n// examples\n" in out


def test_help_page_steps_match_the_default_steps(tmp_path):
    page = terminal_style.render_page(refresh_machine.HELP_PAGE.splitlines(), False, "")
    assert page.count("\n  ") > 0
    for number in range(1, 8):
        assert f"\n   {number}  " in page


def test_packages_and_pull_only_are_exclusive():
    with pytest.raises(SystemExit):
        refresh_machine.parse_args(["--packages", "--pull-only"])


def test_main_refuses_without_a_dotfiles_checkout(tmp_path, capsys):
    assert refresh_machine.main([], environ={"gitDir": str(tmp_path)}) == 1
    assert "no dotfiles checkout" in capsys.readouterr().err


def run_main_with_heads(tmp_path, monkeypatch, heads, argv=()):
    """main() with the steps recorded instead of run and dotfiles' HEAD read from ``heads``."""
    ran, restarts = [], []
    monkeypatch.setattr(refresh_machine, "execute", lambda steps, *a, **k: ran.append(titles(steps)) or [])
    heads = iter(heads)

    def run(argv):
        restarts.append(argv)
        return type("Done", (), {"returncode": 7})()

    code = refresh_machine.main(
        list(argv), environ={"gitDir": make_git_dir(tmp_path)}, run=run, head=lambda dotfiles: next(heads)
    )
    return code, ran, restarts


def test_a_pull_that_moves_dotfiles_restarts_from_the_pulled_code(tmp_path, monkeypatch):
    code, ran, restarts = run_main_with_heads(tmp_path, monkeypatch, ["old", "new"])
    assert ran == [["pulling every repo"]]
    assert code == 7
    assert restarts[0][1] == os.path.abspath(refresh_machine.__file__)
    assert restarts[0][2:] == ["--after-pull"]


def test_a_pull_that_leaves_dotfiles_alone_carries_on_in_this_process(tmp_path, monkeypatch):
    code, ran, restarts = run_main_with_heads(tmp_path, monkeypatch, ["same", "same"])
    assert restarts == []
    assert ran[0] == ["pulling every repo"]
    assert ran[1][0] == "checking for repos to clone"
    assert code == 0


def test_the_restart_skips_the_pull_and_still_counts_its_failure(tmp_path, monkeypatch, capsys):
    """The pull's result reaches the restart through the report file it inherits."""
    report = tmp_path / "report.tsv"
    report.write_text("step\tpulling every repo\tfailed 4.0 pull\npull.failed\tdotfiles\tboom\n")
    monkeypatch.setenv(refresh_report.REPORT_ENV, str(report))
    code, ran, restarts = run_main_with_heads(tmp_path, monkeypatch, [], ["--after-pull"])
    assert restarts == []
    assert "pulling every repo" not in ran[0]
    assert code == 1
    out = capsys.readouterr().out
    assert "✖ pulling every repo" in out and "1 failed" in out
    assert not report.exists()


def test_restart_argv_keeps_the_mode():
    argv = refresh_machine.restart_argv(["--packages"], script_path="/x/refresh_machine.py")
    assert argv[1:] == [os.path.abspath("/x/refresh_machine.py"), "--packages", "--after-pull"]


def test_main_sets_the_report_for_the_steps_and_clears_it_after(tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.delenv(refresh_report.REPORT_ENV, raising=False)
    monkeypatch.setattr(
        refresh_machine, "execute", lambda steps, *a, **k: seen.append(os.environ.get(refresh_report.REPORT_ENV)) or []
    )
    code = refresh_machine.main(["--pull-only"], environ={"gitDir": make_git_dir(tmp_path)})
    assert code == 0
    assert seen and seen[0].endswith(".tsv")
    assert refresh_report.REPORT_ENV not in os.environ
    assert "❯ pullrepos" in capsys.readouterr().out


def test_command_name_follows_the_mode():
    names = {(): "gitpullall", ("--packages",): "myupdater", ("--pull-only",): "pullrepos"}
    for argv, name in names.items():
        assert refresh_machine.command_name(refresh_machine.parse_args(list(argv))) == name
    assert refresh_machine.command_name(refresh_machine.parse_args(["--install-missing"])) == "installmissing"
    assert refresh_machine.command_name(refresh_machine.parse_args(["--check"])) == "gitpullall --check"


# ---------------------------------------------------------------- the check plan


def test_check_steps_are_the_read_only_twins(tmp_path):
    git_dir = make_git_dir(tmp_path)
    steps = refresh_machine.build_steps(git_dir, "Darwin", "arm64", check=True, which=lambda name: None)
    assert titles(steps) == [
        "checking every repo for upstream commits",
        "checking for repos to clone",
        "checking python environments",
        "checking deployed configs",
        "checking the remote desktop login",
        "checking the tailscale routes",
        "checking the rustdesk direct ip options",
        "checking for configs to prune",
    ]
    assert steps[0].action is not None and steps[0].argv == []
    # the prune check is the dry run: applying would delete links
    assert steps[-1].argv[-1] == "prune" and "--apply" not in steps[-1].argv


def test_check_with_packages_asks_the_updater_for_its_own_check(tmp_path):
    git_dir = make_git_dir(tmp_path)
    steps = refresh_machine.build_steps(git_dir, "Linux", "x86_64", packages=True, check=True, which=lambda name: None)
    assert steps[1].argv == ["bash", os.path.join(git_dir, "dotfiles", "scripts", "my_updater.sh"), "--check"]


def test_check_pull_only_is_just_the_fetch(tmp_path):
    steps = refresh_machine.build_steps(make_git_dir(tmp_path), "Darwin", "arm64", pull_only=True, check=True)
    assert titles(steps) == ["checking every repo for upstream commits"]


def test_repo_dirs_skips_directories_that_are_not_checkouts(tmp_path):
    os.makedirs(tmp_path / "repo" / ".git")
    os.makedirs(tmp_path / "notes")
    assert [name for name, _ in refresh_machine.repo_dirs(str(tmp_path))] == ["repo"]


def test_fetch_check_reports_only_the_repos_behind(tmp_path):
    for name in ("alpha", "beta", "gamma"):
        os.makedirs(tmp_path / name / ".git")
    answers = {
        "alpha": ("alpha", 3, ""),
        "beta": ("beta", 0, ""),
        "gamma": ("gamma", 0, "fetch failed (offline or no remote)"),
    }
    out = io.StringIO()
    code = refresh_machine.fetch_check(str(tmp_path), out, fetch=lambda entry: answers[entry[0]])
    text = out.getvalue()
    assert code == 1
    assert "alpha: 3 commit(s) behind" in text
    assert "gamma: fetch failed" in text
    assert "beta" not in text  # a repo that is current prints nothing
    assert "checked 3 repos: 1 behind" in text


def test_fetch_check_is_quiet_and_clean_when_nothing_is_behind(tmp_path):
    os.makedirs(tmp_path / "solo" / ".git")
    out = io.StringIO()
    assert refresh_machine.fetch_check(str(tmp_path), out, fetch=lambda entry: (entry[0], 0, "")) == 0
    assert "checked 1 repos: 0 behind" in out.getvalue()


def test_execute_runs_a_python_action_step():
    steps = [refresh_machine.Step("checking every repo for upstream commits", [], action=lambda out: 1)]
    out = io.StringIO()
    assert refresh_machine.execute(steps, out, False) == ["checking every repo for upstream commits"]


def test_fetch_check_records_the_repos_behind(tmp_path, monkeypatch):
    recorded = []
    monkeypatch.setattr(refresh_machine.refresh_report, "record", lambda *cells: recorded.append(cells))
    git_dir = make_git_dir(tmp_path)
    os.makedirs(tmp_path / "other" / ".git")
    results = {"dotfiles": ("dotfiles", 2, ""), "other": ("other", 0, "no upstream branch")}
    refresh_machine.fetch_check(git_dir, io.StringIO(), fetch=lambda entry: results[entry[0]])
    assert ("pull.behind", "dotfiles", "2 commits behind") in recorded
    assert ("pull.problem", "other", "no upstream branch") in recorded


# ---------------------------------------------------- missing-dependency offer


def _needs_step():
    return [refresh_machine.Step("deploying configs", ["deploy"], needs="uv")]


def test_a_missing_tool_is_offered_and_the_step_then_runs(tmp_path, monkeypatch):
    """The Pi case: no uv, so nothing could deploy and nothing offered to fix it."""
    monkeypatch.setattr(refresh_machine.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(refresh_machine, "ask_yes_no", lambda question: True)
    monkeypatch.setattr(refresh_machine.platform, "system", lambda: "Linux")
    monkeypatch.setenv("PATH", os.environ.get("PATH", ""))  # restored after the offer re-reads the user PATH
    ran = []
    installed = {"uv": False}

    def run(argv):
        ran.append(argv)
        if "bootstrap.sh" in " ".join(argv):
            installed["uv"] = True
        return 0

    out = io.StringIO()
    failed = refresh_machine.execute(
        _needs_step(), out, False, run=run, which=lambda n: "x" if installed["uv"] else None, dotfiles=str(tmp_path)
    )
    assert failed == []
    assert ran[0] == ["bash", os.path.join(str(tmp_path), "scripts", "bootstrap.sh"), "--only", "uv", "--yes"]
    assert ran[1] == ["deploy"], "the step must run once its tool exists"


def test_declining_the_offer_fails_the_step_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(refresh_machine.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(refresh_machine, "ask_yes_no", lambda question: False)
    out = io.StringIO()
    failed = refresh_machine.execute(
        _needs_step(),
        out,
        False,
        run=lambda argv: pytest.fail("ran something after declining"),
        which=lambda n: None,
        dotfiles=str(tmp_path),
    )
    assert failed == ["deploying configs"]
    assert "not installed, so this step cannot run" in out.getvalue()


def test_nothing_is_offered_without_a_terminal(tmp_path, monkeypatch):
    """The elitedesk crontab must behave exactly as it did before the offer existed."""
    monkeypatch.setattr(refresh_machine.sys.stdin, "isatty", lambda: False)
    out = io.StringIO()
    failed = refresh_machine.execute(
        _needs_step(),
        out,
        False,
        run=lambda argv: pytest.fail("installed unattended"),
        which=lambda n: None,
        dotfiles=str(tmp_path),
    )
    assert failed == ["deploying configs"]
    assert "bootstrap" not in out.getvalue()


def test_no_offer_when_the_dotfiles_path_is_unknown(monkeypatch):
    monkeypatch.setattr(refresh_machine.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(refresh_machine, "ask_yes_no", lambda question: pytest.fail("asked with no installer"))
    out = io.StringIO()
    assert refresh_machine.execute(_needs_step(), out, False, which=lambda n: None) == ["deploying configs"]


def test_a_failed_install_still_fails_the_step(tmp_path, monkeypatch):
    monkeypatch.setattr(refresh_machine.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(refresh_machine, "ask_yes_no", lambda question: True)
    out = io.StringIO()
    failed = refresh_machine.execute(
        _needs_step(), out, False, run=lambda argv: 1, which=lambda n: None, dotfiles=str(tmp_path)
    )
    assert failed == ["deploying configs"]
    assert "bootstrap could not install uv" in out.getvalue()


def test_bootstrap_argv_asks_the_repos_own_installer():
    argv = refresh_machine.bootstrap_argv("/repos/dotfiles", "uv", system="Linux")
    assert argv == ["bash", os.path.join("/repos/dotfiles", "scripts", "bootstrap.sh"), "--only", "uv", "--yes"]


def test_bootstrap_argv_on_windows_runs_the_powershell_bootstrap_not_bash():
    # a bare "bash" on Windows is System32's WSL launcher, which mangles the Windows path
    argv = refresh_machine.bootstrap_argv(
        "C:/repos/dotfiles", "uv", system="Windows", which=lambda n: "C:/pwsh.exe" if n == "pwsh" else None
    )
    assert argv == [
        "C:/pwsh.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        os.path.join("C:/repos/dotfiles", "scripts", "bootstrap.ps1"),
        "-Only",
        "uv",
        "-AssumeYes",
    ]
    assert "bash" not in argv


def test_add_user_path_appends_only_the_entries_the_process_lacks():
    environ = {"PATH": ";".join(["C:\\Windows", "C:\\Tools\\"])}
    added = refresh_machine.add_user_path(environ, ["C:\\tools", "C:\\Users\\jason\\.local\\bin"])
    assert added == ["C:\\Users\\jason\\.local\\bin"]
    assert environ["PATH"].split(";")[-1] == "C:\\Users\\jason\\.local\\bin"
    assert refresh_machine.add_user_path(environ, ["C:\\Users\\jason\\.local\\bin"]) == []


# ------------------------------------------------- app-list installs


def test_a_plain_pull_never_offers_app_installs(tmp_path):
    steps = refresh_machine.build_steps(str(tmp_path), "Darwin", "arm64", which=lambda n: "/bin/" + n)
    assert not any("missing" in step.title or "chosen" in step.title for step in steps)


def test_myupdater_asks_every_installer_before_any_installs(tmp_path):
    present = {"dnf", "flatpak"}
    steps = refresh_machine.build_steps(
        str(tmp_path), "Linux", "x86_64", packages=True, which=lambda n: "/bin/" + n if n in present else None
    )
    titles = [s.title for s in steps if "missing" in s.title or "chosen" in s.title]
    assert titles == [
        "choosing missing dnf apps",
        "choosing missing flatpaks",
        "installing chosen dnf apps",
        "installing chosen flatpaks",
    ]


def test_app_phases_pass_the_phase_and_one_shared_plan(tmp_path):
    seen = []

    class Done:
        returncode = 0

    def fake_run(argv, env):
        seen.append((argv, env["APP_PHASE"], env["APP_PLAN"]))
        return Done()

    steps = refresh_machine.build_steps(str(tmp_path), "Darwin", "arm64", packages=True, which=lambda n: "/bin/" + n)
    for step in steps:
        if step.title in ("choosing missing mac apps", "installing chosen mac apps"):
            phase = step.action.args[-1]
            phase.func(*phase.args, None, run=fake_run)
    assert [phase for _, phase, _ in seen] == ["ask", "install"]
    assert seen[0][2] == seen[1][2] == refresh_machine.app_plan_path()
    assert seen[0][0][1].endswith(os.path.join("scripts", "install_mac_apps.sh"))


def test_linux_gets_every_package_manager_it_actually_has(tmp_path):
    """An apt box with flatpak needs both lists, so this is not first-match."""
    present = {"apt-get", "flatpak"}
    installers = refresh_machine.app_list_installers(
        str(tmp_path), "Linux", which=lambda n: "/bin/" + n if n in present else None
    )
    titles = [title for title, _ in installers]
    assert titles == ["apt apps", "flatpaks"]


def test_a_linux_box_with_no_known_manager_gets_no_installer(tmp_path):
    assert refresh_machine.app_list_installers(str(tmp_path), "Linux", which=lambda n: None) == []


def test_windows_runs_the_choco_and_winget_installers_through_powershell(tmp_path):
    installers = refresh_machine.app_list_installers(str(tmp_path), "Windows", which=lambda n: "/bin/" + n)
    assert [title for title, _ in installers] == ["choco apps", "winget apps"]
    for _, argv in installers:
        assert argv[0].endswith("pwsh") and "-NoProfile" in argv
    assert installers[0][1][-1].endswith("install_windows_apps_with_chocolatey.ps1")
    assert installers[1][1][-1].endswith("install_windows_apps_with_winget.ps1")


# %%
# The closing page #


def page_text(report, lines, **kwargs):
    report.write_text("".join("\t".join(cells) + "\n" for cells in lines))
    kwargs.setdefault("size", (100, 40))
    return refresh_machine.page(str(report), "myupdater", "envy", "2026-10-09 14:02", 134, False, **kwargs)


def test_the_page_ends_with_the_listed_apps_that_are_missing(tmp_path):
    found = {"missing": ["choco:dbeaver", "cask:slack"], "elsewhere": ["choco:tailscale"]}
    text = page_text(
        tmp_path / "r.tsv", [("step", "deploying configs", "ok 1.0 deploy")], missing=found, asked_missing=True
    )
    assert text.index("deploying configs") < text.index("choco:dbeaver")
    assert "cask:slack" in text and "listed, not installed" in text
    assert "choco:tailscale" in text and "not by the manager its list names" in text


def test_the_page_says_when_missing_apps_could_not_be_checked(tmp_path):
    text = page_text(tmp_path / "r.tsv", [], missing=None, asked_missing=True)
    assert "could not work out which listed apps are installed" in text


def test_the_page_lists_the_upgrades_with_arrows_and_the_failures_with_their_reason(tmp_path):
    lines = [
        ("step", "updating os packages", "failed 40.0 package"),
        ("package.upgraded", "brew:node", "22.1.0 -> 22.2.0"),
        ("package.failed", "choco:obs-studio", "its files are open in: claude"),
        ("package.log", "", "C:/logs/upgrades.log"),
    ]
    text = page_text(tmp_path / "r.tsv", lines)
    assert "✖ updating os packages" in text and "1 upgraded  1 failed" in text
    assert "22.1.0 → 22.2.0" in text
    assert "choco:obs-studio" in text and "its files are open in: claude" in text
    assert "full output: C:/logs/upgrades.log" in text


def test_the_page_says_nothing_about_apps_when_not_asked(tmp_path):
    assert "listed" not in page_text(tmp_path / "r.tsv", [("step", "deploying configs", "ok 1.0 deploy")])


def test_the_page_names_the_ignore_file_for_ignored_apps(tmp_path):
    found = {
        "missing": [],
        "elsewhere": [],
        "ignored": ["brew:docker"],
        "ignore-file": ["/home/me/.dotfiles_ignored_apps"],
    }
    text = page_text(tmp_path / "r.tsv", [], missing=found, asked_missing=True)
    assert "ignored here by /home/me/.dotfiles_ignored_apps: brew:docker" in text


def test_missing_apps_reads_one_entry_per_line(tmp_path):
    class Done:
        returncode = 0
        stdout = "missing choco:dbeaver\n\nmissing cask:slack\nelsewhere choco:tailscale\n"

    found = refresh_machine.missing_apps(str(tmp_path), capture=lambda *a, **k: Done(), which=lambda n: "/bin/uv")
    assert found["missing"] == ["choco:dbeaver", "cask:slack"]
    assert found["elsewhere"] == ["choco:tailscale"]


def test_missing_apps_is_unknown_without_uv(tmp_path):
    assert refresh_machine.missing_apps(str(tmp_path), which=lambda n: None) is None


def test_the_page_paints_every_role_it_asks_for(tmp_path):
    """Every role the page asks for must be a terminal_style token; a missing one is a KeyError mid-run."""
    missing = {"missing": ["dnf:htop"], "elsewhere": ["choco:slack"], "ignored": ["dnf:samba"], "ignore-file": ["/i"]}
    lines = [
        ("step", "pulling every repo", "ok 3.0 pull"),
        ("step", "deploying configs", "failed 1.0 deploy"),
        ("pull.pulled", "dotfiles", "a -> b  1 commit"),
        ("pull.wip", "acme_dev", "x.py"),
        ("pull.current", "other", ""),
        ("deploy.changed", "zshrc", "linked ~/.zshrc"),
        ("deploy.skipped", "nut", "missing /etc/nut/x"),
        ("prune.removed", "~/.old", "retired"),
    ]
    (tmp_path / "r.tsv").write_text("".join("\t".join(cells) + "\n" for cells in lines))
    text = refresh_machine.page(
        str(tmp_path / "r.tsv"), "gitpullall", "envy", "now", 5, True, missing=missing, asked_missing=True
    )
    assert "dnf:samba" in text and "choco:slack" in text and "\033[" in text


def test_package_steps_stand_down_while_a_release_upgrade_waits(tmp_path):
    """Any dnf transaction before the reboot can throw a downloaded release upgrade away."""
    ran = []
    out = io.StringIO()
    code = refresh_machine.unless_release_pending(
        str(tmp_path), "Linux", lambda out: ran.append(1) or 0, out, pending=lambda d, s: "44"
    )
    assert code == 0 and ran == []
    assert "release 44 is downloaded" in out.getvalue()


def test_package_steps_run_when_no_release_upgrade_waits(tmp_path):
    ran = []
    refresh_machine.unless_release_pending(
        str(tmp_path), "Linux", lambda out: ran.append(1) or 0, io.StringIO(), pending=lambda d, s: ""
    )
    assert ran == [1]


def test_myupdater_gates_the_removal_and_install_steps_on_a_pending_release(tmp_path):
    present = {"dnf"}
    steps = refresh_machine.build_steps(
        str(tmp_path), "Linux", "x86_64", packages=True, which=lambda n: "/bin/" + n if n in present else None
    )
    gated = [s.title for s in steps if s.action is not None and s.action.func is refresh_machine.unless_release_pending]
    assert gated == ["checking for apps to remove", "choosing missing dnf apps", "installing chosen dnf apps"]


def test_only_linux_asks_about_a_pending_release(tmp_path):
    def boom(*args, **kwargs):
        raise AssertionError("should not be asked")

    assert refresh_machine.pending_release(str(tmp_path), "Darwin", capture=boom) == ""


# ------------------------------------------------- installmissing


def test_install_missing_asks_and_installs_with_the_ignored_apps_offered(tmp_path):
    steps = refresh_machine.build_steps(
        str(tmp_path), "Darwin", "arm64", install_missing=True, which=lambda n: "/bin/" + n
    )
    titles = [s.title for s in steps]
    # gitpullall's steps plus the app offer, with no package upgrade or removal in between
    assert "updating os packages" not in titles and "checking for apps to remove" not in titles
    assert titles.index("pruning removed configs") < titles.index("choosing missing mac apps")
    assert titles.index("choosing missing mac apps") < titles.index("installing chosen mac apps")
    argv = next(s.argv for s in steps if s.title == "choosing missing mac apps")
    assert argv[:3] == ["env", "OFFER_IGNORED=1", "bash"]
    assert argv[3].endswith(os.path.join("scripts", "install_mac_apps.sh"))


def test_myupdater_never_offers_the_ignored_apps(tmp_path):
    steps = refresh_machine.build_steps(str(tmp_path), "Darwin", "arm64", packages=True, which=lambda n: "/bin/" + n)
    argv = next(s.argv for s in steps if s.title == "choosing missing mac apps")
    assert "OFFER_IGNORED=1" not in argv


def test_install_missing_passes_the_switch_to_the_windows_installers(tmp_path):
    plain = refresh_machine.app_list_installers(str(tmp_path), "Windows", which=lambda n: "/bin/" + n)
    forced = refresh_machine.app_list_installers(
        str(tmp_path), "Windows", which=lambda n: "/bin/" + n, offer_ignored=True
    )
    assert all("-OfferIgnored" not in argv for _, argv in plain)
    assert all(argv[-1] == "-OfferIgnored" for _, argv in forced)


def test_install_missing_and_packages_are_one_or_the_other():
    with pytest.raises(SystemExit):
        refresh_machine.parse_args(["--packages", "--install-missing"])


# ---------------------------------------------------------------- a python upgraded mid-run


def test_the_interpreter_is_gone_only_once_its_library_was_there_and_no_longer_is(monkeypatch):
    assert refresh_machine.interpreter_gone() is False
    assert refresh_machine.interpreter_gone(exists=lambda path: False) is True
    monkeypatch.setattr(refresh_machine, "STDLIB_AT_START", False)
    assert refresh_machine.interpreter_gone(exists=lambda path: False) is False


def test_replacement_python_is_the_first_one_that_starts():
    probed = []

    def run(argv, capture_output):
        probed.append(argv[0])
        return type("Done", (), {"returncode": 0 if argv[0] == "/new/python" else 1})()

    def which(name):
        return {"python3": "/broken/python3", "python": "/new/python"}[name]

    assert refresh_machine.replacement_python(gone=lambda: True, which=which, run=run) == "/new/python"
    assert probed == ["/broken/python3", "/new/python"]


def test_replacement_python_is_none_while_intact_and_when_nothing_starts():
    def never(argv, capture_output):
        raise OSError("gone")

    assert refresh_machine.replacement_python(gone=lambda: False, run=lambda *a, **k: pytest.fail("probed")) is None
    assert refresh_machine.replacement_python(gone=lambda: True, which=lambda name: None, run=never) is None


def test_execute_stops_after_the_step_that_removed_python_once_it_is_recorded():
    steps = [
        refresh_machine.Step("updating os packages", ["upgrade"], family="package"),
        refresh_machine.Step("deploying configs", ["deploy"], family="deploy"),
    ]
    ran, recorded = [], []
    with pytest.raises(refresh_machine.InterpreterReplaced) as raised:
        refresh_machine.execute(
            steps,
            io.StringIO(),
            False,
            run=lambda argv: ran.append(argv[0]) or 0,
            record=lambda *cells: recorded.append(cells[1]),
            replacement=lambda: "/new/python",
        )
    assert raised.value.python == "/new/python"
    assert ran == ["upgrade"]
    assert recorded == ["updating os packages"]


def test_a_removed_python_hands_the_rest_of_the_run_to_the_new_one(tmp_path, monkeypatch):
    restarts = []

    def execute(steps, *args, **kwargs):
        if len(steps) > 1:
            raise refresh_machine.InterpreterReplaced("/new/python")
        return []

    def run(argv):
        restarts.append(argv)
        return type("Done", (), {"returncode": 7})()

    monkeypatch.setattr(refresh_machine, "execute", execute)
    code = refresh_machine.main(
        ["--packages"], environ={"gitDir": make_git_dir(tmp_path)}, run=run, head=lambda dotfiles: "same"
    )
    assert code == 7
    assert restarts == [["/new/python", os.path.abspath(refresh_machine.__file__), "--packages", "--resume"]]


def test_the_resumed_run_skips_every_step_the_report_holds(tmp_path, monkeypatch, capsys):
    report = tmp_path / "report.tsv"
    report.write_text(
        "step\tpulling every repo\tok 4.0 pull\n"
        "step\tupdating os packages\tfailed 60.0 package\n"
        "package.upgraded\tbrew:python@3.14\t3.14.8 -> 3.14.8_2\n"
    )
    monkeypatch.setenv(refresh_report.REPORT_ENV, str(report))
    code, ran, restarts = run_main_with_heads(tmp_path, monkeypatch, [], ["--packages", "--resume"])
    assert restarts == []
    assert len(ran) == 1 and ran[0][0] == "checking for repos to clone"
    assert "updating os packages" not in ran[0]
    out = capsys.readouterr().out
    assert "✖ updating os packages" in out and "python@3.14" in out
    assert code == 1
    assert not report.exists()


def test_restart_argv_resumes_on_the_given_python_without_repeating_the_flag():
    argv = refresh_machine.restart_argv(
        ["--packages", "--resume"], script_path="/x/refresh_machine.py", flag="--resume", python="/new/python"
    )
    assert argv == ["/new/python", os.path.abspath("/x/refresh_machine.py"), "--packages", "--resume"]


def test_the_app_plan_follows_the_report_a_restart_inherits(tmp_path, monkeypatch):
    monkeypatch.delenv(refresh_report.REPORT_ENV, raising=False)
    own = refresh_machine.app_plan_path()
    assert own == refresh_machine.report_path() + ".apps" and str(os.getpid()) in own
    monkeypatch.setenv(refresh_report.REPORT_ENV, str(tmp_path / "parent.tsv"))
    assert refresh_machine.app_plan_path() == str(tmp_path / "parent.tsv") + ".apps"


def test_read_drops_a_byte_order_mark_a_windows_writer_left(tmp_path):
    report = tmp_path / "report.tsv"
    report.write_bytes(b"\xef\xbb\xbfstep\tdeploying configs\tok 1.0 deploy\n")
    assert refresh_report.read(str(report)) == [("step", "deploying configs", "ok 1.0 deploy")]


def test_the_closing_page_draws_with_nothing_left_to_import(tmp_path):
    """
    The 2026-10-13 crash: by the time the page is drawn an upgrade may have
    deleted this python's standard library, so nothing between the last step
    and the page may need a module (or a codec) the process has not loaded.
    The child blocks every further import, then runs main() to its page.
    """
    git_dir = make_git_dir(tmp_path)
    src = os.path.dirname(os.path.abspath(refresh_machine.__file__))
    script = (
        "import sys\n"
        f"sys.path.insert(0, {src!r})\n"
        "import refresh_machine, refresh_report\n"
        "def execute(steps, *args, **kwargs):\n"
        "    for step in steps:\n"
        "        refresh_report.record('step', step.title, refresh_report.step_detail('ok', 1.0, step.family))\n"
        "    sys.meta_path[:] = []\n"
        "    sys.path[:] = []\n"
        "    sys.path_importer_cache.clear()\n"
        "    return []\n"
        "refresh_machine.execute = execute\n"
        f"code = refresh_machine.main(['--pull-only'], environ={{'gitDir': {git_dir!r}}})\n"
        "sys.stdout.flush()\n"
        "raise SystemExit(code)\n"
    )
    environ = {key: value for key, value in os.environ.items() if key != refresh_report.REPORT_ENV}
    # The child writes in its own stdout codec (cp1252 into a pipe on Windows,
    # so the page's middle dot arrives as 0xb7); only the ascii text is asserted.
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environ,
    )
    assert done.returncode == 0, done.stderr
    assert "pulling every repo" in done.stdout
