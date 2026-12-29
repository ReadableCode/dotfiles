"""Unit tests for src/t3_state.py — reading T3's v2 thread projection and its project table."""

import json
import os
import sqlite3

import config_test_utils  # noqa F401
import pytest

from src import t3_state

# ---------------------------------------------------------------- helpers

SCHEMA = """
CREATE TABLE orchestration_v2_projection_threads (
  thread_id TEXT PRIMARY KEY, project_id TEXT, title TEXT, created_at TEXT, updated_at TEXT,
  archived_at TEXT, deleted_at TEXT, payload_json TEXT NOT NULL);
CREATE TABLE orchestration_v2_projection_provider_sessions (
  provider_session_id TEXT PRIMARY KEY, thread_id TEXT, provider TEXT, status TEXT, updated_at TEXT,
  payload_json TEXT);
CREATE TABLE projection_projects (
  project_id TEXT PRIMARY KEY, title TEXT NOT NULL, workspace_root TEXT NOT NULL, created_at TEXT,
  updated_at TEXT, deleted_at TEXT, archived_at TEXT);
"""


def make_db(path, threads, sessions=(), projects=()):
    """threads: (thread_id, title, deleted_at, payload); sessions: (thread_id, status);
    projects: (project_id, title, workspace_root, deleted_at)."""
    connection = sqlite3.connect(path)
    connection.executescript(SCHEMA)
    for thread_id, title, deleted, payload in threads:
        connection.execute(
            "INSERT INTO orchestration_v2_projection_threads (thread_id, title, deleted_at, payload_json)"
            " VALUES (?,?,?,?)",
            (thread_id, title, deleted, json.dumps(payload)),
        )
    for number, (thread_id, status) in enumerate(sessions):
        connection.execute(
            "INSERT INTO orchestration_v2_projection_provider_sessions (provider_session_id, thread_id, status)"
            " VALUES (?,?,?)",
            (f"session-{number}", thread_id, status),
        )
    connection.executemany(
        "INSERT INTO projection_projects (project_id, title, workspace_root, deleted_at) VALUES (?,?,?,?)",
        projects,
    )
    connection.commit()
    connection.close()
    return path


# ---------------------------------------------------------------- thread_state


@pytest.mark.parametrize(
    "deleted, settled, override, status, expected",
    [
        (None, None, None, "stopped", "unsettled"),
        (None, "2026-09-11T00:00:00Z", None, "stopped", "settled"),
        (None, None, "settled", "stopped", "settled"),
        ("2026-09-11T00:00:00Z", None, None, "stopped", "deleted"),
        (None, "2026-09-11T00:00:00Z", None, "running", "active"),
        (None, None, None, "ready", "active"),
        ("2026-09-11T00:00:00Z", None, None, "running", "active"),
        (None, "2026-09-11T00:00:00Z", "unsettled", "stopped", "unsettled"),
        (None, None, None, None, "unsettled"),
    ],
)
def test_thread_state_precedence(deleted, settled, override, status, expected):
    """A live session outranks everything; a re-opened thread beats its own stale settled_at."""
    assert t3_state.thread_state(deleted, settled, override, status) == expected


# ---------------------------------------------------------------- thread_states


def test_thread_states_reads_the_v2_projection(tmp_path):
    db = make_db(
        str(tmp_path / "statev2.sqlite"),
        [("abcdef1234", "a title", None, {"worktreePath": str(tmp_path / "wt"), "branch": "t3code/x"})],
        sessions=[("abcdef1234", "stopped")],
    )
    states = t3_state.thread_states(db)
    entry = states[os.path.realpath(str(tmp_path / "wt"))]
    assert entry == {"thread": "abcdef12", "title": "a title", "branch": "t3code/x", "state": "unsettled"}


def test_thread_states_reads_settled_from_the_payload(tmp_path):
    db = make_db(
        str(tmp_path / "statev2.sqlite"),
        [("a", "done", None, {"worktreePath": str(tmp_path / "wt"), "settledAt": "2026-10-16T00:00:00Z"})],
    )
    assert t3_state.thread_states(db)[os.path.realpath(str(tmp_path / "wt"))]["state"] == "settled"


def test_thread_states_is_none_without_a_database(tmp_path):
    """No T3 on this machine means no verdicts at all, which is what makes everything `unknown`."""
    assert t3_state.thread_states(str(tmp_path / "nope.sqlite")) is None


def test_thread_states_ignores_threads_with_no_worktree(tmp_path):
    db = make_db(str(tmp_path / "statev2.sqlite"), [("a", "no worktree", None, {"worktreePath": None})])
    assert t3_state.thread_states(db) == {}


def test_a_thread_with_any_live_session_is_active(tmp_path):
    """Several sessions per thread: one running is enough, whatever order the join returns them in."""
    db = make_db(
        str(tmp_path / "statev2.sqlite"),
        [("a", "busy", None, {"worktreePath": str(tmp_path / "wt"), "settledAt": "2026-10-16T00:00:00Z"})],
        sessions=[("a", "running"), ("a", "stopped")],
    )
    assert t3_state.thread_states(db)[os.path.realpath(str(tmp_path / "wt"))]["state"] == "active"


# ---------------------------------------------------------------- projects_at


def project_db(tmp_path, projects):
    return make_db(str(tmp_path / "statev2.sqlite"), [], projects=projects)


def test_projects_at_finds_the_project_by_its_workspace_root(tmp_path):
    repo = tmp_path / "dotfiles"
    repo.mkdir()
    db = project_db(tmp_path, [("p-1", "acme/dotfiles", str(repo), None), ("p-2", "acme/other", "/nowhere", None)])
    assert t3_state.projects_at(str(repo), db) == [
        {"id": "p-1", "title": "acme/dotfiles", "workspace_root": str(repo), "archived": False}
    ]


def test_projects_at_follows_a_link_to_the_checkout(tmp_path):
    """The folder is compared by its real path, as the worktree lookup is."""
    repo = tmp_path / "dotfiles"
    repo.mkdir()
    (tmp_path / "link").symlink_to(repo)
    db = project_db(tmp_path, [("p-1", "acme/dotfiles", str(repo), None)])
    assert [project["id"] for project in t3_state.projects_at(str(tmp_path / "link"), db)] == ["p-1"]


def test_projects_at_skips_a_deleted_project(tmp_path):
    """A project removed and added again leaves its old row behind; only the live one is the answer."""
    repo = tmp_path / "dotfiles"
    repo.mkdir()
    db = project_db(
        tmp_path,
        [("old", "acme/dotfiles", str(repo), "2026-12-01T00:00:00Z"), ("new", "acme/dotfiles", str(repo), None)],
    )
    assert [project["id"] for project in t3_state.projects_at(str(repo), db)] == ["new"]


def test_a_folder_inside_a_project_is_not_that_project(tmp_path):
    repo = tmp_path / "dotfiles"
    (repo / "src").mkdir(parents=True)
    db = project_db(tmp_path, [("p-1", "acme/dotfiles", str(repo), None)])
    assert t3_state.projects_at(str(repo / "src"), db) == []


def test_projects_at_is_none_without_a_database(tmp_path):
    assert t3_state.projects_at(str(tmp_path), str(tmp_path / "nope.sqlite")) is None


# ---------------------------------------------------------------- main


def test_main_prints_the_project_as_one_line(tmp_path, capsys):
    repo = tmp_path / "dotfiles"
    repo.mkdir()
    db = project_db(tmp_path, [("p-1", "acme/dotfiles", str(repo), None)])
    assert t3_state.main([str(repo), "--state", db]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert len(printed) == 1
    assert json.loads(printed[0])["id"] == "p-1"


def test_main_says_so_and_fails_when_the_folder_is_no_project(tmp_path, capsys):
    db = project_db(tmp_path, [])
    assert t3_state.main([str(tmp_path), "--state", db]) == 1
    assert "no T3 project has" in capsys.readouterr().out


def test_main_says_so_and_fails_without_a_database(tmp_path, capsys):
    assert t3_state.main([str(tmp_path), "--state", str(tmp_path / "nope.sqlite")]) == 1
    assert "no T3 state database" in capsys.readouterr().out
