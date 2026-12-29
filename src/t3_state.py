#!/usr/bin/env python3
"""Read T3 Code's own state: which thread owns a worktree and whether it is finished, and which
project a folder is.

The one reader of ``~/.t3/userdata/statev2.sqlite`` for every tool that acts on T3 threads
(``sweep_worktrees.py``: which worktrees are leftovers; ``/spawn_thread_worker``: the project a new
thread starts in). The database is T3's private schema, so every query against it lives here and
nowhere else.

T3 moved its state from ``state.sqlite`` to ``statev2.sqlite`` on 2026-10-16 (server 0.1.0). The
old file stays on disk, frozen at the migration, and the ``projection_threads`` /
``projection_thread_sessions`` tables inside the new one are the import of it, not updated since.
The live projection is ``orchestration_v2_projection_threads`` (settled, deleted and worktree
fields in ``payload_json``) joined to ``orchestration_v2_projection_provider_sessions`` for
whether a session is running right now. Projects did not move: ``projection_projects`` is still
the table the server writes (``ProjectStore.ts``, checked at v0.1.17 and at the 0.1.18 nightlies).

Run with a folder it prints the project whose workspace root that folder is, as one short line.
``t3_project_list`` answers the same question with every project on the machine, about 35,000
characters, because it has no filter.

Every connection is read-only through a ``file:`` URI, so a running T3 is never disturbed.
Stdlib-only (``sqlite3`` included), like its callers: a bare ``python3`` runs it before any venv
exists.
"""

import argparse
import json
import os
import sqlite3
import sys

STATE_DB = os.path.expanduser("~/.t3/userdata/statev2.sqlite")
# Session statuses that mean a thread is live in its worktree right now.
LIVE_SESSION = {"running", "ready"}

THREADS_QUERY = """
SELECT t.thread_id, t.title, t.deleted_at,
       json_extract(t.payload_json, '$.worktreePath'),
       json_extract(t.payload_json, '$.branch'),
       json_extract(t.payload_json, '$.settledAt'),
       json_extract(t.payload_json, '$.settledOverride'),
       s.status
FROM orchestration_v2_projection_threads t
LEFT JOIN orchestration_v2_projection_provider_sessions s ON s.thread_id = t.thread_id
"""

PROJECTS_QUERY = """
SELECT project_id, title, workspace_root, archived_at
FROM projection_projects
WHERE deleted_at IS NULL
"""


def connect(db_path=STATE_DB):
    """A read-only connection, or None when there is no database on this machine."""
    if not os.path.isfile(db_path):
        return None
    uri = "file:" + db_path.replace("?", "%3f").replace("#", "%23") + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=5)


def thread_state(deleted_at, settled_at, override, status):
    """One thread's verdict, most binding first: live session, then deleted, then settled."""
    if status in LIVE_SESSION:
        return "active"
    if deleted_at:
        return "deleted"
    if override == "unsettled":
        return "unsettled"
    if settled_at or override == "settled":
        return "settled"
    return "unsettled"


def _threads(connection, where="", params=()):
    """thread_id -> {title, worktree, branch, state}; a thread with several sessions is active if any is."""
    threads = {}
    for thread_id, title, deleted_at, worktree, branch, settled_at, override, status in connection.execute(
        THREADS_QUERY + where, params
    ):
        state = thread_state(deleted_at, settled_at, override, status)
        if threads.get(thread_id, {}).get("state") == "active":
            continue
        threads[thread_id] = {"title": title or "", "worktree": worktree, "branch": branch or "", "state": state}
    return threads


def thread_states(db_path=STATE_DB):
    """Map realpath(worktree) -> {thread, title, branch, state} for every thread with a worktree.

    Returns None when there is no database on this machine, which is what makes every worktree
    `unknown` to the sweep.
    """
    connection = connect(db_path)
    if connection is None:
        return None
    try:
        threads = _threads(connection, "WHERE json_extract(t.payload_json, '$.worktreePath') IS NOT NULL")
    finally:
        connection.close()
    return {
        os.path.realpath(entry["worktree"]): {
            "thread": thread_id[:8],
            "title": entry["title"],
            "branch": entry["branch"],
            "state": entry["state"],
        }
        for thread_id, entry in threads.items()
    }


def projects_at(folder, db_path=STATE_DB):
    """The T3 projects whose workspace root is this folder: [{id, title, workspace_root, archived}].

    One entry is the normal answer, and an empty list means the folder is not a project (a folder
    inside a project is not that project). Returns None when there is no database on this machine.
    """
    connection = connect(db_path)
    if connection is None:
        return None
    try:
        rows = connection.execute(PROJECTS_QUERY).fetchall()
    finally:
        connection.close()
    wanted = os.path.realpath(folder)
    return [
        {"id": project_id, "title": title or "", "workspace_root": root, "archived": bool(archived_at)}
        for project_id, title, root, archived_at in rows
        if root and os.path.realpath(root) == wanted
    ]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print the T3 project whose workspace root is a folder.")
    parser.add_argument("folder", nargs="?", default=".", help="a repo's main checkout (default: this folder)")
    parser.add_argument("--state", default=STATE_DB, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    folder = os.path.realpath(args.folder)
    projects = projects_at(folder, args.state)
    if projects is None:
        print(f"no T3 state database at {args.state}")
        return 1
    if not projects:
        print(f"no T3 project has {folder} as its workspace root")
        return 1
    for project in projects:
        print(json.dumps(project))
    return 0


if __name__ == "__main__":
    sys.exit(main())
