"""Unit tests for src/ticket_pr.py — no network, no credentials."""

import json
import re
import urllib.parse

import pytest

from src import context_leak_check, ticket_pr


@pytest.fixture(autouse=True)
def no_sibling_contexts(monkeypatch):
    """The outgoing leak check reads the sibling credentials repos; tests never see this machine's."""
    monkeypatch.setattr(ticket_pr, "leak_checker", lambda: context_leak_check)
    monkeypatch.setattr(context_leak_check, "derive_contexts", lambda parent=None: {})


# ---------------------------------------------------------------- env files


def test_parse_env_file(tmp_path):
    env_file = tmp_path / "test.env"
    env_file.write_text(
        "# comment\n"
        "\n"
        "PLAIN=value\n"
        "export EXPORTED=yes\n"
        'QUOTED="with spaces"\n'
        "SINGLE='single'\n"
        "EQUALS=a=b=c\n"
        "not a kv line\n"
    )
    parsed = ticket_pr.parse_env_file(str(env_file))
    assert parsed == {
        "PLAIN": "value",
        "EXPORTED": "yes",
        "QUOTED": "with spaces",
        "SINGLE": "single",
        "EQUALS": "a=b=c",
    }


def test_load_env_files_does_not_override_real_env(tmp_path, monkeypatch):
    env_file = tmp_path / "test.env"
    env_file.write_text("TICKET_PR_TEST_A=from_file\nTICKET_PR_TEST_B=from_file\n")
    monkeypatch.setenv("TICKET_PR_TEST_A", "from_env")
    monkeypatch.delenv("TICKET_PR_TEST_B", raising=False)
    ticket_pr.load_env_files([str(env_file)])
    import os

    assert os.environ["TICKET_PR_TEST_A"] == "from_env"
    assert os.environ["TICKET_PR_TEST_B"] == "from_file"


def test_load_env_files_missing_file():
    with pytest.raises(SystemExit):
        ticket_pr.load_env_files(["/nonexistent/path.env"])


# ---------------------------------------------------------------- github auth


def test_github_token_prefers_env_var(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok_env")
    assert ticket_pr.github_token() == "tok_env"


def test_github_token_env_indirection(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN_ENV", "GH_PAT_ACME")
    monkeypatch.setenv("GH_PAT_ACME", "tok_acme")
    assert ticket_pr.github_token() == "tok_acme"


def test_github_token_env_indirection_beats_direct_token(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok_wrong_account")
    monkeypatch.setenv("GITHUB_TOKEN_ENV", "GH_PAT_ACME")
    monkeypatch.setenv("GH_PAT_ACME", "tok_acme")
    assert ticket_pr.github_token() == "tok_acme"


def test_github_token_env_indirection_unset_target_errors(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN_ENV", "GH_PAT_ACME")
    monkeypatch.delenv("GH_PAT_ACME", raising=False)
    with pytest.raises(SystemExit, match="GH_PAT_ACME"):
        ticket_pr.github_token()


def test_github_token_errors_when_nothing_available(monkeypatch):
    for var in ("GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN_ENV"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(SystemExit):
        ticket_pr.github_token()


# ---------------------------------------------------------------- repo parsing


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:owner/name.git",
        "https://github.com/owner/name.git",
        "https://github.com/owner/name",
        "ssh://git@github.com/owner/name.git",
    ],
)
def test_resolve_repo_parses_origin_urls(monkeypatch, url):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: url)
    assert ticket_pr.resolve_repo(None) == "owner/name"


def test_resolve_repo_explicit_wins(monkeypatch):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: pytest.fail("should not call git"))
    assert ticket_pr.resolve_repo("owner/name") == "owner/name"


@pytest.mark.parametrize(
    "url",
    [
        "git@bitbucket.org:workspace/slug.git",
        "git@ssh.bitbucket.org:workspace/slug.git",
        "https://bitbucket.org/workspace/slug.git",
        "https://bitbucket.org/workspace/slug",
    ],
)
def test_resolve_repo_parses_bitbucket_urls(monkeypatch, url):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: url)
    assert ticket_pr.resolve_repo(None) == "workspace/slug"


def test_resolve_provider_from_origin(monkeypatch):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "git@bitbucket.org:ws/slug.git")
    assert ticket_pr.resolve_provider(None) == "bitbucket"
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "git@github.com:owner/name.git")
    assert ticket_pr.resolve_provider(None) == "github"


def test_resolve_provider_bitbucket_prefix(monkeypatch):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: pytest.fail("should not call git"))
    assert ticket_pr.resolve_provider("bitbucket:ws/slug") == "bitbucket"
    assert ticket_pr.resolve_repo("bitbucket:ws/slug") == "ws/slug"


def test_bitbucket_token_env_indirection(monkeypatch):
    monkeypatch.delenv("BITBUCKET_TOKEN", raising=False)
    monkeypatch.setenv("BITBUCKET_TOKEN_ENV", "BB_TOKEN_ACME")
    monkeypatch.setenv("BB_TOKEN_ACME", "sekrit")
    assert ticket_pr.bitbucket_token() == "sekrit"


def test_bitbucket_token_indirection_unset_target_errors(monkeypatch):
    monkeypatch.setenv("BITBUCKET_TOKEN_ENV", "BB_TOKEN_ACME")
    monkeypatch.delenv("BB_TOKEN_ACME", raising=False)
    with pytest.raises(SystemExit):
        ticket_pr.bitbucket_token()


def test_bucket_bitbucket_status():
    assert ticket_pr.bucket_bitbucket_status({"state": "SUCCESSFUL"}) == "pass"
    assert ticket_pr.bucket_bitbucket_status({"state": "INPROGRESS"}) == "pending"
    assert ticket_pr.bucket_bitbucket_status({"state": "STOPPED"}) == "skip"
    assert ticket_pr.bucket_bitbucket_status({"state": "FAILED"}) == "fail"
    assert ticket_pr.bucket_bitbucket_status({}) == "fail"


# ---------------------------------------------------------------- check bucketing


def test_bucket_check_run():
    assert ticket_pr.bucket_check_run({"status": "in_progress"}) == "pending"
    assert ticket_pr.bucket_check_run({"status": "queued"}) == "pending"
    ok = {"status": "completed", "conclusion": "success"}
    assert ticket_pr.bucket_check_run(ok) == "pass"
    assert ticket_pr.bucket_check_run({**ok, "conclusion": "neutral"}) == "pass"
    assert ticket_pr.bucket_check_run({**ok, "conclusion": "skipped"}) == "skip"
    assert ticket_pr.bucket_check_run({**ok, "conclusion": "cancelled"}) == "skip"
    assert ticket_pr.bucket_check_run({**ok, "conclusion": "failure"}) == "fail"
    assert ticket_pr.bucket_check_run({**ok, "conclusion": "timed_out"}) == "fail"
    assert ticket_pr.bucket_check_run({**ok, "conclusion": "action_required"}) == "fail"


def test_bucket_commit_status():
    assert ticket_pr.bucket_commit_status({"state": "success"}) == "pass"
    assert ticket_pr.bucket_commit_status({"state": "pending"}) == "pending"
    assert ticket_pr.bucket_commit_status({"state": "failure"}) == "fail"
    assert ticket_pr.bucket_commit_status({"state": "error"}) == "fail"


def test_rollup_ignores_approval_gate_and_reports_green():
    entries = [
        {"name": "linter", "bucket": "pass"},
        {"name": "Mergeable: HelloTech approval", "bucket": "pending"},
        {"name": "Preview Environment / deploy", "bucket": "skip"},
        {"name": "pr-docker-push", "bucket": "pass"},
    ]
    report = ticket_pr.rollup(entries, ["approval"])
    assert report["green"] is True
    assert report["failed"] == []
    assert report["pending"] == []
    assert report["passed"] == 2
    assert report["skipped"] == 1
    assert report["ignored"] == [{"name": "Mergeable: HelloTech approval", "bucket": "pending"}]


def test_rollup_carries_a_failed_checks_details():
    entries = [
        {
            "name": "SonarQube Code Analysis",
            "bucket": "fail",
            "details": {"details_url": "https://sonar/x", "title": "Quality Gate failed", "summary": "2 new issues"},
        },
        {"name": "linter", "bucket": "pass", "details": {"details_url": None}},
    ]
    report = ticket_pr.rollup(entries, [])
    assert report["failed"] == ["SonarQube Code Analysis"]
    assert report["failed_details"] == [
        {
            "name": "SonarQube Code Analysis",
            "details_url": "https://sonar/x",
            "title": "Quality Gate failed",
            "summary": "2 new issues",
        }
    ]


def test_check_run_details_reads_output_and_link():
    run = {"details_url": "https://ci/run/1", "output": {"title": "t", "summary": "s"}}
    assert ticket_pr.check_run_details(run) == {"details_url": "https://ci/run/1", "title": "t", "summary": "s"}
    assert ticket_pr.check_run_details({}) == {"details_url": None, "title": None, "summary": None}


def test_failed_check_run_carries_its_annotations(monkeypatch):
    run = {
        "name": "SonarQube Code Analysis",
        "status": "completed",
        "conclusion": "failure",
        "started_at": "2026-10-12T19:00:00Z",
        "output": {"title": "Quality Gate failed", "annotations_count": 1, "annotations_url": "https://api/ann/1"},
    }
    passing = {
        "name": "linter",
        "status": "completed",
        "conclusion": "success",
        "started_at": "2026-10-12T19:00:00Z",
        "output": {"annotations_count": 3, "annotations_url": "https://api/ann/2"},
    }
    calls = []

    def fake_http(method, url, headers, **kwargs):
        calls.append(url)
        if "/check-runs" in url:
            return {"check_runs": [run, passing]}
        if url.startswith("https://api/ann/1"):
            return [
                {
                    "path": "src/x.py",
                    "start_line": 7,
                    "annotation_level": "failure",
                    "title": "python:S5754",
                    "message": "Specify an exception class",
                }
            ]
        return {"statuses": []}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    entries, _ = ticket_pr.collect_check_entries("acme/repo", "abc", {})

    by_name = {e["name"]: e for e in entries}
    assert by_name["SonarQube Code Analysis"]["details"]["annotations"] == [
        {
            "path": "src/x.py",
            "line": 7,
            "level": "failure",
            "title": "python:S5754",
            "message": "Specify an exception class",
        }
    ]
    assert "annotations" not in by_name["linter"]["details"]
    assert not any(url.startswith("https://api/ann/2") for url in calls)


def test_check_run_without_annotations_makes_no_request(monkeypatch):
    monkeypatch.setattr(ticket_pr, "http_json", lambda *a, **k: pytest.fail("no request expected"))
    assert ticket_pr.check_run_annotations({"output": {"annotations_count": 0}}, {}) == []
    assert ticket_pr.check_run_annotations({}, {}) == []


def test_rollup_not_green_on_failure_or_pending():
    failing = ticket_pr.rollup([{"name": "linter", "bucket": "fail"}], [])
    assert failing["green"] is False and failing["failed"] == ["linter"]
    pending = ticket_pr.rollup([{"name": "wiz", "bucket": "pending"}], [])
    assert pending["green"] is False and pending["pending"] == ["wiz"]


# ---------------------------------------------------------------- dry run (no network)


def _run_cli(argv, monkeypatch, capsys):
    monkeypatch.setattr(
        ticket_pr.urllib.request,
        "urlopen",
        lambda *a, **k: pytest.fail("dry-run must not touch the network"),
    )
    ticket_pr.main(argv)
    return capsys.readouterr().out


def test_create_ticket_dry_run(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    out = _run_cli(
        ["--dry-run", "create-ticket", "--project", "ACME", "--summary", "Test ticket"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://example.atlassian.net/rest/api/2/issue" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result == {"key": "DRY-0", "url": "https://example.atlassian.net/browse/DRY-0"}


def test_get_ticket_dry_run_requests_description(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    out = _run_cli(["--dry-run", "get-ticket", "--key", "ACME-401"], monkeypatch, capsys)
    assert (
        "[dry-run] GET https://example.atlassian.net/rest/api/2/issue/ACME-401"
        "?fields=summary,status,issuetype,priority,assignee,reporter,labels,"
        "created,updated,parent,description,attachment"
    ) in out


def test_get_ticket_reports_everything(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    issue = {
        "key": "ACME-401",
        "fields": {
            "summary": "Fix the thing",
            "status": {"name": "In Progress"},
            "issuetype": {"name": "Bug"},
            "priority": {"name": "High"},
            "assignee": {"displayName": "Sam"},
            "reporter": {"displayName": "Alex"},
            "labels": ["mec"],
            "created": "2026-08-30T09:00:00.000+0000",
            "updated": "2026-09-02T10:00:00.000+0000",
            "parent": {"key": "ACME-400"},
            "description": "Steps:\n1. run it\n2. watch it break",
            "attachment": [
                {
                    "filename": "layout.png",
                    "mimeType": "image/png",
                    "size": 3,
                    "created": "2026-09-02T10:00:00.000+0000",
                    "author": {"displayName": "Sam"},
                    "content": "https://example.atlassian.net/rest/api/3/attachment/content/1",
                }
            ],
        },
    }
    # two pages of one comment each: the walker must follow startAt to total
    pages = {
        "startAt=0": {
            "total": 2,
            "comments": [
                {"author": {"displayName": "Alex"}, "created": "2026-09-01T10:00:00.000+0000", "body": "Repro attached"}
            ],
        },
        "startAt=1": {
            "total": 2,
            "comments": [
                {"author": {"displayName": "Sam"}, "created": "2026-09-02T10:00:00.000+0000", "body": "On it"}
            ],
        },
    }
    calls = []

    def fake_http(method, url, headers, **kwargs):
        calls.append(url)
        if "/comment?" in url:
            return next(page for marker, page in pages.items() if marker in url)
        return issue

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    monkeypatch.setattr(ticket_pr, "http_bytes", lambda url, headers: b"png")
    ticket_pr.main(["get-ticket", "--key", "ACME-401", "--attachments-dir", str(tmp_path)])
    out = capsys.readouterr().out
    assert out.splitlines()[0] == (f"ACME-401 [In Progress] Fix the thing (2 comments, 1 attachments in {tmp_path})")
    result = json.loads(out.strip().splitlines()[-1])
    saved = tmp_path / "layout.png"
    assert saved.read_bytes() == b"png"
    assert result == {
        "key": "ACME-401",
        "summary": "Fix the thing",
        "status": "In Progress",
        "type": "Bug",
        "priority": "High",
        "assignee": "Sam",
        "reporter": "Alex",
        "labels": ["mec"],
        "created": "2026-08-30T09:00:00.000+0000",
        "updated": "2026-09-02T10:00:00.000+0000",
        "parent": "ACME-400",
        "description": "Steps:\n1. run it\n2. watch it break",
        "comments": [
            {"author": "Alex", "created": "2026-09-01T10:00:00.000+0000", "body": "Repro attached"},
            {"author": "Sam", "created": "2026-09-02T10:00:00.000+0000", "body": "On it"},
        ],
        "attachments": [
            {
                "filename": "layout.png",
                "author": "Sam",
                "created": "2026-09-02T10:00:00.000+0000",
                "mime_type": "image/png",
                "size": 3,
                "path": str(saved),
            }
        ],
        "url": "https://example.atlassian.net/browse/ACME-401",
    }
    assert sum("/comment?" in c for c in calls) == 2


def test_search_tickets_dry_run_hits_the_cloud_search_endpoint(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    out = _run_cli(
        ["--dry-run", "search-tickets", "--jql", 'project = ACME AND text ~ "thing"', "--max-results", "5"],
        monkeypatch,
        capsys,
    )
    assert (
        "[dry-run] GET https://example.atlassian.net/rest/api/3/search/jql"
        "?jql=project+%3D+ACME+AND+text+~+%22thing%22"
        "&fields=summary%2Cstatus%2Cissuetype%2Cassignee%2Ccreated%2Cupdated"
        "&maxResults=5"
    ) in out


def test_search_tickets_lists_hits_and_ends_with_json(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    found = {
        "issues": [
            {
                "key": "ACME-7",
                "fields": {
                    "summary": "Pod cannot reach Vault",
                    "status": {"name": "Open"},
                    "issuetype": {"name": "Bug"},
                    "assignee": {"displayName": "Sam"},
                    "created": "2026-09-09T10:00:00.000+0000",
                    "updated": "2026-09-10T10:00:00.000+0000",
                },
            },
            {"key": "ACME-3", "fields": {"summary": "Older", "status": {"name": "Done"}}},
        ]
    }
    monkeypatch.setattr(ticket_pr, "http_json", lambda m, url, *a, **k: found)
    ticket_pr.main(["search-tickets", "--jql", "project = ACME"])
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "2 ticket(s) for: project = ACME"
    assert out.splitlines()[1] == "  ACME-7 [Open] Pod cannot reach Vault"
    result = json.loads(out.strip().splitlines()[-1])
    assert result["jql"] == "project = ACME"
    assert result["tickets"][0] == {
        "key": "ACME-7",
        "summary": "Pod cannot reach Vault",
        "status": "Open",
        "type": "Bug",
        "assignee": "Sam",
        "created": "2026-09-09T10:00:00.000+0000",
        "updated": "2026-09-10T10:00:00.000+0000",
        "url": "https://example.atlassian.net/browse/ACME-7",
    }
    assert result["tickets"][1]["assignee"] is None


def _jira_env(monkeypatch):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")


def test_transition_ticket_dry_run_reads_then_posts(monkeypatch, capsys):
    _jira_env(monkeypatch)
    out = _run_cli(["--dry-run", "transition-ticket", "--key", "ACME-401", "--to", "Done"], monkeypatch, capsys)
    assert (
        "[dry-run] GET https://example.atlassian.net/rest/api/2/issue/ACME-401/transitions?expand=transitions.fields"
    ) in out
    assert "[dry-run] POST https://example.atlassian.net/rest/api/2/issue/ACME-401/transitions" in out
    assert json.loads(out.strip().splitlines()[-1])["status"] == "Done"


def test_transition_ticket_lists_options_without_to(monkeypatch, capsys):
    _jira_env(monkeypatch)
    offered = {
        "transitions": [
            {"id": "31", "name": "In Progress", "to": {"name": "In Progress"}},
            {
                "id": "41",
                "name": "Resolve",
                "to": {"name": "Resolved"},
                "fields": {
                    "resolution": {"required": True, "allowedValues": [{"name": "Done"}, {"name": "Won't Do"}]},
                    "comment": {"required": False},
                },
            },
        ]
    }
    calls = []

    def fake_http(method, url, *a, **k):
        calls.append(method)
        return offered

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["transition-ticket", "--key", "ACME-401"])
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "ACME-401 can move via: In Progress, Resolve"
    assert out.splitlines()[1] == "  Resolve needs resolution: Done, Won't Do"
    assert json.loads(out.strip().splitlines()[-1])["transitions"][1] == {
        "id": "41",
        "name": "Resolve",
        "to": "Resolved",
        "required": {"resolution": ["Done", "Won't Do"]},
    }
    assert calls == ["GET"]


def test_transition_ticket_matches_target_status_and_posts_its_id(monkeypatch, capsys):
    _jira_env(monkeypatch)
    offered = {
        "transitions": [
            {"id": "31", "name": "In Progress", "to": {"name": "In Progress"}},
            {"id": "41", "name": "Resolve", "to": {"name": "Resolved"}},
        ]
    }
    posted = {}

    def fake_http(method, url, headers, payload=None, **k):
        if method == "POST":
            posted.update(payload)
            return {}
        return offered

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["transition-ticket", "--key", "ACME-401", "--to", "resolved", "--resolution", "Done"])
    out = capsys.readouterr().out
    assert posted == {"transition": {"id": "41"}, "fields": {"resolution": {"name": "Done"}}}
    assert out.splitlines()[0] == "ACME-401 -> Resolved"
    assert json.loads(out.strip().splitlines()[-1]) == {
        "key": "ACME-401",
        "status": "Resolved",
        "transition": "Resolve",
        "url": "https://example.atlassian.net/browse/ACME-401",
    }


_SAME_NAMED = [
    {"id": "2", "name": "In Progress", "to": {"name": "In Progress"}},
    {"id": "11", "name": "To Do", "to": {"name": "Backlog"}},
    {"id": "21", "name": "In Progress", "to": {"name": "On Hold"}},
]


@pytest.mark.parametrize("order", [_SAME_NAMED, list(reversed(_SAME_NAMED))], ids=["listed", "reversed"])
@pytest.mark.parametrize("to, expected_id", [("In Progress", "2"), ("On Hold", "21")])
def test_transition_ticket_prefers_target_status_over_a_shared_name(monkeypatch, capsys, order, to, expected_id):
    _jira_env(monkeypatch)
    posted = {}

    def fake_http(method, url, headers, payload=None, **k):
        if method == "POST":
            posted.update(payload)
            return {}
        return {"transitions": order}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["transition-ticket", "--key", "ACME-401", "--to", to])
    assert posted == {"transition": {"id": expected_id}}
    assert capsys.readouterr().out.splitlines()[0] == f"ACME-401 -> {to}"


def test_transition_ticket_refuses_an_ambiguous_name(monkeypatch):
    _jira_env(monkeypatch)
    calls = []

    def fake_http(method, url, *a, **k):
        calls.append(method)
        return {
            "transitions": [
                {"id": "2", "name": "Start", "to": {"name": "In Progress"}},
                {"id": "21", "name": "Start", "to": {"name": "On Hold"}},
            ]
        }

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    with pytest.raises(
        SystemExit,
        match=r"'Start' matches more than one transition "
        r"\(2 Start -> In Progress; 21 Start -> On Hold\)",
    ):
        ticket_pr.main(["transition-ticket", "--key", "ACME-401", "--to", "Start"])
    assert calls == ["GET"]


def test_transition_ticket_refuses_an_unknown_target(monkeypatch):
    _jira_env(monkeypatch)
    monkeypatch.setattr(
        ticket_pr,
        "http_json",
        lambda *a, **k: {"transitions": [{"id": "31", "name": "In Progress", "to": {"name": "In Progress"}}]},
    )
    with pytest.raises(SystemExit, match="offers no transition to 'Done'; offered: In Progress"):
        ticket_pr.main(["transition-ticket", "--key", "ACME-401", "--to", "Done"])


def test_add_comment_dry_run(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    out = _run_cli(
        ["--dry-run", "add-comment", "--key", "ACME-401", "--body", "Sheet built, see link"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://example.atlassian.net/rest/api/2/issue/ACME-401/comment" in out
    assert '"body": "Sheet built, see link"' in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result == {
        "key": "ACME-401",
        "id": "0",
        "url": "https://example.atlassian.net/browse/ACME-401?focusedCommentId=0",
    }


def test_add_comment_posts_body_file(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    body_file = tmp_path / "comment.txt"
    body_file.write_text("Found so far:\n* the missing company is 057\n", encoding="utf-8")
    posted = {}

    def fake_http(method, url, headers, payload=None, **kwargs):
        posted.update(method=method, url=url, payload=payload)
        return {"id": "5235601"}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["add-comment", "--key", "ACME-401", "--body-file", str(body_file)])
    out = capsys.readouterr().out
    assert posted == {
        "method": "POST",
        "url": "https://example.atlassian.net/rest/api/2/issue/ACME-401/comment",
        "payload": {"body": "Found so far:\n* the missing company is 057\n"},
    }
    assert json.loads(out.strip().splitlines()[-1])["id"] == "5235601"


def test_update_ticket_puts_only_the_summary(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    sent = {}

    def fake_http(method, url, headers, payload=None, **kwargs):
        sent.update(method=method, url=url, payload=payload)
        return {}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["update-ticket", "--key", "ACME-401", "--summary", " Docs site: fix broken links "])
    out = capsys.readouterr().out
    assert sent == {
        "method": "PUT",
        "url": "https://example.atlassian.net/rest/api/2/issue/ACME-401",
        "payload": {"fields": {"summary": "Docs site: fix broken links"}},
    }
    assert json.loads(out.strip().splitlines()[-1]) == {
        "key": "ACME-401",
        "summary": "Docs site: fix broken links",
        "url": "https://example.atlassian.net/browse/ACME-401",
    }


def test_update_ticket_rejects_empty_summary(monkeypatch):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    with pytest.raises(SystemExit, match="empty summary"):
        ticket_pr.main(["update-ticket", "--key", "ACME-401", "--summary", "  "])


def test_add_comment_rejects_empty_body(monkeypatch):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    with pytest.raises(SystemExit, match="empty comment"):
        ticket_pr.main(["add-comment", "--key", "ACME-401", "--body", "  "])


def test_rank_tickets_ranks_each_after_the_previous(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    calls = []

    def fake_http(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["rank-tickets", "--keys", "ACME-7", "ACME-3", "ACME-9"])
    out = capsys.readouterr().out
    url = "https://example.atlassian.net/rest/agile/1.0/issue/rank"
    assert calls == [
        ("PUT", url, {"issues": ["ACME-3"], "rankAfterIssue": "ACME-7"}),
        ("PUT", url, {"issues": ["ACME-9"], "rankAfterIssue": "ACME-3"}),
    ]
    assert json.loads(out.strip().splitlines()[-1]) == {"keys": ["ACME-7", "ACME-3", "ACME-9"]}


def test_rank_tickets_rejects_short_or_repeated_lists(monkeypatch):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    with pytest.raises(SystemExit, match="at least two keys"):
        ticket_pr.main(["rank-tickets", "--keys", "ACME-7"])
    with pytest.raises(SystemExit, match="listed twice"):
        ticket_pr.main(["rank-tickets", "--keys", "ACME-7", "ACME-3", "ACME-7"])


def test_get_ticket_no_comments(monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    issue = {"key": "ACME-402", "fields": {"summary": "Quiet", "status": {"name": "To Do"}}}
    monkeypatch.setattr(
        ticket_pr,
        "http_json",
        lambda m, url, *a, **k: {"total": 0, "comments": []} if "/comment?" in url else issue,
    )
    ticket_pr.main(["get-ticket", "--key", "ACME-402"])
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "ACME-402 [To Do] Quiet (0 comments)"
    assert json.loads(out.strip().splitlines()[-1])["comments"] == []


def test_pr_comment_dry_run_posts_an_issue_comment(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        [
            "--dry-run",
            "pr-comment",
            "--repo",
            "acme/widgets",
            "--pr",
            "7",
            "--body",
            "SonarQube-Integration-Ticket: https://example.atlassian.net/browse/ACME-1",
        ],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://api.github.com/repos/acme/widgets/issues/7/comments" in out
    assert '"body": "SonarQube-Integration-Ticket: https://example.atlassian.net/browse/ACME-1"' in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result == {"pr": "7", "comment_id": 0, "url": "https://github.com/acme/widgets/pull/7"}


def test_pr_comment_edit_patches_the_existing_comment(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        ["--dry-run", "pr-comment", "--repo", "acme/widgets", "--pr", "7", "--edit", "42", "--body", "Reworded"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] PATCH https://api.github.com/repos/acme/widgets/issues/comments/42" in out
    assert '"body": "Reworded"' in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result == {"pr": "7", "comment_id": 42, "url": "https://github.com/acme/widgets/pull/7"}


def test_pr_comment_edit_is_github_only(monkeypatch):
    with pytest.raises(SystemExit, match="GitHub-only"):
        ticket_pr.main(
            ["--dry-run", "pr-comment", "--repo", "bitbucket:ws/slug", "--pr", "7", "--edit", "42", "--body", "x"]
        )


def test_pr_comment_rejects_an_empty_body(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    with pytest.raises(SystemExit, match="empty comment"):
        ticket_pr.main(["--dry-run", "pr-comment", "--repo", "acme/widgets", "--pr", "7"])


def test_pr_comment_bitbucket_posts_a_pr_comment(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    calls = _record_http(
        monkeypatch,
        {
            "/comments": {
                "id": 91,
                "links": {"html": {"href": "https://bitbucket.org/ws/slug/pull-requests/7#comment-91"}},
            }
        },
    )
    ticket_pr.main(["pr-comment", "--repo", "bitbucket:ws/slug", "--pr", "7", "--body", "Rebased, ready again"])
    assert calls == [
        (
            "POST",
            "https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7/comments",
            {"content": {"raw": "Rebased, ready again"}},
        )
    ]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {
        "pr": "7",
        "comment_id": 91,
        "url": "https://bitbucket.org/ws/slug/pull-requests/7#comment-91",
    }


def test_pr_comment_bitbucket_dry_run(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    out = _run_cli(
        ["--dry-run", "pr-comment", "--repo", "bitbucket:ws/slug", "--pr", "7", "--body", "hi"], monkeypatch, capsys
    )
    assert "[dry-run] POST https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7/comments" in out
    assert json.loads(out.strip().splitlines()[-1]) == {
        "pr": "7",
        "comment_id": 0,
        "url": "https://bitbucket.org/ws/slug/pull-requests/7",
    }


def test_rerun_job_dry_run_hits_the_job_rerun_endpoint(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        ["--dry-run", "rerun-job", "--repo", "acme/widgets", "--job", "123456"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://api.github.com/repos/acme/widgets/actions/jobs/123456/rerun" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result == {"job": "123456", "url": "https://github.com/acme/widgets/actions/jobs/123456"}


def test_dispatch_workflow_dry_run_posts_ref_and_inputs(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        [
            "--dry-run",
            "dispatch-workflow",
            "--repo",
            "acme/widgets",
            "--workflow",
            "deploy.yaml",
            "--ref",
            "main",
            "--input",
            "version=1.2.3",
        ],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://api.github.com/repos/acme/widgets/actions/workflows/deploy.yaml/dispatches" in out
    assert '"inputs": {\n      "version": "1.2.3"\n    }' in out
    assert json.loads(out.strip().splitlines()[-1]) == {
        "workflow": "deploy.yaml",
        "ref": "main",
        "inputs": {"version": "1.2.3"},
        "url": "https://github.com/acme/widgets/actions/workflows/deploy.yaml",
    }


def test_dispatch_workflow_rejects_an_input_without_a_value(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    with pytest.raises(SystemExit, match="KEY=VALUE"):
        ticket_pr.main(
            [
                "--dry-run",
                "dispatch-workflow",
                "--repo",
                "acme/widgets",
                "--workflow",
                "d.yaml",
                "--ref",
                "main",
                "--input",
                "version",
            ]
        )


def _run(run_id, status, conclusion=None, sha="abc", created_at="2026-01-01T00:00:00Z"):
    return {
        "id": run_id,
        "status": status,
        "conclusion": conclusion,
        "event": "release",
        "head_branch": "main",
        "head_sha": sha,
        "display_title": "v1",
        "created_at": created_at,
        "html_url": f"https://github.com/acme/widgets/actions/runs/{run_id}",
    }


NEW_SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
OLD_SHA = "0f9e8d7c6b5a49382716051f2e3d4c5b6a798011"
RUNS_URL = "https://api.github.com/repos/acme/widgets/actions/workflows/deploy.yaml/runs"


def test_workflow_runs_filters_by_branch_and_event(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    seen = []

    def fake_http(method, url, *a, **k):
        seen.append(url)
        return {"workflow_runs": [_run(2, "completed", "success"), _run(1, "completed", "failure")]}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(
        [
            "workflow-runs",
            "--repo",
            "acme/widgets",
            "--workflow",
            "deploy.yaml",
            "--branch",
            "main",
            "--event",
            "release",
            "--limit",
            "2",
        ]
    )
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert seen == [
        "https://api.github.com/repos/acme/widgets/actions/workflows/deploy.yaml/runs"
        "?per_page=2&branch=main&event=release"
    ]
    assert [(r["id"], r["conclusion"]) for r in result["runs"]] == [(2, "success"), (1, "failure")]
    assert result["timed_out"] is None


def _fake_github(monkeypatch, listings, runs_by_id=None):
    """http_json stand-in: the commit lookup resolves to NEW_SHA, each listing poll pops the next response."""
    seen = []
    listings = iter(listings)
    runs_by_id = {k: iter(v) for k, v in (runs_by_id or {}).items()}

    def fake_http(method, url, *a, **k):
        seen.append(url)
        if "/commits/" in url:
            return {"sha": NEW_SHA}
        if url.startswith(RUNS_URL):
            return next(listings)
        run_id = int(url.rsplit("/", 1)[1])
        return next(runs_by_id[run_id])

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    monkeypatch.setattr(ticket_pr.time, "sleep", lambda s: None)
    return seen


def test_workflow_runs_wait_without_commit_refuses(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    with pytest.raises(SystemExit, match="--wait needs --commit"):
        ticket_pr.main(["workflow-runs", "--repo", "acme/widgets", "--workflow", "deploy.yaml", "--wait"])


def test_workflow_runs_commit_resolves_once_and_drops_other_shas(monkeypatch, capsys):
    # GitHub once answered per_page=1 with a weeks-old run for another commit
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    seen = _fake_github(
        monkeypatch,
        [
            {
                "workflow_runs": [
                    _run(1, "completed", "success", sha=OLD_SHA),
                    _run(9, "completed", "failure", sha=NEW_SHA),
                ]
            }
        ],
    )
    ticket_pr.main(
        ["workflow-runs", "--repo", "acme/widgets", "--workflow", "deploy.yaml", "--commit", "a1b2c3d4", "--limit", "1"]
    )
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert seen == [
        "https://api.github.com/repos/acme/widgets/commits/a1b2c3d4",
        f"{RUNS_URL}?per_page=1&head_sha={NEW_SHA}",
    ]
    assert [(r["id"], r["sha"]) for r in result["runs"]] == [(9, NEW_SHA)]


def test_workflow_runs_lists_newest_first_whatever_order_github_returns(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    _fake_github(
        monkeypatch,
        [
            {
                "workflow_runs": [
                    _run(1, "completed", "success", created_at="2026-09-16T20:50:55Z"),
                    _run(3, "completed", "success", created_at="2026-10-05T20:16:37Z"),
                    _run(2, "completed", "success", created_at="2026-10-02T22:02:05Z"),
                ]
            }
        ],
    )
    ticket_pr.main(["workflow-runs", "--repo", "acme/widgets", "--workflow", "deploy.yaml"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert [r["id"] for r in result["runs"]] == [3, 2, 1]


def test_workflow_runs_wait_keeps_polling_until_the_commits_run_exists(monkeypatch, capsys):
    # right after a merge the newest listed run is the previous commit's finished one
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    seen = _fake_github(
        monkeypatch,
        [
            {"workflow_runs": [_run(4, "completed", "success", sha=OLD_SHA)]},
            {"workflow_runs": [_run(5, "in_progress", sha=NEW_SHA)]},
        ],
        runs_by_id={5: [_run(5, "completed", "success", sha=NEW_SHA)]},
    )
    ticket_pr.main(
        ["workflow-runs", "--repo", "acme/widgets", "--workflow", "deploy.yaml", "--commit", "master", "--wait"]
    )
    out = capsys.readouterr().out
    assert "waiting for a deploy.yaml run on a1b2c3d4e5f6" in out
    assert "waiting on run 5 (in_progress)" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert [(r["id"], r["conclusion"]) for r in result["runs"]] == [(5, "success")]
    assert seen[-1] == "https://api.github.com/repos/acme/widgets/actions/runs/5"


def test_workflow_runs_wait_follows_the_found_run_by_id_not_the_listing(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    seen = _fake_github(
        monkeypatch,
        [{"workflow_runs": [_run(5, "in_progress", sha=NEW_SHA)]}],
        runs_by_id={5: [_run(5, "in_progress", sha=NEW_SHA), _run(5, "completed", "success", sha=NEW_SHA)]},
    )
    ticket_pr.main(
        ["workflow-runs", "--repo", "acme/widgets", "--workflow", "deploy.yaml", "--commit", NEW_SHA, "--wait"]
    )
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["runs"][0]["conclusion"] == "success"
    assert sum(u.startswith(RUNS_URL) for u in seen) == 1
    assert seen[-2:] == ["https://api.github.com/repos/acme/widgets/actions/runs/5"] * 2


def test_workflow_runs_wait_times_out_when_the_commits_run_never_appears(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    _fake_github(monkeypatch, [{"workflow_runs": [_run(4, "completed", "success", sha=OLD_SHA)]}] * 3)
    clock = iter([0, 0, 30, 61])
    monkeypatch.setattr(ticket_pr.time, "monotonic", lambda: next(clock))
    ticket_pr.main(
        [
            "workflow-runs",
            "--repo",
            "acme/widgets",
            "--workflow",
            "deploy.yaml",
            "--commit",
            NEW_SHA,
            "--wait",
            "--timeout",
            "60",
        ]
    )
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["runs"] == []
    assert result["timed_out"] is True


def test_update_pr_dry_run_patches_the_pull(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        ["--dry-run", "update-pr", "--repo", "acme/widgets", "--pr", "7", "--title", "ACME-1: new"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] PATCH https://api.github.com/repos/acme/widgets/pulls/7" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"pr": "7", "updated": ["title"]}


def test_update_pr_sends_only_what_was_given(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    body_file = tmp_path / "body.md"
    body_file.write_text("The design changed; here is what the branch does now.")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {"number": 7, "html_url": "https://github.com/acme/widgets/pull/7", "title": "kept"}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(
        ["update-pr", "--repo", "acme/widgets", "--pr", "7", "--body-file", str(body_file)],
        monkeypatch,
        capsys,
    )
    assert calls == [
        (
            "PATCH",
            "https://api.github.com/repos/acme/widgets/pulls/7",
            {"body": "The design changed; here is what the branch does now."},
        ),
    ]
    assert json.loads(out.strip().splitlines()[-1])["updated"] == ["body"]


def test_update_pr_adds_labels_on_the_issues_endpoint(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {"number": 7, "html_url": "https://github.com/acme/widgets/pull/7", "title": "kept"}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(
        ["update-pr", "--repo", "acme/widgets", "--pr", "7", "--label", "tribe: x", "--label", "squad: y"],
        monkeypatch,
        capsys,
    )
    assert calls == [
        ("POST", "https://api.github.com/repos/acme/widgets/issues/7/labels", {"labels": ["tribe: x", "squad: y"]}),
        ("GET", "https://api.github.com/repos/acme/widgets/pulls/7", None),
    ]
    assert json.loads(out.strip().splitlines()[-1])["updated"] == ["labels"]


def test_update_pr_bitbucket_label_is_github_only(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="--label is GitHub-only"):
        _run_cli(["update-pr", "--repo", "bitbucket:ws/slug", "--pr", "7", "--label", "x"], monkeypatch, capsys)


def test_update_pr_closes_without_merging(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {"number": 7, "html_url": "https://github.com/acme/widgets/pull/7", "title": "kept", "state": "closed"}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(["update-pr", "--repo", "acme/widgets", "--pr", "7", "--state", "closed"], monkeypatch, capsys)
    assert calls == [("PATCH", "https://api.github.com/repos/acme/widgets/pulls/7", {"state": "closed"})]
    result = json.loads(out.strip().splitlines()[-1])
    assert result["state"] == "closed" and result["updated"] == ["state"]


def test_update_pr_needs_something_to_change(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    with pytest.raises(SystemExit, match="needs --title"):
        _run_cli(["update-pr", "--repo", "acme/widgets", "--pr", "7"], monkeypatch, capsys)


def test_update_pr_bitbucket_closed_declines_without_a_put(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    me = {"uuid": "{me}", "display_name": "Me"}
    pull = _bb_pull(7, "ACME-1 Park me", me, [])
    declined = dict(pull, state="DECLINED")
    calls = _record_http(monkeypatch, {"/pullrequests/7": [pull, declined], "/decline": {}})
    out = _run_cli(["update-pr", "--repo", "bitbucket:ws/slug", "--pr", "7", "--state", "closed"], monkeypatch, capsys)
    writes = [call for call in calls if call[0] != "GET"]
    assert writes == [("POST", "https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7/decline", {})]
    result = json.loads(out.strip().splitlines()[-1])
    assert result["state"] == "DECLINED" and result["updated"] == ["state"]


def test_update_pr_bitbucket_cannot_reopen(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="cannot reopen"):
        _run_cli(["update-pr", "--repo", "bitbucket:ws/slug", "--pr", "7", "--state", "open"], monkeypatch, capsys)


def test_update_pr_bitbucket_ready_keeps_the_title_and_requests_no_review(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    me = {"uuid": "{me}", "display_name": "Me"}
    draft = _bb_pull(7, "ACME-1 Keep me", me, [], draft=True)
    ready = _bb_pull(7, "ACME-1 Keep me", me, [], draft=False)
    calls = _record_http(monkeypatch, {"/pullrequests/7": [draft, {}, ready]})
    out = _run_cli(
        ["update-pr", "--repo", "bitbucket:ws/slug", "--pr", "7", "--ready", "--body", "What the branch does."],
        monkeypatch,
        capsys,
    )
    put = [call for call in calls if call[0] == "PUT"]
    assert put == [
        (
            "PUT",
            "https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7",
            {"title": "ACME-1 Keep me", "description": "What the branch does.", "draft": False},
        )
    ]
    result = json.loads(out.strip().splitlines()[-1])
    assert result["draft"] is False and result["updated"] == ["body", "ready"]


def test_update_pr_bitbucket_ready_fails_when_still_draft(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    me = {"uuid": "{me}", "display_name": "Me"}
    draft = _bb_pull(7, "ACME-1", me, [], draft=True)
    _record_http(monkeypatch, {"/pullrequests/7": [draft, {}, dict(draft)]})
    with pytest.raises(SystemExit, match="still marked draft"):
        _run_cli(["update-pr", "--repo", "bitbucket:ws/slug", "--pr", "7", "--ready"], monkeypatch, capsys)


def test_update_pr_github_ready_uses_the_graphql_mutation(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    draft = {
        "number": 7,
        "node_id": "PR_1",
        "draft": True,
        "html_url": "https://github.com/acme/widgets/pull/7",
        "title": "t",
    }
    ready = dict(draft, draft=False)
    calls = _record_http(
        monkeypatch,
        {"/pulls/7": [draft, ready], "/graphql": {"data": {"markPullRequestReadyForReview": {}}}},
    )
    out = _run_cli(["update-pr", "--repo", "acme/widgets", "--pr", "7", "--ready"], monkeypatch, capsys)
    assert [call[0] for call in calls] == ["GET", "POST", "GET"]
    assert calls[1][2]["variables"] == {"id": "PR_1"}
    result = json.loads(out.strip().splitlines()[-1])
    assert result["draft"] is False and result["updated"] == ["ready"]


def test_archive_repo_dry_run_patches_the_repo(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(["--dry-run", "archive-repo", "--repo", "acme/widgets"], monkeypatch, capsys)
    assert "[dry-run] PATCH https://api.github.com/repos/acme/widgets" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"repo": "acme/widgets", "archived": True}


def test_archive_repo_archives_and_unarchives(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {"full_name": "acme/widgets", "html_url": "https://github.com/acme/widgets", **payload}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(["archive-repo", "--repo", "acme/widgets"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["archived"] is True
    out = _run_cli(["archive-repo", "--repo", "acme/widgets", "--unarchive"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["archived"] is False
    assert calls == [
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"archived": True}),
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"archived": False}),
    ]


def test_delete_branch_on_merge_dry_run_patches_the_repo(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(["--dry-run", "delete-branch-on-merge", "--repo", "acme/widgets"], monkeypatch, capsys)
    assert "[dry-run] PATCH https://api.github.com/repos/acme/widgets" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"repo": "acme/widgets", "delete_branch_on_merge": True}


def _fake_branch_api(calls, open_prs):
    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url))
        if url.endswith("/repos/acme/widgets"):
            return {"default_branch": "master"}
        if "/pulls?" in url:
            return open_prs
        return {}

    return fake_http_json


def test_delete_branch_deletes_the_ref(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []
    monkeypatch.setattr(ticket_pr, "http_json", _fake_branch_api(calls, []))
    out = _run_cli(["delete-branch", "--repo", "acme/widgets", "--branch", "bot/npm/x-1"], monkeypatch, capsys)
    result = json.loads(out.strip().splitlines()[-1])
    assert result == {"repo": "acme/widgets", "branch": "bot/npm/x-1", "deleted": True}
    assert calls == [
        ("GET", "https://api.github.com/repos/acme/widgets"),
        ("GET", "https://api.github.com/repos/acme/widgets/pulls?state=open&head=acme:bot/npm/x-1"),
        ("GET", "https://api.github.com/repos/acme/widgets/pulls?state=open&base=bot/npm/x-1"),
        ("DELETE", "https://api.github.com/repos/acme/widgets/git/refs/heads/bot/npm/x-1"),
    ]


def test_delete_branch_refuses_the_base_of_an_open_pr(monkeypatch, capsys):
    # Deleting a branch other PRs merge into closes those PRs.
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = _record_http(
        monkeypatch,
        {
            "/repos/acme/widgets": {"default_branch": "master"},
            "head=acme:feature/x": [[]],
            "base=feature/x": [[{"number": 9}]],
        },
    )
    with pytest.raises(SystemExit, match="feature/x is the base of open PR #9; not deleting it"):
        ticket_pr.main(["delete-branch", "--repo", "acme/widgets", "--branch", "feature/x"])
    assert not any(method == "DELETE" for method, _url, _payload in calls)


def test_delete_branch_refuses_default_branch_and_open_pr_head(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []
    monkeypatch.setattr(ticket_pr, "http_json", _fake_branch_api(calls, []))
    with pytest.raises(SystemExit, match="default branch"):
        _run_cli(["delete-branch", "--repo", "acme/widgets", "--branch", "master"], monkeypatch, capsys)
    monkeypatch.setattr(ticket_pr, "http_json", _fake_branch_api(calls, [{"number": 7}]))
    with pytest.raises(SystemExit, match="open PR #7"):
        _run_cli(["delete-branch", "--repo", "acme/widgets", "--branch", "feature/x"], monkeypatch, capsys)
    assert not any(method == "DELETE" for method, _ in calls)


BB_SOURCE_QUERY = "source.branch.name%3D%22ACME-98%22"
BB_DESTINATION_QUERY = "destination.branch.name%3D%22ACME-98%22"


def _bb_branch_api(monkeypatch, **answers):
    """A Bitbucket repo whose main branch is master and whose ACME-98 no open PR uses; returns the calls made."""
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    responses = {
        "/repositories/ws/slug": {"mainbranch": {"name": "master"}},
        BB_SOURCE_QUERY: {"values": []},
        BB_DESTINATION_QUERY: {"values": []},
        "/refs/branches/ACME-98": None,
        **answers,
    }
    return _record_http(monkeypatch, responses)


BB_DELETE_BRANCH = ["delete-branch", "--repo", "bitbucket:ws/slug", "--branch"]


def test_delete_branch_bitbucket_deletes_a_branch_no_open_pr_uses(monkeypatch, capsys):
    # the branch a PR merged in the web UI left behind
    calls = _bb_branch_api(monkeypatch)
    ticket_pr.main([*BB_DELETE_BRANCH, "ACME-98"])
    repo_url = "https://api.bitbucket.org/2.0/repositories/ws/slug"
    assert [method for method, _url, _payload in calls] == ["GET", "GET", "GET", "DELETE"]
    assert calls[0][1] == repo_url
    assert calls[1][1].endswith(BB_SOURCE_QUERY) and calls[2][1].endswith(BB_DESTINATION_QUERY)
    assert calls[3] == ("DELETE", f"{repo_url}/refs/branches/ACME-98", None)
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result == {"repo": "ws/slug", "branch": "ACME-98", "deleted": True}


def test_delete_branch_bitbucket_refuses_the_main_branch(monkeypatch, capsys):
    calls = _bb_branch_api(monkeypatch)
    with pytest.raises(SystemExit, match="master is the main branch of ws/slug; not deleting it"):
        ticket_pr.main([*BB_DELETE_BRANCH, "master"])
    assert [method for method, _url, _payload in calls] == ["GET"]


@pytest.mark.parametrize(
    "answers, reason",
    [
        ({BB_SOURCE_QUERY: {"values": [{"id": 98}]}}, "ACME-98 is the source of open PR #98"),
        ({BB_DESTINATION_QUERY: {"values": [{"id": 99}, {"id": 100}]}}, "the destination of open PR #99, #100"),
    ],
)
def test_delete_branch_bitbucket_refuses_a_branch_an_open_pr_uses(monkeypatch, capsys, answers, reason):
    calls = _bb_branch_api(monkeypatch, **answers)
    with pytest.raises(SystemExit, match=reason + "; not deleting it"):
        ticket_pr.main([*BB_DELETE_BRANCH, "ACME-98"])
    assert calls and not any(method == "DELETE" for method, _url, _payload in calls)


def test_delete_branch_bitbucket_dry_run_reads_and_deletes_nothing(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    out = _run_cli(["--dry-run", *BB_DELETE_BRANCH, "ACME-98"], monkeypatch, capsys)
    assert "DELETE https://api.bitbucket.org/2.0/repositories/ws/slug/refs/branches/ACME-98" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"repo": "ws/slug", "branch": "ACME-98", "deleted": False}


def test_delete_branch_on_merge_turns_on_and_off(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {"full_name": "acme/widgets", **payload}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(["delete-branch-on-merge", "--repo", "acme/widgets"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["delete_branch_on_merge"] is True
    out = _run_cli(["delete-branch-on-merge", "--repo", "acme/widgets", "--off"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["delete_branch_on_merge"] is False
    assert calls == [
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"delete_branch_on_merge": True}),
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"delete_branch_on_merge": False}),
    ]


def test_archive_repo_needs_the_repo_named_and_is_github_only(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        _run_cli(["archive-repo"], monkeypatch, capsys)
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="GitHub-only"):
        _run_cli(["archive-repo", "--repo", "bitbucket:ws/slug"], monkeypatch, capsys)


def test_repo_description_dry_run_patches_the_repo(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        ["--dry-run", "repo-description", "--repo", "acme/widgets", "A widget library."], monkeypatch, capsys
    )
    assert "[dry-run] PATCH https://api.github.com/repos/acme/widgets" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"repo": "acme/widgets", "description": "A widget library."}


def test_repo_description_shows_and_sets(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        if method == "GET":
            return {"full_name": "acme/widgets", "description": "Old words."}
        return {"full_name": "acme/widgets", **payload}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(["repo-description", "--repo", "acme/widgets"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["description"] == "Old words."
    out = _run_cli(["repo-description", "--repo", "acme/widgets", "New words."], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["description"] == "New words."
    assert calls == [
        ("GET", "https://api.github.com/repos/acme/widgets", None),
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"description": "New words."}),
    ]


def test_repo_description_needs_the_repo_named_and_is_github_only(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        _run_cli(["repo-description", "New words."], monkeypatch, capsys)
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="GitHub-only"):
        _run_cli(["repo-description", "--repo", "bitbucket:ws/slug", "New words."], monkeypatch, capsys)


def test_repo_visibility_dry_run_patches_the_repo(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(["--dry-run", "repo-visibility", "--repo", "acme/widgets", "private"], monkeypatch, capsys)
    assert "[dry-run] PATCH https://api.github.com/repos/acme/widgets" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"repo": "acme/widgets", "visibility": "private"}


def test_repo_visibility_sets_private_and_public(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        return {"full_name": "acme/widgets", "html_url": "https://github.com/acme/widgets", **payload}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(["repo-visibility", "--repo", "acme/widgets", "private"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["visibility"] == "private"
    out = _run_cli(["repo-visibility", "--repo", "acme/widgets", "public"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["visibility"] == "public"
    assert calls == [
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"private": True}),
        ("PATCH", "https://api.github.com/repos/acme/widgets", {"private": False}),
    ]


def test_repo_visibility_needs_the_repo_named_and_is_github_only(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        _run_cli(["repo-visibility", "private"], monkeypatch, capsys)
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="GitHub-only"):
        _run_cli(["repo-visibility", "--repo", "bitbucket:ws/slug", "private"], monkeypatch, capsys)


def test_create_repo_dry_run_posts_to_the_user_endpoint(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(["--dry-run", "create-repo", "--repo", "acme/widgets", "private"], monkeypatch, capsys)
    assert "[dry-run] POST https://api.github.com/user/repos" in out
    assert json.loads(out.strip().splitlines()[-1]) == {"repo": "acme/widgets", "visibility": "private"}


def test_create_repo_picks_the_user_or_org_endpoint(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_http_json(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        if method == "GET":
            return {"login": "Acme"}
        full_name = url.split("/")[-2] + "/" + payload["name"] if "/orgs/" in url else "Acme/" + payload["name"]
        return {
            "full_name": full_name,
            "html_url": f"https://github.com/{full_name}",
            "ssh_url": f"git@github.com:{full_name}.git",
            "private": payload["private"],
        }

    monkeypatch.setattr(ticket_pr, "http_json", fake_http_json)
    out = _run_cli(["create-repo", "--repo", "acme/widgets", "private"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["visibility"] == "private"
    out = _run_cli(["create-repo", "--repo", "other/gears", "public", "--description", "Gears."], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["repo"] == "other/gears"
    assert calls == [
        ("GET", "https://api.github.com/user", None),
        ("POST", "https://api.github.com/user/repos", {"name": "widgets", "private": True, "auto_init": False}),
        ("GET", "https://api.github.com/user", None),
        (
            "POST",
            "https://api.github.com/orgs/other/repos",
            {"name": "gears", "private": False, "auto_init": False, "description": "Gears."},
        ),
    ]


def test_create_repo_needs_visibility_and_is_github_only(monkeypatch, capsys):
    with pytest.raises(SystemExit):
        _run_cli(["create-repo", "--repo", "acme/widgets"], monkeypatch, capsys)
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="GitHub-only"):
        _run_cli(["create-repo", "--repo", "bitbucket:ws/slug", "private"], monkeypatch, capsys)


def test_job_log_dry_run_hits_the_job_logs_endpoint(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    out = _run_cli(
        ["--dry-run", "job-log", "--repo", "acme/widgets", "--job", "123456"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] GET https://api.github.com/repos/acme/widgets/actions/jobs/123456/logs" in out
    assert json.loads(out.strip().splitlines()[-1])["job"] == "123456"


def test_job_log_saves_the_log_and_prints_the_matching_lines(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    calls = []

    def fake_job_log(repo, job, headers, timeout=120):
        calls.append((repo, job))
        return "setup ok\nERROR: src/widget.py Imports are incorrectly sorted\nteardown ok\n"

    monkeypatch.setattr(ticket_pr, "github_job_log", fake_job_log)
    out = _run_cli(
        ["job-log", "--repo", "acme/widgets", "--job", "123456", "--grep", "error", "--out-dir", str(tmp_path)],
        monkeypatch,
        capsys,
    )
    assert calls == [("acme/widgets", "123456")]
    assert "ERROR: src/widget.py Imports are incorrectly sorted" in out
    assert "setup ok" not in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["lines"] == 3 and result["matches"] == 1
    with open(result["path"], encoding="utf-8") as handle:
        assert handle.read().count("\n") == 3


def test_job_log_is_github_only(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    with pytest.raises(SystemExit, match="GitHub-only"):
        _run_cli(["job-log", "--repo", "bitbucket:ws/slug", "--job", "1"], monkeypatch, capsys)


def test_create_pr_dry_run(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "ACME-0-test-branch")
    out = _run_cli(
        ["--dry-run", "create-pr", "--repo", "owner/name", "--title", "ACME-0 Test"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://api.github.com/repos/owner/name/pulls" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["number"] == 0


def test_create_pr_dry_run_with_labels(monkeypatch, capsys):
    """Labels are added via the issues endpoint after the PR is created."""
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "ABC-0-test-branch")
    out = _run_cli(
        [
            "--dry-run",
            "create-pr",
            "--repo",
            "owner/name",
            "--title",
            "ABC-0 Test",
            "--label",
            "team: alpha",
            "--label",
            "squad: beta",
        ],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://api.github.com/repos/owner/name/pulls" in out
    assert "[dry-run] POST https://api.github.com/repos/owner/name/issues/0/labels" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["labels"] == ["team: alpha", "squad: beta"]


def test_request_review_dry_run(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    out = _run_cli(
        [
            "--dry-run",
            "request-review",
            "--repo",
            "owner/name",
            "--pr",
            "12",
            "--reviewer",
            "reviewer-login",
        ],
        monkeypatch,
        capsys,
    )
    assert "requested_reviewers" in out


def test_pr_status_dry_run_is_parseable(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    out = _run_cli(
        ["--dry-run", "pr-status", "--repo", "owner/name", "--ignore", "approval"],
        monkeypatch,
        capsys,
    )
    result = json.loads(out.strip().splitlines()[-1])
    assert result["dry_run"] is True and result["green"] is True
    assert result["review"]["approved"] is False


def test_pr_status_bitbucket_reports_the_reviewers_votes(monkeypatch, capsys):
    # The regression: an approval was reported as "none yet" because the
    # reviewer's vote was never read. It now rides on every pr-status result.
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    alex = {"uuid": "{cs}", "display_name": "Alex Reviewer"}
    pull = _bb_pull(
        98,
        "Drop overrides",
        {"uuid": "{me}", "display_name": "Me"},
        [alex, {"uuid": "{pat}", "display_name": "Pat Lee"}],
        [
            {"user": alex, "role": "REVIEWER", "approved": True, "state": "approved"},
            {"user": {"display_name": "Me"}, "role": "PARTICIPANT", "approved": False, "state": None},
        ],
    )
    pull["state"] = "OPEN"
    pull["source"]["commit"] = {"hash": "abc123"}
    _record_http(monkeypatch, {"/pullrequests/98": pull, "/statuses": {"values": []}})
    ticket_pr.main(["pr-status", "--repo", "bitbucket:ws/slug", "--pr", "98"])
    out = capsys.readouterr().out
    assert "review: approved by Alex Reviewer; awaiting Pat Lee" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["title"] == "Drop overrides"
    review = result["review"]
    assert review == {
        "state": "OPEN",
        "draft": False,
        "reviewers": {"Alex Reviewer": "approved", "Pat Lee": None},
        "approved_by": ["Alex Reviewer"],
        "changes_requested_by": [],
        "awaiting": ["Pat Lee"],
        "approved": True,
    }


def test_rollup_reports_no_checks_instead_of_green():
    # The regression: a commit nothing had reported on yet was read as green.
    assert ticket_pr.rollup([], [])["no_checks"] is True
    assert ticket_pr.rollup([], [])["green"] is False
    only_a_gate = ticket_pr.rollup([{"name": "approval", "bucket": "pending"}], ["approval"])
    assert only_a_gate["no_checks"] is True and only_a_gate["green"] is False
    passed = ticket_pr.rollup([{"name": "linter", "bucket": "pass"}], [])
    assert passed["no_checks"] is False and passed["green"] is True
    skipped = ticket_pr.rollup([{"name": "preview", "bucket": "skip"}], [])
    assert skipped["no_checks"] is False and skipped["green"] is True


class _Clock:
    """time.monotonic and time.sleep for a wait loop: sleeping is what moves the clock."""

    def __init__(self, monkeypatch):
        self.now = 0.0
        self.sleeps = []
        monkeypatch.setattr(ticket_pr.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(ticket_pr.time, "sleep", self.sleep)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def _pr_status_bitbucket(monkeypatch, capsys, statuses, argv=(), pull=None):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    if pull is None:
        pull = _bb_pull(98, "Drop overrides", {"uuid": "{me}", "display_name": "Me"}, [])
        pull["state"] = "OPEN"
        pull["source"]["commit"] = {"hash": "abc1234def"}
    clock = _Clock(monkeypatch)
    _record_http(monkeypatch, {"/pullrequests/98": pull, "/statuses": statuses})
    ticket_pr.main(["pr-status", "--repo", "bitbucket:ws/slug", "--pr", "98", *argv])
    out = capsys.readouterr().out
    return out, json.loads(out.strip().splitlines()[-1]), clock


def _bb_status(state):
    return {"values": [{"key": "build", "state": state}]}


def test_pr_status_wait_gives_a_new_commit_time_to_register_its_checks(monkeypatch, capsys):
    statuses = [{"values": []}, {"values": []}, _bb_status("INPROGRESS"), _bb_status("SUCCESSFUL")]
    out, result, clock = _pr_status_bitbucket(monkeypatch, capsys, statuses, ["--wait"])
    assert "no checks on abc1234 yet" in out and "waiting on 1 check(s): build" in out
    assert clock.sleeps == [10, 10, 90]
    assert result["green"] is True and result["no_checks"] is False and result["passed"] == 1
    assert "PR #98 checks: GREEN" in out


def test_pr_status_wait_reports_no_checks_once_the_grace_is_spent(monkeypatch, capsys):
    out, result, clock = _pr_status_bitbucket(monkeypatch, capsys, {"values": []}, ["--wait", "--checks-grace", "25"])
    assert clock.sleeps == [10, 10, 5]
    assert result["no_checks"] is True and result["green"] is False
    assert "timed_out" not in result
    assert "PR #98 checks: NO CHECKS" in out and "NO CHECKS on abc1234" in out


def test_pr_status_wait_starts_the_grace_over_when_a_push_moves_the_head(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    pulls = []
    for sha in ("aaaaaaa1", "aaaaaaa1", "bbbbbbb2", "bbbbbbb2"):
        pull = _bb_pull(98, "Drop overrides", {"uuid": "{me}", "display_name": "Me"}, [])
        pull["state"] = "OPEN"
        pull["source"]["commit"] = {"hash": sha}
        pulls.append(pull)
    clock = _Clock(monkeypatch)
    statuses = [_bb_status("INPROGRESS"), _bb_status("INPROGRESS"), {"values": []}, _bb_status("SUCCESSFUL")]
    _record_http(monkeypatch, {"/pullrequests/98": pulls, "/statuses": statuses})
    ticket_pr.main(["pr-status", "--repo", "bitbucket:ws/slug", "--pr", "98", "--wait", "--checks-grace", "30"])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    # 180s into the wait the new head has no check yet: it still gets its own 30s
    assert clock.sleeps == [90, 90, 10]
    assert "no checks on bbbbbbb yet" in out
    assert result["green"] is True and result["no_checks"] is False


def test_pr_status_without_wait_reports_no_checks_at_once(monkeypatch, capsys):
    out, result, clock = _pr_status_bitbucket(monkeypatch, capsys, {"values": []})
    assert clock.sleeps == []
    assert result["no_checks"] is True and result["green"] is False
    assert "PR #98 checks: NO CHECKS" in out


def test_pr_status_wait_still_returns_at_once_on_a_failure(monkeypatch, capsys):
    out, result, clock = _pr_status_bitbucket(monkeypatch, capsys, _bb_status("FAILED"), ["--wait"])
    assert clock.sleeps == []
    assert result["failed"] == ["build"] and result["green"] is False and result["no_checks"] is False
    assert "PR #98 checks: FAILED" in out


def _bb_review_pull(vote=None, state="OPEN"):
    """PR 98 with one reviewer, who has voted ``vote`` (approved / changes_requested) or not yet."""
    alex = {"uuid": "{al}", "display_name": "Alex Reviewer"}
    participants = [{"user": alex, "role": "REVIEWER", "approved": vote == "approved", "state": vote}] if vote else []
    pull = _bb_pull(98, "Drop overrides", {"uuid": "{me}", "display_name": "Me"}, [alex], participants)
    pull["state"] = state
    pull["source"]["commit"] = {"hash": "abc1234def"}
    return pull


def test_pr_status_until_reviewed_waits_for_the_reviewers_vote(monkeypatch, capsys):
    pulls = [_bb_review_pull(), _bb_review_pull(), _bb_review_pull("approved")]
    out, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("SUCCESSFUL"), ["--until-reviewed"], pull=pulls
    )
    assert clock.sleeps == [90, 90]
    assert "waiting on the review (review: awaiting Alex Reviewer) ..." in out
    assert "review: approved by Alex Reviewer" in out
    assert result["review"]["approved"] is True and result["green"] is True
    assert "timed_out" not in result


def test_pr_status_until_reviewed_ends_on_requested_changes_and_on_a_merge(monkeypatch, capsys):
    pulls = [_bb_review_pull(), _bb_review_pull("changes_requested")]
    _, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("SUCCESSFUL"), ["--until-reviewed"], pull=pulls
    )
    assert clock.sleeps == [90] and result["review"]["changes_requested_by"] == ["Alex Reviewer"]
    out, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("SUCCESSFUL"), ["--until-reviewed"], pull=_bb_review_pull(state="MERGED")
    )
    assert clock.sleeps == [] and result["review"]["state"] == "MERGED" and "PR is MERGED" in out


def test_pr_status_until_reviewed_waits_out_the_checks_first(monkeypatch, capsys):
    statuses = [_bb_status("INPROGRESS"), _bb_status("SUCCESSFUL"), _bb_status("SUCCESSFUL")]
    pulls = [_bb_review_pull(), _bb_review_pull(), _bb_review_pull("approved")]
    out, result, clock = _pr_status_bitbucket(monkeypatch, capsys, statuses, ["--until-reviewed"], pull=pulls)
    assert clock.sleeps == [90, 90]
    assert out.index("waiting on 1 check(s): build") < out.index("waiting on the review")
    assert result["review"]["approved"] is True


def test_pr_status_until_reviewed_waits_in_a_repo_with_no_checks(monkeypatch, capsys):
    pulls = [_bb_review_pull(), _bb_review_pull("approved")]
    _, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, {"values": []}, ["--until-reviewed", "--checks-grace", "0"], pull=pulls
    )
    assert clock.sleeps == [90]
    assert result["no_checks"] is True and result["review"]["approved"] is True


def test_pr_status_until_reviewed_returns_a_failed_check_at_once(monkeypatch, capsys):
    _, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("FAILED"), ["--until-reviewed"], pull=_bb_review_pull()
    )
    assert clock.sleeps == [] and result["failed"] == ["build"] and result["review"]["approved"] is False


def test_pr_status_until_reviewed_never_waits_when_nobody_was_asked(monkeypatch, capsys):
    # The regression: a PR was polled for two days before any reviewer had been requested.
    statuses = [_bb_status("INPROGRESS"), _bb_status("SUCCESSFUL")]
    out, result, clock = _pr_status_bitbucket(monkeypatch, capsys, statuses, ["--until-reviewed"])
    assert clock.sleeps == [90]  # the checks, never the review
    assert result["no_reviewer"] is True and "timed_out" not in result
    assert "NOBODY ASKED: no reviewer is requested" in out and "Run request-review first" in out
    draft = _bb_review_pull()
    draft["draft"] = True
    out, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("SUCCESSFUL"), ["--until-reviewed"], pull=draft
    )
    assert clock.sleeps == [] and result["no_reviewer"] is True
    assert "NOBODY ASKED: it is still a draft" in out


def test_pr_status_until_reviewed_reports_a_vote_on_a_draft_instead_of_no_reviewer(monkeypatch, capsys):
    draft = _bb_review_pull("approved")
    draft["draft"] = True
    _, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("SUCCESSFUL"), ["--until-reviewed"], pull=draft
    )
    assert clock.sleeps == [] and result["review"]["approved"] is True and "no_reviewer" not in result


def test_pr_status_until_reviewed_times_out_inside_two_hours_and_says_to_run_it_again(monkeypatch, capsys):
    out, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("SUCCESSFUL"), ["--until-reviewed", "--interval", "300"], pull=_bb_review_pull()
    )
    # a background shell is stopped at 7200s: the wait has to end by itself before that
    assert sum(clock.sleeps) == 6600 and clock.now < 7200
    assert result["timed_out"] is True and result["waiting_on"] == "review"
    assert "TIMED OUT after 6600s with no review yet" in out and "run the same command again" in out


def test_pr_status_wait_timeout_names_the_checks_it_was_waiting_on(monkeypatch, capsys):
    out, result, clock = _pr_status_bitbucket(
        monkeypatch, capsys, _bb_status("INPROGRESS"), ["--wait", "--timeout", "100"]
    )
    assert clock.sleeps == [90, 90]
    assert result["timed_out"] is True and result["waiting_on"] == "checks" and result["pending"] == ["build"]
    assert "TIMED OUT after 100s still waiting on checks" in out


def test_review_rollup_bitbucket_reports_a_merged_pr():
    pull = _bb_pull(9, "Done", {"display_name": "Me"}, [], [])
    pull["state"] = "MERGED"
    review = ticket_pr.review_rollup_bitbucket(pull)
    assert review["state"] == "MERGED" and review["approved"] is False
    assert ticket_pr.review_line(review) == "PR is MERGED"


def test_review_rollup_github_keeps_the_latest_real_vote_per_login():
    pull = {"state": "open", "draft": True, "requested_reviewers": [{"login": "dana"}]}
    reviews = [
        {"user": {"login": "rkim"}, "state": "CHANGES_REQUESTED", "submitted_at": "2026-09-01T10:00:00Z"},
        {"user": {"login": "rkim"}, "state": "APPROVED", "submitted_at": "2026-09-02T10:00:00Z"},
        {"user": {"login": "rkim"}, "state": "COMMENTED", "submitted_at": "2026-09-03T10:00:00Z"},
        {"user": {"login": "lee"}, "state": "APPROVED", "submitted_at": "2026-09-01T10:00:00Z"},
        {"user": {"login": "lee"}, "state": "DISMISSED", "submitted_at": "2026-09-02T10:00:00Z"},
    ]
    review = ticket_pr.review_rollup_github(pull, reviews)
    assert review["reviewers"] == {"dana": None, "rkim": "approved", "lee": None}
    assert review["approved_by"] == ["rkim"] and review["awaiting"] == ["dana", "lee"]
    assert ticket_pr.review_line(review) == "review: approved by rkim; awaiting dana, lee; still a draft"
    merged = ticket_pr.review_rollup_github({"state": "closed", "merged": True}, [])
    assert merged["state"] == "MERGED"


def test_review_rollup_github_lists_a_requested_team_as_awaiting():
    pull = {
        "state": "open",
        "requested_teams": [{"slug": "gadgets"}],
        "base": {"repo": {"owner": {"login": "acme"}}},
    }
    review = ticket_pr.review_rollup_github(pull, [])
    assert review["awaiting"] == ["@acme/gadgets"]
    assert ticket_pr.review_line(review) == "review: awaiting @acme/gadgets"


# ---------------------------------------------------------------- review


def test_http_json_sends_no_content_type_without_a_body(monkeypatch):
    # Bitbucket 400s a bodiless approve / request-changes POST that claims JSON.
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"state": "approved"}'

    def fake_urlopen(request, timeout):
        sent.append(request)
        return Response()

    monkeypatch.setattr(ticket_pr.urllib.request, "urlopen", fake_urlopen)
    assert ticket_pr.http_json("POST", "https://example.org/approve", {}) == {"state": "approved"}
    ticket_pr.http_json("POST", "https://example.org/comments", {}, payload={"a": 1})
    assert sent[0].data is None and sent[0].get_header("Content-type") is None
    assert sent[1].get_header("Content-type") == "application/json"


def test_github_prefix_pins_the_provider(monkeypatch):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: pytest.fail("should not call git"))
    assert ticket_pr.repo_spec("github:owner/name") == ("github", "owner/name")
    assert ticket_pr.repo_spec("bitbucket:ws/slug") == ("bitbucket", "ws/slug")


def test_review_queue_defaults_to_the_origin_repo(monkeypatch, capsys):
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "git@github.com:owner/name.git")
    out = _run_cli(["--dry-run", "review-queue"], monkeypatch, capsys)
    assert "[dry-run] would list open PRs in github:owner/name" in out


def _bb_pull(pr_id, title, author, reviewers, participants=(), draft=False):
    return {
        "id": pr_id,
        "title": title,
        "author": author,
        "reviewers": list(reviewers),
        "participants": list(participants),
        "draft": draft,
        "source": {"branch": {"name": f"ACME-{pr_id}"}},
        "destination": {"branch": {"name": "master"}},
        "links": {"html": {"href": f"https://bitbucket.org/ws/slug/pull-requests/{pr_id}"}},
    }


def test_review_queue_bitbucket_marks_what_waits_on_me(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    me = {"uuid": "{me}", "display_name": "Me"}
    sam = {"uuid": "{sam}", "display_name": "Sam"}
    approved = {"user": me, "state": "approved", "participated_on": "2026-09-10T12:00:00.000000+00:00"}
    pulls = [
        _bb_pull(1, "Fresh work", sam, [me]),
        _bb_pull(2, "Mine", me, []),
        _bb_pull(3, "Asks someone else", sam, []),
        _bb_pull(4, "WIP half done", sam, [me]),
        _bb_pull(5, "Approved, untouched since", sam, [me], [approved]),
        _bb_pull(6, "Approved, pushed to since", sam, [me], [approved]),
    ]
    # 11:30-01:00 is 12:30 UTC (after the approval) and 12:30+01:00 is 11:30 UTC
    # (before it): string comparison gets both wrong, parsed comparison does not.
    commits = {
        5: [{"date": "2026-09-09T08:00:00+00:00"}],
        6: [{"date": "2026-09-10T11:30:00-01:00"}, {"date": "2026-09-10T12:30:00+01:00"}],
    }

    def fake_http(method, url, headers, **kwargs):
        if url.endswith("/2.0/user"):
            return me
        match = re.search(r"/pullrequests/(\d+)/commits", url)
        if match:
            return {"values": commits[int(match.group(1))]}
        return {"values": pulls}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["review-queue", "--repo", "bitbucket:ws/slug"])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert {pr["pr"]: pr["skip"] for pr in result["prs"]} == {
        1: None,
        2: "own",
        3: "not_requesting",
        4: "draft",
        5: "approved",
        6: None,
    }
    assert result["prs"][5]["commits_since_my_review"] == 1
    assert result["skipped"] == {"own": 1, "not_requesting": 1, "draft": 1, "approved": 1}
    assert "pull-requests/6 Approved, pushed to since (re-review: 1 commit(s) since your approved review)" in out


def test_review_queue_github_needs_a_review_request(monkeypatch, capsys):
    # A request to a team this account is on (a CODEOWNERS team) lands in
    # requested_teams, not requested_reviewers, and still asks for its review.
    monkeypatch.setenv("GITHUB_TOKEN", "tok")

    def pull(number, author, requested=(), draft=False, teams=()):
        return {
            "number": number,
            "title": f"PR {number}",
            "user": {"login": author},
            "draft": draft,
            "requested_reviewers": [{"login": login} for login in requested],
            "requested_teams": [{"slug": slug} for slug in teams],
            "head": {"ref": f"b{number}"},
            "base": {"ref": "main"},
            "html_url": f"https://github.com/owner/name/pull/{number}",
        }

    pulls = [
        pull(1, "sam", ["me"]),
        pull(2, "me"),
        pull(3, "sam"),
        pull(4, "sam", ["me"], draft=True),
        pull(5, "sam", teams=["gadgets"]),
        pull(6, "sam", teams=["platform"]),
    ]
    my_teams = [
        {"organization": {"login": "owner"}, "slug": "gadgets"},
        {"organization": {"login": "other"}, "slug": "platform"},
    ]

    def fake(method, url, headers, **kwargs):
        if url.endswith("/user"):
            return {"login": "me"}
        if "/user/teams?" in url:
            return my_teams
        return [] if "/reviews?" in url else pulls

    monkeypatch.setattr(ticket_pr, "http_json", fake)
    ticket_pr.main(["review-queue", "--repo", "github:owner/name"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert {pr["pr"]: (pr["skip"], pr["requested_teams"]) for pr in result["prs"]} == {
        1: (None, []),
        2: ("own", []),
        3: ("not_requesting", []),
        4: ("draft", []),
        5: (None, ["gadgets"]),
        # same slug in another org is not this account's team
        6: ("not_requesting", []),
    }


def test_review_queue_github_settles_a_reviewed_pr_until_a_commit_lands(monkeypatch, capsys):
    # A submitted review drops the reviewer from requested_reviewers, so a PR
    # already commented on read as an unreviewed not_requesting PR and was
    # summarised again as new. Its own latest review now settles it; a merge
    # of the base branch since is not new work, a real commit is.
    monkeypatch.setenv("GITHUB_TOKEN", "tok")

    def pull(number):
        return {
            "number": number,
            "title": f"PR {number}",
            "user": {"login": "sam"},
            "draft": False,
            "requested_reviewers": [],
            "head": {"ref": f"b{number}"},
            "base": {"ref": "main"},
            "html_url": f"https://github.com/owner/name/pull/{number}",
        }

    def review(login, state, at):
        return {"user": {"login": login}, "state": state, "submitted_at": at}

    def commit(at, parents=1):
        return {"commit": {"committer": {"date": at}}, "parents": [{}] * parents}

    reviews = {
        1: [review("me", "COMMENTED", "2026-10-14T16:26:29Z"), review("kim", "APPROVED", "2026-10-15T09:00:00Z")],
        2: [review("me", "COMMENTED", "2026-10-14T16:26:29Z")],
        3: [review("me", "APPROVED", "2026-10-14T16:26:29Z")],
        4: [review("kim", "COMMENTED", "2026-10-14T16:26:29Z")],
    }
    before = commit("2026-10-14T09:58:20-05:00")
    commits = {
        1: [before, commit("2026-10-15T12:04:36-05:00", parents=2)],
        2: [before, commit("2026-10-15T12:04:36-05:00")],
        3: [before],
    }

    def fake(method, url, headers, **kwargs):
        if url.endswith("/user"):
            return {"login": "me"}
        if "/user/teams?" in url:
            return []
        match = re.search(r"/pulls/(\d+)/(reviews|commits)\?", url)
        if match:
            number, kind = int(match.group(1)), match.group(2)
            return (reviews if kind == "reviews" else commits)[number]
        return [pull(1), pull(2), pull(3), pull(4)]

    monkeypatch.setattr(ticket_pr, "http_json", fake)
    ticket_pr.main(["review-queue", "--repo", "github:owner/name"])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert [(pr["pr"], pr["my_state"], pr["commits_since_my_review"], pr["skip"]) for pr in result["prs"]] == [
        (1, "commented", 0, "reviewed"),
        (2, "commented", 1, None),
        (3, "approved", 0, "approved"),
        (4, None, None, "not_requesting"),
    ]
    assert "pull/2 PR 2 (re-review: 1 commit(s) since your commented review)" in out


def test_review_queue_requested_in_org_adds_prs_from_unlisted_repos(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")

    def pull(repo, number, author, requested=()):
        return {
            "number": number,
            "title": f"PR {number}",
            "user": {"login": author},
            "draft": False,
            "requested_reviewers": [{"login": login} for login in requested],
            "head": {"ref": f"b{number}"},
            "base": {"ref": "main"},
            "html_url": f"https://github.com/acme/{repo}/pull/{number}",
        }

    def hit(repo, number):
        return {"number": number, "repository_url": f"https://api.github.com/repos/acme/{repo}"}

    calls = []

    def fake(method, url, headers, **kwargs):
        calls.append(url)
        if url.endswith("/user"):
            return {"login": "me"}
        if "/user/teams?" in url:
            return []
        if "/reviews?" in url:
            return []
        if "/search/issues?" in url:
            assert "review-requested%3Ame" in url and "org%3Aacme" in url
            return {"items": [hit("listed", 1), hit("other", 9)]}
        if url.endswith("/repos/acme/listed/pulls?state=open&per_page=100"):
            return [pull("listed", 1, "sam", ["me"]), pull("listed", 2, "sam")]
        if url.endswith("/repos/acme/other/pulls/9"):
            return pull("other", 9, "sam", ["me"])
        raise AssertionError(url)

    monkeypatch.setattr(ticket_pr, "http_json", fake)
    ticket_pr.main(["review-queue", "--repo", "github:acme/listed", "--requested-in", "acme"])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert [(pr["repo"], pr["pr"], pr["skip"]) for pr in result["prs"]] == [
        ("acme/listed", 1, None),
        ("acme/listed", 2, "not_requesting"),
        ("acme/other", 9, None),
    ]
    # the listed repo's hit is not fetched twice
    assert not any(url.endswith("/repos/acme/listed/pulls/1") for url in calls)
    assert "https://github.com/acme/other/pull/9 PR 9" in out


def test_pr_diff_bitbucket_writes_the_diff_and_file_stats(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    pull = {
        "id": 7,
        "title": "Add the thing",
        "author": {"display_name": "Sam"},
        "description": "why",
        "source": {"branch": {"name": "ACME-7-thing"}, "commit": {"hash": "abc123"}},
        "destination": {"branch": {"name": "master"}},
        "links": {"html": {"href": "https://bitbucket.org/ws/slug/pull-requests/7"}},
    }
    diffstat = {
        "values": [
            {
                "status": "modified",
                "old": {"path": "src/a.py"},
                "new": {"path": "src/a.py"},
                "lines_added": 3,
                "lines_removed": 1,
            },
            {
                "status": "renamed",
                "old": {"path": "src/b.py"},
                "new": {"path": "src/c.py"},
                "lines_added": 0,
                "lines_removed": 9,
            },
        ]
    }
    # one collection holds general, inline and reply comments; deleted ones stay as tombstones
    comments = {
        "values": [
            {
                "id": 4,
                "user": {"display_name": "Alex"},
                "created_on": "2026-09-14T10:00:00+00:00",
                "content": {"raw": "Dropped it"},
                "inline": {"path": "src/b.py", "from": 8, "to": None},
                "parent": {"id": 1},
            },
            {
                "id": 1,
                "user": {"display_name": "Sam"},
                "created_on": "2026-09-13T09:00:00+00:00",
                "content": {"raw": "Why remove the retry?"},
                "inline": {"path": "src/b.py", "from": 8, "to": None},
            },
            {
                "id": 2,
                "deleted": True,
                "user": {"display_name": "Sam"},
                "created_on": "2026-09-13T09:30:00+00:00",
                "content": {"raw": ""},
            },
            {
                "id": 3,
                "user": {"display_name": "Alex"},
                "created_on": "2026-09-14T09:00:00+00:00",
                "content": {"raw": "Rebased on master"},
            },
        ]
    }
    fetched = []

    def fake_bytes(url, headers):
        fetched.append(url)
        return b"diff --git a/src/a.py b/src/a.py\n"

    def fake_http(method, url, headers, **kwargs):
        if url.endswith("/diffstat"):
            return diffstat
        if "/comments?" in url:
            return comments
        return pull

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    monkeypatch.setattr(ticket_pr, "http_bytes", fake_bytes)
    out_path = tmp_path / "pr7.diff"
    ticket_pr.main(["pr-diff", "--repo", "bitbucket:ws/slug", "--pr", "7", "--out", str(out_path)])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert fetched == ["https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7/diff"]
    assert out_path.read_bytes() == b"diff --git a/src/a.py b/src/a.py\n"
    assert out.splitlines()[0] == f"PR #7 Add the thing: 2 files, 3 comments, diff in {out_path}"
    assert result == {
        "pr": 7,
        "title": "Add the thing",
        "author": "Sam",
        "source": "ACME-7-thing",
        "destination": "master",
        "head": "abc123",
        "description": "why",
        "url": "https://bitbucket.org/ws/slug/pull-requests/7",
        "files": [
            {"path": "src/a.py", "status": "modified", "previous_path": None, "additions": 3, "deletions": 1},
            {"path": "src/c.py", "status": "renamed", "previous_path": "src/b.py", "additions": 0, "deletions": 9},
        ],
        "comments": [
            {
                "id": 1,
                "kind": "inline",
                "author": "Sam",
                "created": "2026-09-13T09:00:00+00:00",
                "body": "Why remove the retry?",
                "path": "src/b.py",
                "line": 8,
                "reply_to": None,
                "state": None,
            },
            {
                "id": 3,
                "kind": "comment",
                "author": "Alex",
                "created": "2026-09-14T09:00:00+00:00",
                "body": "Rebased on master",
                "path": None,
                "line": None,
                "reply_to": None,
                "state": None,
            },
            {
                "id": 4,
                "kind": "inline",
                "author": "Alex",
                "created": "2026-09-14T10:00:00+00:00",
                "body": "Dropped it",
                "path": "src/b.py",
                "line": 8,
                "reply_to": 1,
                "state": None,
            },
        ],
        "diff_path": str(out_path),
    }


def test_github_pr_diff_stitches_file_patches_when_the_diff_is_too_large(monkeypatch):
    base = "https://api.github.com/repos/owner/name/pulls/12"
    files = [
        {"filename": "src/a.py", "status": "modified", "patch": "@@ -1 +1 @@\n-x\n+y"},
        {
            "filename": "src/new.py",
            "previous_filename": "src/old.py",
            "status": "renamed",
            "patch": "@@ -1 +1 @@\n-a\n+b",
        },
        {"filename": "data/big.csv", "status": "added"},
    ]
    asked = []

    def fake_bytes(url, headers, tolerate=(), **kwargs):
        asked.append((url, headers.get("Accept"), tolerate))
        # GitHub's answer when a PR's diff is past its size limit
        return None

    monkeypatch.setattr(ticket_pr, "http_bytes", fake_bytes)
    monkeypatch.setattr(ticket_pr, "http_json", lambda method, url, headers, **kwargs: files)
    diff = ticket_pr.github_pr_diff("owner/name", 12, {}).decode()
    assert asked == [(base, "application/vnd.github.diff", (406,))]
    assert diff == (
        "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-x\n+y\n"
        "diff --git a/src/old.py b/src/new.py\n--- a/src/old.py\n+++ b/src/new.py\n@@ -1 +1 @@\n-a\n+b\n"
        "diff --git a/data/big.csv b/data/big.csv\n--- a/data/big.csv\n+++ b/data/big.csv\n"
        "(no patch from GitHub: file too large or binary)\n"
    )


def test_pr_diff_github_reads_every_kind_of_comment(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    base = "https://api.github.com/repos/owner/name/pulls/12"
    pull = {
        "number": 12,
        "title": "Retry the upload",
        "user": {"login": "sam"},
        "body": "why",
        "head": {"ref": "ACME-12-retry", "sha": "abc123"},
        "base": {"ref": "main"},
        "html_url": "https://github.com/owner/name/pull/12",
    }
    # GitHub keeps them in three places: the conversation, diff lines, and review bodies
    responses = {
        f"{base}/files?": [{"filename": "src/a.py", "status": "modified", "additions": 3, "deletions": 1}],
        "/issues/12/comments?": [
            {"id": 1, "user": {"login": "sam"}, "created_at": "2026-09-12T09:00:00Z", "body": "Ready for a look"}
        ],
        f"{base}/comments?": [
            {
                "id": 3,
                "user": {"login": "sam"},
                "created_at": "2026-09-13T11:00:00Z",
                "body": "Dropped it",
                "path": "src/a.py",
                "line": None,
                "original_line": 40,
                "in_reply_to_id": 2,
            },
            {
                "id": 2,
                "user": {"login": "me"},
                "created_at": "2026-09-13T10:00:00Z",
                "body": "Why the retry?",
                "path": "src/a.py",
                "line": 40,
            },
        ],
        f"{base}/reviews?": [
            {
                "id": 9,
                "user": {"login": "me"},
                "submitted_at": "2026-09-13T10:00:05Z",
                "body": "One question inline",
                "state": "CHANGES_REQUESTED",
            },
            {
                "id": 10,
                "user": {"login": "me"},
                "submitted_at": "2026-09-14T08:00:00Z",
                "body": "",
                "state": "APPROVED",
            },
        ],
    }
    fetched = []

    def fake_http(method, url, headers, **kwargs):
        fetched.append(url)
        if url == base:
            return pull
        return next(resp for marker, resp in responses.items() if marker in url)

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    monkeypatch.setattr(ticket_pr, "http_bytes", lambda url, headers, **kwargs: b"diff")
    out_path = tmp_path / "pr12.diff"
    ticket_pr.main(["pr-diff", "--repo", "github:owner/name", "--pr", "12", "--out", str(out_path)])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert out.splitlines()[0] == f"PR #12 Retry the upload: 1 files, 4 comments, diff in {out_path}"
    assert f"{base}/reviews?per_page=100&page=1" in fetched
    assert result["comments"] == [
        {
            "id": 1,
            "kind": "comment",
            "author": "sam",
            "created": "2026-09-12T09:00:00Z",
            "body": "Ready for a look",
            "path": None,
            "line": None,
            "reply_to": None,
            "state": None,
        },
        {
            "id": 2,
            "kind": "inline",
            "author": "me",
            "created": "2026-09-13T10:00:00Z",
            "body": "Why the retry?",
            "path": "src/a.py",
            "line": 40,
            "reply_to": None,
            "state": None,
        },
        {
            "id": 9,
            "kind": "review",
            "author": "me",
            "created": "2026-09-13T10:00:05Z",
            "body": "One question inline",
            "path": None,
            "line": None,
            "reply_to": None,
            "state": "CHANGES_REQUESTED",
        },
        {
            "id": 3,
            "kind": "inline",
            "author": "sam",
            "created": "2026-09-13T11:00:00Z",
            "body": "Dropped it",
            "path": "src/a.py",
            "line": 40,
            "reply_to": 2,
            "state": None,
        },
    ]


def _record_http(monkeypatch, responses):
    calls = []

    def fake_http(method, url, headers, payload=None, **kwargs):
        calls.append((method, url, payload))
        resp = next(resp for suffix, resp in responses.items() if url.endswith(suffix))
        return resp.pop(0) if isinstance(resp, list) else resp

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    return calls


def test_pr_review_bitbucket_posts_the_comment_before_the_vote(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    calls = _record_http(monkeypatch, {"/comments": {"id": 55}, "/request-changes": {"state": "changes_requested"}})
    ticket_pr.main(
        [
            "pr-review",
            "--repo",
            "bitbucket:ws/slug",
            "--pr",
            "7",
            "--action",
            "request-changes",
            "--body",
            "The banner prints too early.",
        ]
    )
    base = "https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7"
    assert calls == [
        ("POST", f"{base}/comments", {"content": {"raw": "The banner prints too early."}}),
        ("POST", f"{base}/request-changes", None),
    ]
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["state"] == "changes_requested" and result["comment_id"] == 55


def test_pr_review_bitbucket_approve_is_one_bodiless_post(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    calls = _record_http(monkeypatch, {"/approve": {"state": "approved"}})
    ticket_pr.main(["pr-review", "--repo", "bitbucket:ws/slug", "--pr", "7", "--action", "approve"])
    assert calls == [
        ("POST", "https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7/approve", None),
    ]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["state"] == "approved"


def test_pr_review_github_submits_one_review(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(
        monkeypatch,
        {"/reviews": {"state": "COMMENTED", "html_url": "https://github.com/owner/name/pull/12#pullrequestreview-1"}},
    )
    ticket_pr.main(
        ["pr-review", "--repo", "github:owner/name", "--pr", "12", "--action", "comment", "--body", "Why the retry?"]
    )
    assert calls == [
        (
            "POST",
            "https://api.github.com/repos/owner/name/pulls/12/reviews",
            {"event": "COMMENT", "body": "Why the retry?"},
        )
    ]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["state"] == "COMMENTED"


def test_pr_review_rejects_an_empty_body(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    with pytest.raises(SystemExit, match="empty review body"):
        ticket_pr.main(
            ["pr-review", "--repo", "github:owner/name", "--pr", "12", "--action", "request-changes", "--body", "  "]
        )


def test_review_commands_dry_run(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    out = _run_cli(["--dry-run", "review-queue", "--repo", "bitbucket:ws/slug"], monkeypatch, capsys)
    assert "[dry-run] would list open PRs in bitbucket:ws/slug" in out
    out = _run_cli(["--dry-run", "pr-diff", "--repo", "bitbucket:ws/slug", "--pr", "7"], monkeypatch, capsys)
    assert json.loads(out.strip().splitlines()[-1])["dry_run"] is True
    out = _run_cli(
        ["--dry-run", "pr-review", "--repo", "bitbucket:ws/slug", "--pr", "7", "--action", "approve"],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] POST https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/7/approve" in out


def test_dismiss_review_dismisses_only_this_accounts_standing_reviews(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    reviews = [
        {"id": 1, "user": {"login": "me"}, "state": "COMMENTED"},
        {"id": 2, "user": {"login": "me"}, "state": "APPROVED"},
        {"id": 3, "user": {"login": "someone"}, "state": "APPROVED"},
        {"id": 4, "user": {"login": "me"}, "state": "DISMISSED"},
    ]
    calls = _record_http(
        monkeypatch,
        {"/user": {"login": "me"}, "page=1": [reviews], "/reviews/2/dismissals": {"state": "DISMISSED"}},
    )
    ticket_pr.main(["dismiss-review", "--repo", "github:owner/name", "--pr", "12", "--body", "Not yet."])
    pull = "https://api.github.com/repos/owner/name/pulls/12"
    assert calls == [
        ("GET", "https://api.github.com/user", None),
        ("GET", f"{pull}/reviews?per_page=100&page=1", None),
        ("PUT", f"{pull}/reviews/2/dismissals", {"message": "Not yet.", "event": "DISMISS"}),
    ]
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["dismissed"] == [{"id": 2, "was": "APPROVED", "state": "DISMISSED"}]


def test_dismiss_review_with_nothing_standing_sends_no_dismissal(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(
        monkeypatch, {"/user": {"login": "me"}, "page=1": [[{"id": 1, "user": {"login": "me"}, "state": "COMMENTED"}]]}
    )
    ticket_pr.main(["dismiss-review", "--repo", "github:owner/name", "--pr", "12", "--body", "Not yet."])
    assert [c[0] for c in calls] == ["GET", "GET"]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["dismissed"] == []


def test_dismiss_review_needs_a_message_and_github(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    with pytest.raises(SystemExit, match="empty dismissal message"):
        ticket_pr.main(["dismiss-review", "--repo", "github:owner/name", "--pr", "12", "--body", " "])
    with pytest.raises(SystemExit, match="GitHub-only"):
        ticket_pr.main(["dismiss-review", "--repo", "bitbucket:ws/slug", "--pr", "7", "--body", "x"])


def test_dismiss_review_dry_run_sends_nothing(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    out = _run_cli(
        ["--dry-run", "dismiss-review", "--repo", "github:owner/name", "--pr", "12", "--body", "Not yet."],
        monkeypatch,
        capsys,
    )
    assert "[dry-run] PUT https://api.github.com/repos/owner/name/pulls/12/reviews/<id>/dismissals" in out
    assert json.loads(out.strip().splitlines()[-1])["dry_run"] is True


# ---------------------------------------------------------------- merge


def _github_pull(state, auto_merge=None):
    return {
        "number": 12,
        "node_id": "PR_node",
        "html_url": "https://github.com/owner/name/pull/12",
        "head": {"sha": "abc123", "ref": "feature/x", "repo": {"full_name": "owner/name"}},
        "mergeable": True,
        "mergeable_state": state,
        "auto_merge": auto_merge,
    }


def _branch_free():
    """What GitHub answers while nothing stops a merged PR's head branch from being deleted.

    _record_http reads a list as a queue of answers, so each list of open PRs is queued once.
    """
    return {
        "/repos/owner/name": {"default_branch": "master"},
        "head=owner:feature/x": [[]],
        "base=feature/x": [[]],
        "/git/refs/heads/feature/x": {},
    }


BRANCH_CALLS = [
    ("GET", "https://api.github.com/repos/owner/name", None),
    ("GET", "https://api.github.com/repos/owner/name/pulls?state=open&head=owner:feature/x", None),
    ("GET", "https://api.github.com/repos/owner/name/pulls?state=open&base=feature/x", None),
    ("DELETE", "https://api.github.com/repos/owner/name/git/refs/heads/feature/x", None),
]


def test_merge_state_github_reads_a_full_pull_without_another_request(monkeypatch):
    calls = _record_http(monkeypatch, {})
    queued = {"merge_method": "squash", "enabled_by": {"login": "dana"}}
    state = ticket_pr.merge_state_github("owner/name", _github_pull("blocked", queued), {})
    assert state == {
        "mergeable_state": "blocked",
        "auto_merge": True,
        "auto_merge_method": "squash",
        "auto_merge_by": "dana",
    }
    assert calls == []


def test_merge_state_github_refetches_a_pull_found_by_branch(monkeypatch):
    # the list endpoint returns the PR without its merge state
    calls = _record_http(monkeypatch, {"/pulls/12": _github_pull("behind")})
    state = ticket_pr.merge_state_github("owner/name", {"number": 12}, {})
    assert state == {
        "mergeable_state": "behind",
        "auto_merge": False,
        "auto_merge_method": None,
        "auto_merge_by": None,
    }
    assert calls == [("GET", "https://api.github.com/repos/owner/name/pulls/12", None)]


def test_merge_pr_dry_run_is_parseable(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    out = _run_cli(["--dry-run", "merge-pr", "--repo", "owner/name", "--pr", "12"], monkeypatch, capsys)
    assert "[dry-run] would squash-merge PR #12 in owner/name" in out
    assert json.loads(out.strip().splitlines()[-1])["dry_run"] is True


def test_merge_pr_merges_a_clean_pr_pinned_to_its_head(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(
        monkeypatch, {"/merge": {"sha": "def456", "merged": True}, "/pulls/12": _github_pull("clean"), **_branch_free()}
    )
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    base = "https://api.github.com/repos/owner/name/pulls/12"
    merge_calls = [("GET", base, None), ("PUT", f"{base}/merge", {"merge_method": "squash", "sha": "abc123"})]
    # the head branch goes only after the merge, and only once nothing else uses it
    assert calls == merge_calls + BRANCH_CALLS
    out = capsys.readouterr().out
    assert "PR #12 merged (squash): def456; branch feature/x deleted" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["merged"] is True and result["sha"] == "def456"
    assert (
        result["branch"] == "feature/x" and result["branch_deleted"] is True and result["branch_kept_because"] is None
    )


def _merge_clean_pr(monkeypatch, capsys, responses=None, pull=None):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    answers = {"/merge": {"sha": "def456", "merged": True}, "/pulls/12": pull or _github_pull("clean")}
    calls = _record_http(monkeypatch, {**answers, **_branch_free(), **(responses or {})})
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    return calls, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_merge_pr_keeps_a_branch_an_open_pr_still_merges_into(monkeypatch, capsys):
    calls, result = _merge_clean_pr(monkeypatch, capsys, {"base=feature/x": [[{"number": 30}]]})
    assert not any(method == "DELETE" for method, _url, _payload in calls)
    assert result["merged"] is True and result["branch_deleted"] is False
    assert result["branch_kept_because"] == "feature/x is the base of open PR #30"


def test_merge_pr_leaves_a_forks_branch_alone(monkeypatch, capsys):
    pull = _github_pull("clean")
    pull["head"]["repo"] = {"full_name": "someone/name"}
    calls, result = _merge_clean_pr(monkeypatch, capsys, pull=pull)
    assert [method for method, _url, _payload in calls] == ["GET", "PUT"]
    assert result["merged"] is True and result["branch_deleted"] is False
    assert result["branch_kept_because"] == "the head branch is not in this repo"


def _failing_delete(monkeypatch, message):
    """http_json that answers like _branch_free but fails the DELETE with ``message``."""
    answers = {"/merge": {"sha": "def456", "merged": True}, "/pulls/12": _github_pull("clean"), **_branch_free()}

    def fake_http(method, url, headers, payload=None, **kwargs):
        if method == "DELETE":
            raise SystemExit(f"DELETE {url} failed: HTTP {message}")
        resp = next(resp for suffix, resp in answers.items() if url.endswith(suffix))
        return resp.pop(0) if isinstance(resp, list) else resp

    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(ticket_pr, "http_json", fake_http)


def test_merge_pr_counts_a_branch_github_already_deleted_as_deleted(monkeypatch, capsys):
    # A repo with delete-on-merge removes the branch itself before the DELETE lands.
    _failing_delete(monkeypatch, '422\n{"message":"Reference does not exist"}')
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["merged"] is True and result["branch_deleted"] is True


def test_merge_pr_reports_a_branch_it_could_not_delete_without_failing_the_merge(monkeypatch, capsys):
    _failing_delete(monkeypatch, '403\n{"message":"Resource not accessible"}')
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["merged"] is True and result["branch_deleted"] is False
    assert result["branch_kept_because"].endswith("failed: HTTP 403")
    assert "branch feature/x kept: DELETE" in out


def test_merge_pr_waits_out_an_unknown_state_after_a_push(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(ticket_pr.time, "sleep", lambda seconds: None)
    calls = _record_http(
        monkeypatch,
        {
            "/merge": {"sha": "def456", "merged": True},
            "/pulls/12": [_github_pull("unknown"), _github_pull("clean")],
            **_branch_free(),
        },
    )
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    base = "https://api.github.com/repos/owner/name/pulls/12"
    assert calls[:3] == [
        ("GET", base, None),
        ("GET", base, None),
        ("PUT", f"{base}/merge", {"merge_method": "squash", "sha": "abc123"}),
    ]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["merged"] is True


def test_merge_pr_enables_auto_merge_while_blocked(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(
        monkeypatch,
        {
            "/graphql": {"data": {}},
            "/pulls/12": [_github_pull("blocked"), _github_pull("blocked", {"merge_method": "squash"})],
        },
    )
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    assert [call[:2] for call in calls] == [
        ("GET", "https://api.github.com/repos/owner/name/pulls/12"),
        ("POST", "https://api.github.com/graphql"),
        ("GET", "https://api.github.com/repos/owner/name/pulls/12"),
    ]
    assert calls[1][2]["variables"] == {"id": "PR_node", "method": "SQUASH"}
    out = capsys.readouterr().out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["auto_merge"] is True and result["merged"] is False
    # nothing is merged yet, so the branch is still needed
    assert result["branch_deleted"] is False and "its branch stays until then" in out


def test_merge_pr_refuses_a_pr_with_a_failing_check(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(monkeypatch, {"/pulls/12": _github_pull("unstable")})
    with pytest.raises(SystemExit, match="'unstable'"):
        ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])
    assert calls == [("GET", "https://api.github.com/repos/owner/name/pulls/12", None)]


def test_merge_pr_merges_a_pr_with_a_failing_check_when_allowed(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(
        monkeypatch,
        {"/merge": {"sha": "def456", "merged": True}, "/pulls/12": _github_pull("unstable"), **_branch_free()},
    )
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12", "--allow-failing-checks"])
    base = "https://api.github.com/repos/owner/name/pulls/12"
    assert calls[:2] == [("GET", base, None), ("PUT", f"{base}/merge", {"merge_method": "squash", "sha": "abc123"})]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["merged"] is True


def test_merge_pr_still_refuses_a_conflict_when_failing_checks_are_allowed(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(monkeypatch, {"/pulls/12": _github_pull("dirty")})
    with pytest.raises(SystemExit, match="'dirty'"):
        ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12", "--allow-failing-checks"])
    assert calls == [("GET", "https://api.github.com/repos/owner/name/pulls/12", None)]


def test_merge_pr_disables_a_queued_auto_merge(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(
        monkeypatch,
        {
            "/graphql": {"data": {}},
            "/pulls/12": [_github_pull("blocked", {"merge_method": "squash"}), _github_pull("blocked")],
        },
    )
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12", "--disable-auto-merge"])
    assert [call[:2] for call in calls] == [
        ("GET", "https://api.github.com/repos/owner/name/pulls/12"),
        ("POST", "https://api.github.com/graphql"),
        ("GET", "https://api.github.com/repos/owner/name/pulls/12"),
    ]
    assert "disablePullRequestAutoMerge" in calls[1][2]["query"]
    assert calls[1][2]["variables"] == {"id": "PR_node"}
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["auto_merge"] is False and result["changed"] is True and result["merged"] is False


def test_merge_pr_disable_is_a_no_op_without_auto_merge(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    calls = _record_http(monkeypatch, {"/pulls/12": _github_pull("blocked")})
    ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12", "--disable-auto-merge"])
    assert calls == [("GET", "https://api.github.com/repos/owner/name/pulls/12", None)]
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["auto_merge"] is False and result["changed"] is False


def test_merge_pr_reports_a_rejected_auto_merge(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    _record_http(
        monkeypatch,
        {
            "/graphql": {"errors": [{"message": "Auto merge is not allowed for this repository"}]},
            "/pulls/12": _github_pull("blocked"),
        },
    )
    with pytest.raises(SystemExit, match="Auto merge is not allowed"):
        ticket_pr.main(["merge-pr", "--repo", "owner/name", "--pr", "12"])


def _bb_merge_pull(state="OPEN", vote="approved", draft=False):
    alex = {"uuid": "{alex}", "display_name": "Alex Reviewer"}
    pull = _bb_pull(
        98,
        "Drop overrides",
        {"display_name": "Me"},
        [alex],
        [{"user": alex, "role": "REVIEWER", "state": vote}],
        draft=draft,
    )
    pull["state"] = state
    pull["source"]["commit"] = {"hash": "abc123"}
    return pull


def _bb_env(monkeypatch):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")


BB_PULL_URL = "https://api.bitbucket.org/2.0/repositories/ws/slug/pullrequests/98"
BB_BRANCH_URL = "https://api.bitbucket.org/2.0/repositories/ws/slug/refs/branches/ACME-98"


def _bb_branch_free():
    """No open PR targets the source branch, and the branch is gone (404) once the merge closed it."""
    return {"ACME-98%22": {"values": []}, "/refs/branches/ACME-98": None}


def test_merge_pr_bitbucket_merges_an_approved_pr_with_the_repo_default(monkeypatch, capsys):
    _bb_env(monkeypatch)
    merged = {**_bb_merge_pull(state="MERGED"), "merge_commit": {"hash": "def456"}}
    calls = _record_http(
        monkeypatch,
        {"/pullrequests/98": _bb_merge_pull(), "/statuses": {"values": []}, "/merge": merged, **_bb_branch_free()},
    )
    ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98"])
    # the merge closes the source branch, and the result is read back from the repo
    assert calls[-2:] == [
        ("POST", f"{BB_PULL_URL}/merge", {"type": "pullrequest", "close_source_branch": True}),
        ("GET", BB_BRANCH_URL, None),
    ]
    out = capsys.readouterr().out
    assert "branch ACME-98 deleted" in out
    result = json.loads(out.strip().splitlines()[-1])
    assert result["merged"] is True and result["sha"] == "def456" and result["merge_strategy"] is None
    assert result["review"]["state"] == "MERGED"
    assert result["branch"] == "ACME-98" and result["branch_deleted"] is True


def test_merge_pr_bitbucket_keeps_a_source_branch_an_open_pr_targets(monkeypatch, capsys):
    _bb_env(monkeypatch)
    merged = {**_bb_merge_pull(state="MERGED"), "merge_commit": {"hash": "def456"}}
    calls = _record_http(
        monkeypatch,
        {
            "/pullrequests/98": _bb_merge_pull(),
            "/statuses": {"values": []},
            "/merge": merged,
            "ACME-98%22": {"values": [{"id": 120}]},
        },
    )
    ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98"])
    assert calls[-1] == ("POST", f"{BB_PULL_URL}/merge", {"type": "pullrequest", "close_source_branch": False})
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["merged"] is True and result["branch_deleted"] is False
    assert result["branch_kept_because"] == "open PR #120 targets it"


def test_merge_pr_bitbucket_says_so_when_the_branch_is_still_listed(monkeypatch, capsys):
    _bb_env(monkeypatch)
    merged = {**_bb_merge_pull(state="MERGED"), "merge_commit": {"hash": "def456"}}
    answers = {"/pullrequests/98": _bb_merge_pull(), "/statuses": {"values": []}, "/merge": merged}
    _record_http(monkeypatch, {**answers, **_bb_branch_free(), "/refs/branches/ACME-98": {"name": "ACME-98"}})
    ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["merged"] is True and result["branch_deleted"] is False
    assert "still lists it" in result["branch_kept_because"]


def test_merge_pr_bitbucket_maps_the_method_to_a_strategy(monkeypatch, capsys):
    _bb_env(monkeypatch)
    merged = {**_bb_merge_pull(state="MERGED"), "merge_commit": {"hash": "def456"}}
    calls = _record_http(
        monkeypatch,
        {"/pullrequests/98": _bb_merge_pull(), "/statuses": {"values": []}, "/merge": merged, **_bb_branch_free()},
    )
    ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98", "--method", "merge"])
    assert calls[-2][2] == {"type": "pullrequest", "close_source_branch": True, "merge_strategy": "merge_commit"}


def test_merge_pr_bitbucket_follows_a_slow_merge_to_its_end(monkeypatch, capsys):
    # A merge past Bitbucket's timeout answers 202 with no body.
    _bb_env(monkeypatch)
    monkeypatch.setattr(ticket_pr.time, "sleep", lambda _s: None)
    merged = {**_bb_merge_pull(state="MERGED"), "merge_commit": {"hash": "def456"}}
    calls = _record_http(
        monkeypatch,
        {
            "/pullrequests/98": [_bb_merge_pull(), _bb_merge_pull(), merged],
            "/statuses": {"values": []},
            "/merge": {},
            **_bb_branch_free(),
        },
    )
    ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98"])
    # the PR, its builds, PRs into its branch, the merge, two reads until MERGED, the branch
    assert [c[0] for c in calls] == ["GET", "GET", "GET", "POST", "GET", "GET", "GET"]
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1])["sha"] == "def456"


@pytest.mark.parametrize(
    "pull, statuses, reason",
    [
        (_bb_merge_pull(vote=None), [], "no approval yet"),
        (_bb_merge_pull(vote="changes_requested"), [], "changes requested by Alex Reviewer"),
        (_bb_merge_pull(draft=True), [], "still a draft"),
        (_bb_merge_pull(state="DECLINED"), [], "it is DECLINED"),
        (_bb_merge_pull(), [{"key": "build", "state": "FAILED"}], "builds not green: build"),
    ],
)
def test_merge_pr_bitbucket_never_merges_a_pr_that_is_not_ready(monkeypatch, pull, statuses, reason):
    _bb_env(monkeypatch)
    calls = _record_http(monkeypatch, {"/pullrequests/98": pull, "/statuses": {"values": statuses}})
    with pytest.raises(SystemExit, match=reason):
        ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98"])
    assert all(method == "GET" for method, _url, _payload in calls)


def test_merge_pr_bitbucket_dry_run_is_parseable(monkeypatch, capsys):
    _bb_env(monkeypatch)
    out = _run_cli(["--dry-run", "merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98"], monkeypatch, capsys)
    assert "[dry-run] would merge PR #98 in ws/slug (repo default strategy) once it is approved" in out
    assert json.loads(out.strip().splitlines()[-1])["dry_run"] is True


def test_merge_pr_bitbucket_has_no_auto_merge_to_disable(monkeypatch):
    _bb_env(monkeypatch)
    with pytest.raises(SystemExit, match="no queued auto-merge"):
        ticket_pr.main(["merge-pr", "--repo", "bitbucket:ws/slug", "--pr", "98", "--disable-auto-merge"])


def test_workflow_runs_jobs_lists_each_runs_jobs(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_TOKEN", "t")

    def fake_http(method, url, *a, **k):
        if url.endswith("/actions/runs/7/jobs?per_page=100"):
            return {"jobs": [{"id": 70, "name": "deploy", "status": "completed", "conclusion": "failure"}]}
        return {"workflow_runs": [_run(7, "completed", "failure")]}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    ticket_pr.main(["workflow-runs", "--repo", "acme/widgets", "--workflow", "deploy.yaml", "--limit", "1", "--jobs"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["runs"][0]["jobs"] == [{"id": 70, "name": "deploy", "status": "completed", "conclusion": "failure"}]


# ---------------------------------------------------------------- activity


def test_activity_window_defaults_to_the_previous_7_days_through_today():
    first, last, start, end = ticket_pr.activity_window(None, "2026-10-06")
    assert (first.isoformat(), last.isoformat()) == ("2026-09-29", "2026-10-06")
    assert (start.date().isoformat(), end.date().isoformat()) == ("2026-09-29", "2026-10-07")
    assert start.hour == end.hour == 0


def test_activity_window_refuses_a_backwards_range():
    with pytest.raises(SystemExit, match="after"):
        ticket_pr.activity_window("2026-10-06", "2026-10-01")


def test_activity_dry_run_touches_nothing(monkeypatch, capsys):
    _jira_env(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    out = _run_cli(
        ["--dry-run", "activity", "--since", "2026-09-01", "--until", "2026-09-07", "--repo", "github:owner/name"],
        monkeypatch,
        capsys,
    )
    result = json.loads(out.strip().splitlines()[-1])
    assert result["window"]["since"] == "2026-09-01"
    assert result["window"]["until"] == "2026-09-07"


def test_activity_bitbucket_keeps_only_my_own_work_inside_the_window(monkeypatch, capsys):
    monkeypatch.setenv("BITBUCKET_USER", "me@example.com")
    monkeypatch.setenv("BITBUCKET_TOKEN", "tok")
    inside, before, after = "2026-09-03T15:00:00+00:00", "2026-08-20T15:00:00+00:00", "2026-09-20T15:00:00+00:00"
    me = {"uuid": "{me}", "display_name": "Me"}
    sam = {"uuid": "{sam}", "display_name": "Sam"}

    def pull(pr_id, author, created, state="OPEN"):
        return {**_bb_pull(pr_id, f"PR {pr_id}", author, []), "created_on": created, "state": state}

    def update(author, at, **changes):
        return {"update": {"author": author, "date": at, "changes": changes}}

    def commit(sha, author, at, message="work"):
        return {
            "hash": sha,
            "date": at,
            "message": message,
            "author": {"raw": "Me <me@example.com>", **({"user": author} if author else {})},
            "links": {"html": {"href": f"https://bitbucket.org/ws/slug/commits/{sha}"}},
        }

    pulls = {
        1: pull(1, me, inside),  # mine, opened inside the window
        2: pull(2, sam, before, state="MERGED"),  # sam's, merged by me
        3: pull(3, sam, before),  # sam's, I only approved and commented
        4: pull(4, me, before),  # mine, but nothing I did falls inside
        5: pull(5, sam, before, state="DECLINED"),  # sam's, declined by me
    }
    activity = {
        1: [
            update(me, inside),  # the creation entry: no changes, already told by "opened"
            update(me, inside, title={"old": "a", "new": "b"}, draft={"old": True, "new": False}),
            update(me, inside, reviewers={"added": [sam]}),
            update(sam, inside, title={"old": "b", "new": "c"}),
        ],
        2: [update(me, inside, status={"old": "open", "new": "fulfilled"})],
        3: [{"approval": {"user": me, "date": inside}}, {"comment": {"user": me, "created_on": inside}}],
        4: [update(me, after, description={"old": "a", "new": "b"})],
        5: [update(me, inside, status={"old": "open", "new": "rejected"})],
    }
    pr_commits = {
        1: [commit("a1", me, inside, "first\n\nbody"), commit("a2", sam, inside), commit("a3", None, inside)],
        2: [commit("b1", sam, inside)],
        3: [],
        4: [commit("d1", me, before)],
        5: [],
    }
    # A page is only the end of the walk when every commit on it is older than
    # the window: page one still holds one inside it, page two holds none.
    branch_pages = {
        "1": {
            "values": [commit("m0", me, after), commit("m1", me, inside), commit("m2", sam, inside)],
            "next": "https://api.bitbucket.org/2.0/repositories/ws/slug/commits/main?page=2",
        },
        "2": {
            "values": [commit("m3", me, before)],
            "next": "https://api.bitbucket.org/2.0/repositories/ws/slug/commits/main?page=3",
        },
    }
    calls = []

    def fake(method, url, headers, **kwargs):
        calls.append(url)
        path = url.split("?")[0]
        if path.endswith("/2.0/user"):
            return me
        if path.endswith("/repositories/ws/slug"):
            return {"mainbranch": {"name": "main"}}
        if path.endswith("/commits/main"):
            page = re.search(r"[?&]page=(\d+)", url)
            return branch_pages[page.group(1) if page else "1"]
        if path.endswith("/pullrequests"):
            return {"values": [{"id": pr_id} for pr_id in pulls]}
        number = int(re.search(r"/pullrequests/(\d+)", path).group(1))
        if path.endswith("/activity"):
            return {"values": activity[number]}
        if path.endswith("/commits"):
            return {"values": pr_commits[number]}
        return pulls[number]

    monkeypatch.setattr(ticket_pr, "http_json", fake)
    ticket_pr.main(
        ["activity", "--no-jira", "--since", "2026-09-01", "--until", "2026-09-07", "--repo", "bitbucket:ws/slug"]
    )
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert result["tickets"] == []
    assert {p["pr"]: [a["event"] for a in p["actions"]] for p in result["prs"]} == {
        1: ["opened", "renamed", "ready_for_review", "review_requested"],
        2: ["merged"],
        5: ["closed"],
    }
    assert [c["sha"] for c in result["prs"][0]["commits"]] == ["a1"]
    assert result["prs"][0]["commits"][0]["message"] == "first"
    assert [(p["provider"], p["state"], p["author"]) for p in result["prs"]] == [
        ("bitbucket", "open", "Me"),
        ("bitbucket", "merged", "Sam"),
        ("bitbucket", "declined", "Sam"),
    ]
    assert [c["sha"] for c in result["commits"]] == ["m1"]
    assert not any("page=3" in url for url in calls)
    candidates = urllib.parse.unquote_plus(next(u for u in calls if u.split("?")[0].endswith("/pullrequests")))
    assert "updated_on >=" in candidates and "created_on <" in candidates
    assert all(f"state={state}" in candidates for state in ("OPEN", "MERGED", "DECLINED", "SUPERSEDED"))


def test_activity_no_repos_reads_jira_alone(monkeypatch, capsys):
    _jira_env(monkeypatch)

    def fake(method, url, headers, **kwargs):
        if "/rest/api/" not in url:
            raise AssertionError(url)
        return {"accountId": "acc-me"} if url.endswith("/myself") else {"issues": []}

    monkeypatch.setattr(ticket_pr, "http_json", fake)
    ticket_pr.main(["activity", "--no-repos", "--since", "2026-09-01", "--until", "2026-09-07"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (result["tickets"], result["prs"], result["commits"]) == ([], [], [])


def test_activity_keeps_only_my_own_work_inside_the_window(monkeypatch, capsys):
    _jira_env(monkeypatch)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    inside, before, after = "2026-09-03T15:00:00Z", "2026-08-20T15:00:00Z", "2026-09-20T15:00:00Z"

    def history(account, created, field, from_, to):
        return {
            "author": {"accountId": account},
            "created": created,
            "items": [{"fieldId": field, "fromString": from_, "toString": to}],
        }

    changelogs = {
        "ACME-1": [
            history("acc-me", "2026-09-02T10:00:00.000+0000", "status", "Open", "In Progress"),
            history("acc-other", "2026-09-03T10:00:00.000+0000", "status", "In Progress", "Done"),
            history("acc-me", "2026-09-04T10:00:00.000+0000", "assignee", None, "Me"),
            history("acc-me", "2026-08-01T10:00:00.000+0000", "status", "New", "Open"),
        ],
        "ACME-2": [history("acc-other", "2026-09-02T10:00:00.000+0000", "status", "Open", "Done")],
    }

    def pull(number, author, created, merged_at=None):
        return {
            "number": number,
            "title": f"PR {number}",
            "user": {"login": author},
            "created_at": created,
            "merged_at": merged_at,
            "state": "closed" if merged_at else "open",
            "head": {"ref": f"b{number}"},
            "base": {"ref": "master"},
            "html_url": f"https://github.com/owner/name/pull/{number}",
        }

    def commit(sha, login, at, message="work"):
        return {
            "sha": sha,
            "author": {"login": login},
            "commit": {"message": message, "committer": {"date": at}},
            "html_url": f"https://github.com/owner/name/commit/{sha}",
        }

    def event(name, login, at):
        return {"event": name, "actor": {"login": login}, "created_at": at}

    pulls = {
        10: pull(10, "me", inside),  # mine, opened inside the window
        11: pull(11, "sam", before, merged_at=inside),  # sam's, merged by me
        12: pull(12, "sam", before),  # sam's, I only reviewed and commented
        13: pull(13, "me", before),  # mine, but nothing I did falls inside
    }
    timelines = {
        10: [event("renamed", "me", inside), event("renamed", "sam", inside)],
        11: [event("merged", "me", inside), event("reviewed", "me", inside)],
        12: [event("commented", "me", inside), {"event": "reviewed", "user": {"login": "me"}, "submitted_at": inside}],
        13: [event("renamed", "me", after)],
    }
    pr_commits = {
        10: [commit("a1", "me", inside, "first\n\nbody"), commit("a2", "sam", inside)],
        11: [commit("b1", "sam", inside)],
        12: [],
        13: [commit("d1", "me", before)],
    }
    calls = []

    def fake(method, url, headers, **kwargs):
        calls.append(url)
        path = url.split("?")[0]
        if path.endswith("/rest/api/2/myself"):
            return {"accountId": "acc-me"}
        if path.endswith("/rest/api/3/search/jql"):
            return {"issues": [{"key": k, "fields": {"summary": k, "status": {"name": "Done"}}} for k in changelogs]}
        if "/changelog" in path:
            return {"values": changelogs[path.split("/issue/")[1].split("/")[0]], "isLast": True}
        if path.endswith("/user"):
            return {"login": "me"}
        if path.endswith("/search/issues"):
            numbers = [10, 12, 13] if "involves" in url else [11]
            return {
                "items": [{"repository_url": "https://api.github.com/repos/owner/name", "number": n} for n in numbers]
            }
        number = (
            int(re.search(r"/(?:pulls|issues)/(\d+)", path).group(1))
            if re.search(r"/(?:pulls|issues)/\d+", path)
            else None
        )
        if path.endswith("/timeline"):
            return timelines[number]
        if path.endswith(f"/pulls/{number}/commits"):
            return pr_commits[number]
        if number:
            return pulls[number]
        if path.endswith("/repos/owner/name/commits"):
            return [commit("m1", "me", inside), commit("m2", "sam", inside)]
        raise AssertionError(url)

    monkeypatch.setattr(ticket_pr, "http_json", fake)
    ticket_pr.main(["activity", "--since", "2026-09-01", "--until", "2026-09-07", "--repo", "github:owner/name"])
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    assert [t["key"] for t in result["tickets"]] == ["ACME-1"]
    assert result["tickets"][0]["moves"] == [
        {"at": "2026-09-02T10:00:00.000+0000", "from": "Open", "to": "In Progress"}
    ]
    assert {p["pr"]: [a["event"] for a in p["actions"]] for p in result["prs"]} == {
        10: ["opened", "renamed"],
        11: ["merged"],
    }
    assert [c["sha"] for c in result["prs"][0]["commits"]] == ["a1"]
    assert result["prs"][0]["commits"][0]["message"] == "first"
    assert result["prs"][1]["state"] == "merged"
    assert [c["sha"] for c in result["commits"]] == ["m1"]
    commits_url = next(u for u in calls if "/repos/owner/name/commits?" in u)
    assert "author=me" in commits_url and "since=" in commits_url and "until=" in commits_url
    jql = next(u for u in calls if "/search/jql" in u)
    assert "currentUser" in jql


def test_search_queries_split_to_stay_under_the_cap():
    repos = [f"owner/repository-number-{n:02d}" for n in range(15)]
    queries = ticket_pr.search_queries("is:pr involves:me updated:2026-09-01..2026-09-08", repos)
    assert len(queries) > 1
    assert all(len(q) <= ticket_pr.SEARCH_QUERY_LIMIT for q in queries)
    assert all(q.startswith("is:pr involves:me") for q in queries)
    assert sorted(re.findall(r"repo:(\S+)", " ".join(queries))) == sorted(repos)


# ---------------------------------------------------------------- outgoing leak check


@pytest.fixture
def acme_context(monkeypatch):
    contexts = {
        "acme": {
            "identifiers": {"Acme Widgets", "AW", "ACM-"},
            "repos": ["acme_credentials"],
            "owned": {"acme-app", "acme_credentials"},
            "orgs": {"acmeorg"},
        }
    }
    monkeypatch.setattr(context_leak_check, "derive_contexts", lambda parent=None: contexts)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "some-branch")


def test_create_pr_refuses_another_context_in_title_or_body(acme_context, monkeypatch, capsys):
    for extra in (["--title", "port the AW report"], ["--title", "port", "--body", "as Acme Widgets does"]):
        with pytest.raises(SystemExit) as raised:
            ticket_pr.main(["--dry-run", "create-pr", "--repo", "mine/public-repo"] + extra)
        assert "context-leak: refusing to send to mine/public-repo" in str(raised.value)
        assert "[dry-run]" not in capsys.readouterr().out


def test_the_owning_context_may_name_itself(acme_context, monkeypatch, capsys):
    out = _run_cli(
        ["--dry-run", "create-pr", "--repo", "acmeorg/acme-app", "--title", "AW report"], monkeypatch, capsys
    )
    assert "[dry-run] POST https://api.github.com/repos/acmeorg/acme-app/pulls" in out
    # an undeclared repo under the context's own org belongs to it too
    out = _run_cli(
        ["--dry-run", "pr-comment", "--repo", "acmeorg/other", "--pr", "1", "--body", "AW"], monkeypatch, capsys
    )
    assert "[dry-run] POST" in out


def test_comments_reviews_and_pr_edits_are_checked(acme_context, monkeypatch):
    for argv in (
        ["pr-comment", "--repo", "mine/x", "--pr", "1", "--body", "like Acme Widgets"],
        ["pr-review", "--repo", "mine/x", "--pr", "1", "--action", "comment", "--body", "AW numbers"],
        ["update-pr", "--repo", "mine/x", "--pr", "1", "--title", "AW numbers"],
    ):
        with pytest.raises(SystemExit, match="context-leak"):
            ticket_pr.main(["--dry-run"] + argv)


def test_jira_text_is_checked_against_every_context_but_the_ticket_s_own(acme_context, monkeypatch, capsys):
    monkeypatch.setenv("JIRA_SERVER", "example.atlassian.net")
    monkeypatch.setenv("JIRA_USER", "user@example.com")
    monkeypatch.setenv("JIRA_TOKEN", "token")
    out = _run_cli(["--dry-run", "add-comment", "--key", "ACM-7", "--body", "AW sheet built"], monkeypatch, capsys)
    assert "[dry-run] POST" in out
    with pytest.raises(SystemExit, match="context-leak"):
        ticket_pr.main(["--dry-run", "add-comment", "--key", "OTHER-7", "--body", "AW sheet built"])
    with pytest.raises(SystemExit, match="context-leak"):
        ticket_pr.main(["--dry-run", "update-ticket", "--key", "OTHER-7", "--summary", "Acme Widgets sheet"])


def _members(*users):
    return [{"user": {"account_id": f"id-{i}", **u}} for i, u in enumerate(users)]


def test_bb_find_member_matches_nickname_or_display_name_exactly(monkeypatch):
    members = _members(
        {"nickname": "spark", "display_name": "Sam Park"}, {"nickname": "ajones", "display_name": "Alex Jones"}
    )
    monkeypatch.setattr(ticket_pr, "bb_paginate", lambda url, headers: iter(members))
    assert ticket_pr.bb_find_member("acme", {}, "sam park")[0]["account_id"] == "id-0"
    assert ticket_pr.bb_find_member("acme", {}, "AJONES") == (members[1]["user"], [])


def test_bb_find_member_lists_near_names_when_nothing_matches(monkeypatch):
    members = _members(
        {"nickname": "spark", "display_name": "Sam Park"},
        {"nickname": "Alex", "display_name": "Alex Jones"},
        {"nickname": "alexr", "display_name": "Alex Rivera"},
    )
    monkeypatch.setattr(ticket_pr, "bb_paginate", lambda url, headers: iter(members))
    assert ticket_pr.bb_find_member("acme", {}, "Alex Jones")[0]["account_id"] == "id-1"
    user, near = ticket_pr.bb_find_member("acme", {}, "rivera")
    assert user is None
    assert near == ["Alex Rivera (alexr)"]
    assert ticket_pr.bb_find_member("acme", {}, "nobody") == (None, [])


def test_bb_resolve_pr_by_branch_refetches_for_reviewers(monkeypatch):
    # The list endpoint omits reviewers; the PR found by branch has to be
    # fetched again by id, or a requested reviewer reads as no reviewers.
    calls = []

    def fake_http(method, url, headers, **kwargs):
        calls.append(url)
        if "?q=" in url:
            return {"values": [{"id": 4, "title": "listed"}]}
        return {"id": 4, "title": "full", "reviewers": [{"display_name": "Sam Reviewer"}]}

    monkeypatch.setattr(ticket_pr, "http_json", fake_http)
    monkeypatch.setattr(ticket_pr, "git_output", lambda *a: "ACME-1-branch")
    pull = ticket_pr.bb_resolve_pr("acme/repo", {}, None)
    assert pull["reviewers"] == [{"display_name": "Sam Reviewer"}]
    assert calls[-1].endswith("/repositories/acme/repo/pullrequests/4")
    assert ticket_pr.review_rollup_bitbucket(pull)["awaiting"] == ["Sam Reviewer"]
