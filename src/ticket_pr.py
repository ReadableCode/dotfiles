#!/usr/bin/env python3
"""Ticket + PR workflow harness shared by company repos.

Stdlib-only on purpose: callable from any repo with a bare ``python3``, no venv or
installed CLIs required. Credentials come from the calling repo's env file:

    python3 ~/GitHub/dotfiles/src/ticket_pr.py --env-file .env create-ticket \
        --project ACME --type Task --summary "Do the thing"

Subcommands: create-ticket, get-ticket, search-tickets, add-comment,
transition-ticket, update-ticket, rank-tickets, create-pr, update-pr, pr-comment, pr-status, rerun-job, job-log,
dispatch-workflow, workflow-runs, update-branch, request-review, merge-pr, review-queue, pr-diff, pr-review,
dismiss-review, delete-branch, delete-branch-on-merge, create-repo, archive-repo, repo-visibility, repo-description,
activity. get-ticket returns everything on the ticket in one call (fields, description, every
comment, every attachment downloaded to disk), so a caller
never has to go to the Jira API on its own; search-tickets runs a JQL query
and lists the hits so "is this already ticketed?" is answered here too;
add-comment is the way to keep a ticket up to date and transition-ticket
moves it between statuses by the name Jira shows on the button.
review-queue, pr-diff and pr-review are the reviewer's side: which open PRs
across a set of repos (plus any review request across a GitHub org) wait on
this account, one PR's metadata with its diff on
disk and every comment on it (the same shape from GitHub and Bitbucket), and
the approve / request-changes / comment call; dismiss-review withdraws this
account's own standing approval or change request; pr-comment posts a plain comment
on either provider. activity is this account's own work in a date window: the
Jira status moves it made, the PRs it opened, pushed to, edited or merged on
either provider, and its commits on each repo's default branch. Every subcommand honors
the global ``--dry-run``
flag, which prints the HTTP request(s) it would make and returns canned
identifiers instead of touching the network - use it to exercise calling
workflows without creating real tickets/PRs.

Every write that carries text (create-pr, update-pr, pr-comment, pr-review, dismiss-review,
create-ticket, update-ticket, add-comment) first runs it through the sibling
context_leak_check rules for its target and refuses on a hit, since text sent
through an API never meets a git hook.

Env keys used (values win in the order: real environment, then --env-file files):

    Jira:   JIRA_SERVER (host or URL), JIRA_USER (email), JIRA_TOKEN,
            JIRA_PROJECT (optional default for --project)
    GitHub: GITHUB_TOKEN_ENV naming the var that holds the PAT (e.g.
            GITHUB_TOKEN_ENV=GH_PAT_ACME - the per-account convention the
            credentials repos use, so each context's env file pins its own
            account and two accounts can never be confused), or a direct
            GITHUB_TOKEN / GH_TOKEN. No gh CLI fallback: gh has ONE active
            account, so falling back from a client repo could silently act
            as the wrong one.
    Bitbucket Cloud: BITBUCKET_USER (Atlassian account email) plus
            BITBUCKET_TOKEN_ENV naming the var holding the API token
            (same indirection convention as GitHub), or a direct
            BITBUCKET_TOKEN. Auth is Basic email:token.

The PR provider (GitHub vs Bitbucket Cloud) is detected from the origin
remote's host, so the same subcommands work in any checkout. A "bitbucket:" or
"github:" prefix on --repo pins the provider regardless of the checkout (e.g.
--repo bitbucket:workspace/slug); an unprefixed --repo with no usable origin
remote is assumed to be GitHub.

The last line of stdout for each subcommand is a single JSON object so calling
agents/scripts can parse results without scraping prose.
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

GITHUB_API = "https://api.github.com"
GITHUB_GRAPHQL = "https://api.github.com/graphql"
BITBUCKET_API = "https://api.bitbucket.org/2.0"
CHECKS_PER_PAGE = 100
CHECKS_GRACE_POLL_SECONDS = 10  # pr-status --wait, while a head commit has no check yet
CHECKS_WAIT_TIMEOUT_SECONDS = 3600  # pr-status --wait
REVIEW_WAIT_TIMEOUT_SECONDS = 6600  # pr-status --until-reviewed: ends inside a background shell's two hours


# ---------------------------------------------------------------- env files


def parse_env_file(path):
    """Parse a simple KEY=VALUE dotenv file (comments, blanks, export, quotes)."""
    env = {}
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export ") :]
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "'\"":
                val = val[1:-1]
            if key:
                env[key] = val
    return env


def load_env_files(paths):
    """Load env files into os.environ without overriding already-set variables."""
    for path in paths:
        if not os.path.isfile(path):
            raise SystemExit(f"env file not found: {path}")
        for key, val in parse_env_file(path).items():
            os.environ.setdefault(key, val)


def require_env(*names):
    values = [os.environ.get(name, "") for name in names]
    missing = [name for name, val in zip(names, values) if not val]
    if missing:
        raise SystemExit(
            f"missing required env var(s): {', '.join(missing)} (set them in the environment or pass --env-file)"
        )
    return values if len(values) > 1 else values[0]


# ---------------------------------------------------------------- http core


def http_json(method, url, headers, payload=None, dry_run=False, timeout=60, tolerate=()):
    """
    One JSON round-trip. In dry-run mode, print the request and return None.
    HTTP status codes listed in ``tolerate`` return None instead of exiting
    (for endpoints a token may legitimately be unable to reach).
    """
    if dry_run:
        print(f"[dry-run] {method} {url}")
        if payload is not None:
            print("  " + json.dumps(payload, indent=2).replace("\n", "\n  "))
        return None
    body = json.dumps(payload).encode() if payload is not None else None
    # No content type on a bodiless call: Bitbucket 400s an empty POST (approve,
    # request-changes) that claims to carry JSON.
    all_headers = {"Content-Type": "application/json", **headers} if body is not None else dict(headers)
    request = urllib.request.Request(url, data=body, method=method, headers=all_headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as err:
        if err.code in tolerate:
            return None
        detail = err.read().decode(errors="replace")[:2000]
        raise SystemExit(f"{method} {url} failed: HTTP {err.code}\n{detail}")
    except urllib.error.URLError as err:
        raise SystemExit(f"{method} {url} failed: {err.reason}")
    return json.loads(raw) if raw.strip() else {}


def http_bytes(url, headers, timeout=120, tolerate=()):
    """
    Raw GET for a file (an attachment); Jira redirects to its file store.
    HTTP status codes listed in ``tolerate`` return None instead of exiting.
    """
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as err:
        if err.code in tolerate:
            return None
        raise SystemExit(f"GET {url} failed: HTTP {err.code}")
    except urllib.error.URLError as err:
        raise SystemExit(f"GET {url} failed: {err.reason}")


def body_text(args):
    """The --body-file contents when given, else the --body text."""
    if args.body_file:
        with open(args.body_file, encoding="utf-8") as handle:
            return handle.read()
    return args.body or ""


def leak_checker():
    """The sibling context_leak_check module (stdlib-only too), imported on first use."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import context_leak_check

    return context_leak_check


def refuse_leaks(fields, repo=None, ticket=None):
    """
    Refuse to send text that names another context. A PR title, review or
    ticket comment goes straight to an API, so no git hook ever sees it - and
    a squash merge turns the PR title into a commit on the default branch.
    Same rules as a commit in the target repo (context_leak_check derives
    them from the sibling credentials repos); runs under --dry-run too.
    """
    hits = leak_checker().outgoing_hits(
        {label: text for label, text in fields.items() if text}, repo=repo, ticket=ticket
    )
    if hits:
        for label, line_no, context, ident, text in hits:
            print(f"{label}:{line_no}: [{context}] {ident!r}: {text}", file=sys.stderr)
        target = repo or ticket
        raise SystemExit(f"context-leak: refusing to send to {target} - {leak_checker().reason(hits)}")


def emit(human, result):
    """Print a human-readable line, then the machine-readable JSON result last."""
    print(human)
    print(json.dumps(result))


# ---------------------------------------------------------------- jira


def jira_base():
    server = require_env("JIRA_SERVER")
    if not server.startswith(("http://", "https://")):
        server = "https://" + server
    return server.rstrip("/")


def jira_headers():
    user, token = require_env("JIRA_USER", "JIRA_TOKEN")
    encoded = base64.b64encode(f"{user}:{token}".encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def jira_find_user(base, headers, query):
    """Return an assignee field dict for Cloud (accountId) or Server (name)."""
    for param in ("query", "username"):  # Cloud uses query=, Server uses username=
        url = f"{base}/rest/api/2/user/search?" + urllib.parse.urlencode({param: query})
        try:
            users = http_json("GET", url, headers)
        except SystemExit:
            continue
        if users:
            user = users[0]
            if user.get("accountId"):
                return {"accountId": user["accountId"]}
            if user.get("name"):
                return {"name": user["name"]}
    return None


def cmd_create_ticket(args):
    base, headers = jira_base(), jira_headers()
    project = args.project or os.environ.get("JIRA_PROJECT", "")
    if not project:
        raise SystemExit("no Jira project: pass --project or set JIRA_PROJECT")
    refuse_leaks({"summary": args.summary, "description": args.description}, ticket=project)
    fields = {
        "project": {"key": project},
        "issuetype": {"name": args.type},
        "summary": args.summary,
        "description": args.description,
    }
    if args.label:
        fields["labels"] = args.label
    assignee = args.assignee if args.assignee is not None else os.environ.get("JIRA_USER", "")
    if assignee and assignee.lower() != "none":
        if args.dry_run:
            print(f"[dry-run] would look up assignee {assignee!r} via /rest/api/2/user/search")
        else:
            field = jira_find_user(base, headers, assignee)
            if field is None:
                print(f"WARNING: no Jira user matched {assignee!r}; leaving ticket unassigned")
            else:
                fields["assignee"] = field
    response = http_json("POST", f"{base}/rest/api/2/issue", headers, payload={"fields": fields}, dry_run=args.dry_run)
    key = response["key"] if response else "DRY-0"
    url = f"{base}/browse/{key}"
    emit(f"Created {key}: {url}", {"key": key, "url": url})


JIRA_TICKET_FIELDS = (
    "summary,status,issuetype,priority,assignee,reporter,labels,created,updated,parent,description,attachment"
)


def cmd_get_ticket(args):
    """
    Everything on the ticket in one call: the fields, the description, every
    comment and every attachment (downloaded, local paths in the result).
    Comment images are issue attachments that the comment body only names, so
    the attachment list is how a caller sees what a comment shows.
    """
    base, headers = jira_base(), jira_headers()
    url = f"{base}/rest/api/2/issue/{args.key}?fields={JIRA_TICKET_FIELDS}"
    issue = http_json("GET", url, headers, dry_run=args.dry_run)
    if issue is None:  # dry run
        return
    fields = issue.get("fields", {})
    key = issue.get("key", args.key)
    directory = args.attachments_dir or os.path.join(tempfile.gettempdir(), "ticket_pr", key)
    result = {
        "key": key,
        "summary": fields.get("summary"),
        "status": (fields.get("status") or {}).get("name"),
        "type": (fields.get("issuetype") or {}).get("name"),
        "priority": (fields.get("priority") or {}).get("name"),
        "assignee": (fields.get("assignee") or {}).get("displayName"),
        "reporter": (fields.get("reporter") or {}).get("displayName"),
        "labels": fields.get("labels") or [],
        "created": fields.get("created"),
        "updated": fields.get("updated"),
        "parent": (fields.get("parent") or {}).get("key"),
        "description": fields.get("description") or "",
        "comments": jira_comments(base, headers, key),
        "attachments": jira_attachments(headers, fields.get("attachment") or [], directory),
        "url": f"{base}/browse/{key}",
    }
    saved = ""
    if result["attachments"]:
        saved = f", {len(result['attachments'])} attachments in {directory}"
    emit(
        f"{result['key']} [{result['status']}] {result['summary']} ({len(result['comments'])} comments{saved})",
        result,
    )


def jira_attachments(headers, attachments, directory):
    """Download every attachment into ``directory`` and describe each with its local path."""
    saved = []
    if attachments:
        os.makedirs(directory, exist_ok=True)
    for attachment in attachments:
        path = os.path.join(directory, attachment["filename"])
        with open(path, "wb") as handle:
            handle.write(http_bytes(attachment["content"], headers))
        saved.append(
            {
                "filename": attachment["filename"],
                "author": (attachment.get("author") or {}).get("displayName"),
                "created": attachment.get("created"),
                "mime_type": attachment.get("mimeType"),
                "size": attachment.get("size"),
                "path": path,
            }
        )
    return saved


JIRA_SEARCH_FIELDS = "summary,status,issuetype,assignee,created,updated"


def cmd_search_tickets(args):
    """
    Run a JQL query and list the matching tickets, newest first unless the
    query orders otherwise. This is the "is it already known?" call: search
    here, then read a hit in full with get-ticket. Uses the Cloud search
    endpoint that replaced /rest/api/2/search.
    """
    base, headers = jira_base(), jira_headers()
    query = urllib.parse.urlencode(
        {
            "jql": args.jql,
            "fields": JIRA_SEARCH_FIELDS,
            "maxResults": args.max_results,
        }
    )
    found = http_json("GET", f"{base}/rest/api/3/search/jql?{query}", headers, dry_run=args.dry_run)
    if found is None:  # dry run
        return
    tickets = []
    for issue in found.get("issues") or []:
        fields = issue.get("fields") or {}
        tickets.append(
            {
                "key": issue.get("key"),
                "summary": fields.get("summary"),
                "status": (fields.get("status") or {}).get("name"),
                "type": (fields.get("issuetype") or {}).get("name"),
                "assignee": (fields.get("assignee") or {}).get("displayName"),
                "created": fields.get("created"),
                "updated": fields.get("updated"),
                "url": f"{base}/browse/{issue.get('key')}",
            }
        )
    lines = [f"{len(tickets)} ticket(s) for: {args.jql}"]
    lines += [f"  {t['key']} [{t['status']}] {t['summary']}" for t in tickets]
    emit("\n".join(lines), {"jql": args.jql, "tickets": tickets})


def cmd_transition_ticket(args):
    """
    Move a ticket to another status. ``--to`` is matched case-insensitively
    against the transitions Jira offers from the current status, by the
    transition's name or by the status it leads to. Without ``--to`` the
    offered transitions are listed, each with the fields its screen requires
    and their allowed values (a resolving transition usually wants
    ``--resolution``), and nothing changes.
    """
    base, headers = jira_base(), jira_headers()
    url = f"{base}/rest/api/2/issue/{args.key}/transitions"
    offered = http_json("GET", f"{url}?expand=transitions.fields", headers, dry_run=args.dry_run) or {}
    transitions = []
    for t in offered.get("transitions") or []:
        required = {}
        for field_id, field in (t.get("fields") or {}).items():
            if field.get("required"):
                required[field_id] = [v.get("name") or v.get("value") for v in field.get("allowedValues") or []]
        transitions.append(
            {
                "id": t["id"],
                "name": t["name"],
                "to": (t.get("to") or {}).get("name"),
                "required": required,
            }
        )
    names = ", ".join(t["name"] for t in transitions)
    if not args.to:
        lines = [f"{args.key} can move via: {names or '(none offered)'}"]
        for t in transitions:
            for field_id, values in t["required"].items():
                lines.append(f"  {t['name']} needs {field_id}: {', '.join(v for v in values if v)}")
        emit("\n".join(lines), {"key": args.key, "transitions": transitions})
        return
    wanted = args.to.strip().lower()
    # A workflow can offer two transitions with one name that land in different
    # statuses, so a target-status match wins and an ambiguous match is refused
    # rather than resolved by Jira's list order.
    by_status = [t for t in transitions if (t["to"] or "").lower() == wanted]
    candidates = by_status or [t for t in transitions if t["name"].lower() == wanted]
    if len(candidates) > 1:
        options = "; ".join(f"{t['id']} {t['name']} -> {t['to']}" for t in candidates)
        raise SystemExit(
            f"{args.key}: {args.to!r} matches more than one transition ({options}); pass the target status instead"
        )
    match = candidates[0] if candidates else None
    if match is None and not args.dry_run:
        raise SystemExit(f"{args.key} offers no transition to {args.to!r}; offered: {names}")
    transition_id = match["id"] if match else "DRY"
    payload = {"transition": {"id": transition_id}}
    if args.resolution:
        payload["fields"] = {"resolution": {"name": args.resolution}}
    http_json("POST", url, headers, payload=payload, dry_run=args.dry_run)
    landed = (match or {}).get("to") or (match or {}).get("name") or args.to
    emit(
        f"{args.key} -> {landed}",
        {
            "key": args.key,
            "status": landed,
            "transition": (match or {}).get("name") or args.to,
            "url": f"{base}/browse/{args.key}",
        },
    )


def cmd_add_comment(args):
    """Post a comment (Jira wiki markup) so the ticket stays current from the thread."""
    base, headers = jira_base(), jira_headers()
    body = body_text(args)
    if not body.strip():
        raise SystemExit("empty comment: pass --body or --body-file")
    refuse_leaks({"comment": body}, ticket=args.key)
    response = http_json(
        "POST", f"{base}/rest/api/2/issue/{args.key}/comment", headers, payload={"body": body}, dry_run=args.dry_run
    )
    comment_id = response["id"] if response else "0"
    url = f"{base}/browse/{args.key}?focusedCommentId={comment_id}"
    emit(f"Commented on {args.key}: {url}", {"key": args.key, "id": comment_id, "url": url})


def cmd_update_ticket(args):
    """Rename a ticket: set its summary, leaving every other field as it is."""
    base, headers = jira_base(), jira_headers()
    summary = args.summary.strip()
    if not summary:
        raise SystemExit("empty summary: pass --summary")
    refuse_leaks({"summary": summary}, ticket=args.key)
    http_json(
        "PUT",
        f"{base}/rest/api/2/issue/{args.key}",
        headers,
        payload={"fields": {"summary": summary}},
        dry_run=args.dry_run,
    )
    url = f"{base}/browse/{args.key}"
    emit(f"{args.key} renamed: {summary}", {"key": args.key, "summary": summary, "url": url})


def cmd_rank_tickets(args):
    """
    Put tickets in the given order on the board: each key is ranked directly
    after the one before it, so the list ends up contiguous, starting where the
    first key already sits. Tickets not named keep their order among themselves.
    """
    base, headers = jira_base(), jira_headers()
    keys = args.keys
    if len(keys) < 2:
        raise SystemExit("rank-tickets needs at least two keys")
    if len(set(keys)) != len(keys):
        raise SystemExit("rank-tickets: a key is listed twice")
    for before, key in zip(keys, keys[1:]):
        http_json(
            "PUT",
            f"{base}/rest/agile/1.0/issue/rank",
            headers,
            payload={"issues": [key], "rankAfterIssue": before},
            dry_run=args.dry_run,
        )
    emit(f"Ranked {len(keys)} tickets: {' > '.join(keys)}", {"keys": keys})


def jira_comments(base, headers, key, page_size=100):
    """
    Every comment on the issue, oldest first. The comment endpoint is paged
    (Jira caps a page well below "all of them" on busy tickets), so walk
    startAt until total is reached rather than trusting one response.
    """
    comments, start = [], 0
    while True:
        query = urllib.parse.urlencode({"startAt": start, "maxResults": page_size})
        page = http_json("GET", f"{base}/rest/api/2/issue/{key}/comment?{query}", headers)
        batch = page.get("comments", [])
        for comment in batch:
            comments.append(
                {
                    "author": (comment.get("author") or {}).get("displayName"),
                    "created": comment.get("created"),
                    "body": comment.get("body") or "",
                }
            )
        start += len(batch)
        if not batch or start >= page.get("total", 0):
            return comments


# ---------------------------------------------------------------- github


def github_token():
    """
    The PAT for THIS repo's GitHub account. GITHUB_TOKEN_ENV (set in the
    calling repo's env file) names the variable holding the token, so each
    client env file pins its own account's PAT by name; GITHUB_TOKEN/GH_TOKEN
    still work directly. Deliberately no ``gh auth token`` fallback - gh has
    one active account, and a silent fallback from a client repo could create
    PRs or request reviews as the wrong identity.
    """
    indirect = os.environ.get("GITHUB_TOKEN_ENV", "")
    if indirect:
        token = os.environ.get(indirect, "")
        if not token:
            raise SystemExit(f"GITHUB_TOKEN_ENV names {indirect!r}, which is empty or unset")
        return token
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        token = os.environ.get(var, "")
        if token:
            return token
    raise SystemExit(
        "no GitHub token: set GITHUB_TOKEN_ENV=<var naming the PAT> (or GITHUB_TOKEN directly) in the env file"
    )


def github_headers():
    return {
        "Authorization": f"Bearer {github_token()}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def git_output(*cmd):
    proc = subprocess.run(["git", *cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"git {' '.join(cmd)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def resolve_repo(explicit):
    """owner/name from --repo, else from the current directory's origin remote."""
    if explicit:
        return explicit.partition(":")[2] if explicit.startswith(("bitbucket:", "github:")) else explicit
    url = git_output("remote", "get-url", "origin")
    match = re.search(r"(?:github\.com|bitbucket\.org)[:/](.+?)(?:\.git)?/?$", url)
    if not match:
        raise SystemExit(f"cannot parse owner/repo from origin remote: {url}")
    return match.group(1)


def resolve_provider(explicit):
    """'github' or 'bitbucket', from --repo's prefix else the origin remote host."""
    if explicit and explicit.startswith("bitbucket:"):
        return "bitbucket"
    if explicit and explicit.startswith("github:"):
        return "github"
    try:
        url = git_output("remote", "get-url", "origin")
    except SystemExit:
        return "github"
    return "bitbucket" if "bitbucket.org" in url else "github"


def resolve_pr(repo, headers, number):
    """Fetch the PR by number, or find the open PR for the current branch."""
    if number:
        return http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls/{number}", headers)
    branch = git_output("rev-parse", "--abbrev-ref", "HEAD")
    owner = repo.split("/")[0]
    query = urllib.parse.urlencode({"head": f"{owner}:{branch}", "state": "open"})
    pulls = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls?{query}", headers)
    if not pulls:
        raise SystemExit(f"no open PR found for branch {branch!r} in {repo}")
    return pulls[0]


def github_paginate(url, headers):
    """Yield every item from a GitHub list endpoint (``url`` without a query), 100 per page."""
    page = 1
    while True:
        batch = http_json("GET", f"{url}?per_page=100&page={page}", headers)
        yield from batch
        if len(batch) < 100:
            return
        page += 1


# ---------------------------------------------------------------- bitbucket


def bitbucket_token():
    """
    The API token for THIS repo's Bitbucket workspace. Same indirection
    convention as GitHub: BITBUCKET_TOKEN_ENV (set in the calling repo's env
    file) names the variable holding the token so each context's env file pins
    its own account; BITBUCKET_TOKEN still works directly.
    """
    indirect = os.environ.get("BITBUCKET_TOKEN_ENV", "")
    if indirect:
        token = os.environ.get(indirect, "")
        if not token:
            raise SystemExit(f"BITBUCKET_TOKEN_ENV names {indirect!r}, which is empty or unset")
        return token
    token = os.environ.get("BITBUCKET_TOKEN", "")
    if token:
        return token
    raise SystemExit(
        "no Bitbucket token: set BITBUCKET_TOKEN_ENV=<var naming the API token> "
        "(or BITBUCKET_TOKEN directly) in the env file"
    )


def bitbucket_headers():
    user = require_env("BITBUCKET_USER")
    encoded = base64.b64encode(f"{user}:{bitbucket_token()}".encode()).decode()
    return {"Authorization": f"Basic {encoded}"}


def bb_paginate(url, headers):
    """Yield every item from a Bitbucket paged collection (follows .next)."""
    while url:
        data = http_json("GET", url, headers)
        yield from data.get("values", [])
        url = data.get("next")


def bb_resolve_pr(repo, headers, number):
    """Fetch the Bitbucket PR by id, or find the open PR for the current branch.

    The list endpoint leaves reviewers and participants out of each PR, so a
    PR found by branch is fetched again by id to get the whole record.
    """
    base_url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests"
    if not number:
        branch = git_output("rev-parse", "--abbrev-ref", "HEAD")
        query = urllib.parse.urlencode({"q": f'source.branch.name = "{branch}" AND state = "OPEN"'})
        pulls = list(bb_paginate(f"{base_url}?{query}", headers))
        if not pulls:
            raise SystemExit(f"no open PR found for branch {branch!r} in {repo}")
        number = pulls[0]["id"]
    return http_json("GET", f"{base_url}/{number}", headers)


def bb_pr_url(pull, repo):
    return (pull.get("links", {}).get("html", {}) or {}).get(
        "href", f"https://bitbucket.org/{repo}/pull-requests/{pull.get('id', 0)}"
    )


def bb_post_comment(repo, number, body, headers, dry_run=False):
    """POST one PR comment (Bitbucket wants the text under content.raw); None on a dry run."""
    return http_json(
        "POST",
        f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}/comments",
        headers,
        payload={"content": {"raw": body}},
        dry_run=dry_run,
    )


def bucket_bitbucket_status(status):
    state = (status.get("state") or "").upper()
    if state == "SUCCESSFUL":
        return "pass"
    if state == "INPROGRESS":
        return "pending"
    if state == "STOPPED":
        return "skip"
    return "fail"  # FAILED / ERROR


def cmd_create_pr(args):
    repo = resolve_repo(args.repo)
    head = args.head or git_output("rev-parse", "--abbrev-ref", "HEAD")
    body = body_text(args)
    refuse_leaks({"title": args.title, "body": body}, repo=repo)

    if resolve_provider(args.repo) == "bitbucket":
        if args.label:
            print("WARNING: --label is ignored on Bitbucket (PRs have no label API)", file=sys.stderr)
        headers = bitbucket_headers()
        base = args.base
        if not base:
            if args.dry_run:
                base = "<default-branch>"
            else:
                base = http_json("GET", f"{BITBUCKET_API}/repositories/{repo}", headers)["mainbranch"]["name"]
        payload = {
            "title": args.title,
            "description": body,
            "source": {"branch": {"name": head}},
            "destination": {"branch": {"name": base}},
            "draft": args.draft,
        }
        response = http_json(
            "POST", f"{BITBUCKET_API}/repositories/{repo}/pullrequests", headers, payload=payload, dry_run=args.dry_run
        )
        number = response["id"] if response else 0
        url = bb_pr_url(response or {}, repo)
        emit(
            f"Created {'draft ' if args.draft else ''}PR #{number}: {url}",
            {"number": number, "url": url, "draft": args.draft},
        )
        return

    headers = github_headers()
    base = args.base
    if not base:
        if args.dry_run:
            base = "<default-branch>"
        else:
            base = http_json("GET", f"{GITHUB_API}/repos/{repo}", headers)["default_branch"]
    payload = {"title": args.title, "head": head, "base": base, "body": body, "draft": args.draft}
    response = http_json("POST", f"{GITHUB_API}/repos/{repo}/pulls", headers, payload=payload, dry_run=args.dry_run)
    number = response["number"] if response else 0
    url = response["html_url"] if response else f"https://github.com/{repo}/pull/0"
    if args.label:
        # Labels live on the issues endpoint; add them after the PR exists.
        http_json(
            "POST",
            f"{GITHUB_API}/repos/{repo}/issues/{number}/labels",
            headers,
            payload={"labels": args.label},
            dry_run=args.dry_run,
        )
    emit(
        f"Created {'draft ' if args.draft else ''}PR #{number}: {url}",
        {"number": number, "url": url, "labels": args.label, "draft": args.draft},
    )


def bucket_check_run(run):
    if run.get("status") != "completed":
        return "pending"
    conclusion = (run.get("conclusion") or "").lower()
    if conclusion in ("success", "neutral"):
        return "pass"
    if conclusion in ("skipped", "cancelled"):
        return "skip"
    return "fail"  # failure, timed_out, action_required, startup_failure, stale


def check_run_details(run):
    """Where a check explains itself: its details page and the output it posted.

    Apps such as SonarQube put the failed conditions in output.summary, and
    Actions jobs link their log from details_url; without these a failing
    check is a bare name.
    """
    output = run.get("output") or {}
    return {
        "details_url": run.get("details_url"),
        "title": output.get("title"),
        "summary": output.get("summary"),
    }


def check_run_annotations(run, headers):
    """The file/line findings a check run attached, e.g. each issue SonarQube decorates a PR with.

    Fetched only when output.annotations_count says there are some, so a check that posts none
    costs no request. Each finding is reduced to where it is and what it says.
    """
    output = run.get("output") or {}
    if not output.get("annotations_count") or not output.get("annotations_url"):
        return []
    return [
        {
            "path": a.get("path"),
            "line": a.get("start_line"),
            "level": a.get("annotation_level"),
            "title": a.get("title"),
            "message": a.get("message"),
        }
        for a in github_paginate(output["annotations_url"], headers)
    ]


def bucket_commit_status(status):
    state = (status.get("state") or "").lower()
    if state == "success":
        return "pass"
    if state == "pending":
        return "pending"
    return "fail"  # failure, error


def collect_check_entries(repo, sha, headers):
    """
    All checks for a commit as ([{name, bucket}], check_runs_visible).

    check_runs_visible is False when the check-runs API 403s: fine-grained
    PATs cannot be granted the Checks permission AT ALL (a GitHub limitation -
    it briefly existed and was pulled; only GitHub Apps get it), so with such
    a token only legacy commit statuses are reported and callers must surface
    that the Actions-based checks are invisible rather than implying green.
    """
    latest = {}  # name -> (started_at, bucket, details)
    page = 1
    check_runs_visible = True
    while True:
        query = urllib.parse.urlencode({"per_page": CHECKS_PER_PAGE, "page": page})
        data = http_json("GET", f"{GITHUB_API}/repos/{repo}/commits/{sha}/check-runs?{query}", headers, tolerate=(403,))
        if data is None:
            check_runs_visible = False
            break
        runs = data.get("check_runs", [])
        for run in runs:
            name = run.get("name") or "<unnamed>"
            stamp = run.get("started_at") or ""
            if name not in latest or stamp >= latest[name][0]:
                bucket = bucket_check_run(run)
                details = check_run_details(run)
                if bucket == "fail":
                    details["annotations"] = check_run_annotations(run, headers)
                latest[name] = (stamp, bucket, details)
        if len(runs) < CHECKS_PER_PAGE:
            break
        page += 1
    combined = http_json("GET", f"{GITHUB_API}/repos/{repo}/commits/{sha}/status", headers)
    for status in combined.get("statuses", []):  # already latest-per-context
        name = status.get("context") or "<unnamed>"
        latest[name] = (
            "",
            bucket_commit_status(status),
            {"details_url": status.get("target_url"), "title": status.get("description"), "summary": None},
        )
    entries = [
        {"name": name, "bucket": bucket, "details": details} for name, (_, bucket, details) in sorted(latest.items())
    ]
    return entries, check_runs_visible


def rollup(entries, ignore_substrings):
    """Pure rollup of [{name, bucket}] into a green/failed/pending report.

    A commit no real check has reported on is ``no_checks``, never green: a
    push registers its checks a few seconds later, so nothing yet is no result.
    """
    ignored, failed, failed_details, pending = [], [], [], []
    passed = skipped = 0
    for entry in entries:
        name, bucket = entry["name"], entry["bucket"]
        if any(sub.lower() in name.lower() for sub in ignore_substrings):
            ignored.append({"name": name, "bucket": bucket})
        elif bucket == "fail":
            failed.append(name)
            failed_details.append({"name": name, **(entry.get("details") or {})})
        elif bucket == "pending":
            pending.append(name)
        elif bucket == "pass":
            passed += 1
        else:
            skipped += 1
    no_checks = not (failed or pending or passed or skipped)
    return {
        "failed": failed,
        "failed_details": failed_details,
        "pending": pending,
        "passed": passed,
        "skipped": skipped,
        "ignored": ignored,
        "no_checks": no_checks,
        "green": not failed and not pending and not no_checks,
    }


def review_rollup_bitbucket(pull):
    """
    A Bitbucket PR's review state from its own payload: lifecycle state, draft
    flag and one vote per reviewer. Bitbucket lists reviewers with no vote in
    ``reviewers`` and everyone who acted in ``participants`` (role REVIEWER,
    state approved / changes_requested / null), so the two are merged.
    """
    votes = {(u or {}).get("display_name"): None for u in pull.get("reviewers", [])}
    for part in pull.get("participants", []):
        name = (part.get("user") or {}).get("display_name")
        if part.get("role") == "REVIEWER" or part.get("state"):
            votes[name] = part.get("state") or votes.get(name)
    return review_summary(pull.get("state") or "OPEN", bool(pull.get("draft")), votes)


def review_rollup_github(pull, reviews):
    """
    A GitHub PR's review state: lifecycle (MERGED beats CLOSED), draft flag and
    the latest real vote per login. COMMENTED never replaces a vote and a
    DISMISSED review clears one; a login still in requested_reviewers, or a
    team in requested_teams (as @org/slug), has no vote yet.
    """
    votes = {(u or {}).get("login"): None for u in pull.get("requested_reviewers", [])}
    org = pull.get("base", {}).get("repo", {}).get("owner", {}).get("login")
    votes.update({f"@{org}/{t['slug']}": None for t in pull.get("requested_teams", [])})
    for review in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        login = (review.get("user") or {}).get("login")
        state = (review.get("state") or "").upper()
        if state == "APPROVED":
            votes[login] = "approved"
        elif state == "CHANGES_REQUESTED":
            votes[login] = "changes_requested"
        elif state == "DISMISSED":
            votes[login] = None
    if pull.get("merged") or pull.get("merged_at"):
        state = "MERGED"
    else:
        state = "OPEN" if pull.get("state") == "open" else "CLOSED"
    return review_summary(state, bool(pull.get("draft")), votes)


def merge_state_github(repo, pull, headers):
    """
    Why GitHub will or will not merge a PR: its mergeable_state (clean, blocked,
    behind, dirty, unstable, draft) and whether auto-merge is queued. The list
    endpoint leaves both out, so a PR found by branch is fetched again by number.
    """
    if "mergeable_state" not in pull:
        pull = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls/{pull['number']}", headers)
    auto_merge = pull.get("auto_merge") or {}
    return {
        "mergeable_state": pull.get("mergeable_state"),
        "auto_merge": bool(auto_merge),
        "auto_merge_method": auto_merge.get("merge_method"),
        "auto_merge_by": (auto_merge.get("enabled_by") or {}).get("login"),
    }


def review_summary(state, draft, votes):
    votes = {name: vote for name, vote in votes.items() if name}
    return {
        "state": state,
        "draft": draft,
        "reviewers": votes,
        "approved_by": sorted(n for n, v in votes.items() if v == "approved"),
        "changes_requested_by": sorted(n for n, v in votes.items() if v == "changes_requested"),
        "awaiting": sorted(n for n, v in votes.items() if v is None),
        "approved": any(v == "approved" for v in votes.values()),
    }


def review_line(review):
    """One human line for the review state, printed before the checks line."""
    if review["state"] != "OPEN":
        return f"PR is {review['state']}"
    parts = []
    if review["approved_by"]:
        parts.append("approved by " + ", ".join(review["approved_by"]))
    if review["changes_requested_by"]:
        parts.append("changes requested by " + ", ".join(review["changes_requested_by"]))
    if review["awaiting"]:
        parts.append("awaiting " + ", ".join(review["awaiting"]))
    if review["draft"]:
        parts.append("still a draft")
    return "review: " + ("; ".join(parts) if parts else "no reviewers")


def pr_checks_snapshot(provider, repo, headers, number, ignore):
    """One read of a PR and its head commit's checks: (pull, sha, rollup report)."""
    if provider == "bitbucket":
        pull = bb_resolve_pr(repo, headers, number)
        sha = pull["source"]["commit"]["hash"]
        statuses = bb_paginate(f"{BITBUCKET_API}/repositories/{repo}/commit/{sha}/statuses", headers)
        entries = sorted(
            (
                {"name": s.get("key") or s.get("name") or "<unnamed>", "bucket": bucket_bitbucket_status(s)}
                for s in statuses
            ),
            key=lambda e: e["name"],
        )
        check_runs_visible = True  # one status system; nothing hidden by token type
    else:
        pull = resolve_pr(repo, headers, number)
        sha = pull["head"]["sha"]
        entries, check_runs_visible = collect_check_entries(repo, sha, headers)
    report = rollup(entries, ignore)
    report["check_runs_visible"] = check_runs_visible
    return pull, sha, report


def pr_review(provider, repo, pull, headers):
    """A PR's review state on either provider (see the review_rollup_* functions)."""
    if provider == "bitbucket":
        return review_rollup_bitbucket(pull)
    reviews = list(github_paginate(f"{GITHUB_API}/repos/{repo}/pulls/{pull['number']}/reviews", headers))
    return review_rollup_github(pull, reviews)


def review_settled(review):
    """True once a reviewer has voted or the PR is no longer open: nothing left to wait for."""
    return review["state"] != "OPEN" or review["approved"] or bool(review["changes_requested_by"])


def review_unrequested(review):
    """True while nobody has been asked: a draft notifies no one, nor does a PR with no reviewer."""
    return review["state"] == "OPEN" and (review["draft"] or not review["reviewers"])


def wait_for_pr(args, provider, repo, headers):
    """Read a PR's checks and review, polling under --wait until they settle: (pull, sha, report).

    Checks settle on a failure, or once they have registered and none is
    pending. A head commit with no check at all is polled for --checks-grace
    seconds first, since a push registers its checks a few seconds later, and
    is then reported as ``no_checks``. Each head commit gets its own grace: a
    push mid-wait starts over.

    --until-reviewed then keeps polling until a reviewer approves or requests
    changes, or the PR is merged or closed. It never waits on a PR nobody has
    been asked to review (a draft, or no reviewer requested): that ends at once
    as ``no_reviewer``. A wait that runs out says what it was still waiting on
    (``timed_out`` with ``waiting_on``).
    """
    wait = args.wait or args.until_reviewed
    timeout = args.timeout
    if timeout is None:
        timeout = REVIEW_WAIT_TIMEOUT_SECONDS if args.until_reviewed else CHECKS_WAIT_TIMEOUT_SECONDS
    deadline = time.monotonic() + timeout
    grace_sha = grace_ends = None
    while True:
        # refetched each poll: pushes move the head sha
        pull, sha, report = pr_checks_snapshot(provider, repo, headers, args.pr, args.ignore)
        if not wait or report["failed"]:
            break
        now = time.monotonic()
        if sha != grace_sha:
            grace_sha, grace_ends = sha, now + args.checks_grace
        if report["no_checks"] and now < grace_ends:
            pause, waiting_on = min(CHECKS_GRACE_POLL_SECONDS, grace_ends - now), "checks"
            waiting = f"no checks on {sha[:7]} yet, giving them {args.checks_grace}s to register"
        elif report["pending"]:
            pause, waiting_on = args.interval, "checks"
            waiting = f"waiting on {len(report['pending'])} check(s): {', '.join(report['pending'][:5])}"
        elif args.until_reviewed:
            report["review"] = pr_review(provider, repo, pull, headers)
            if review_settled(report["review"]):
                break
            if review_unrequested(report["review"]):
                report["no_reviewer"] = True
                break
            pause, waiting_on = args.interval, "review"
            waiting = f"waiting on the review ({review_line(report['review'])})"
        else:
            break
        if now >= deadline:
            report.update({"timed_out": True, "waiting_on": waiting_on, "waited_seconds": timeout})
            break
        print(f"{waiting} ...", flush=True)
        time.sleep(pause)
    if "review" not in report:
        report["review"] = pr_review(provider, repo, pull, headers)
    return pull, sha, report


def print_pr_report(report, sha):
    """The human lines of a pr-status result, ahead of its one-line summary."""
    print(review_line(report["review"]))
    if report.get("timed_out") and report["waiting_on"] == "review":
        print(
            f"TIMED OUT after {report['waited_seconds']}s with no review yet: nothing is wrong, "
            "run the same command again to keep waiting"
        )
    elif report.get("timed_out"):
        print(f"TIMED OUT after {report['waited_seconds']}s still waiting on checks")
    if report.get("no_reviewer"):
        why = "it is still a draft" if report["review"]["draft"] else "no reviewer is requested"
        print(f"NOBODY ASKED: {why}, so nobody has been asked to review this PR. Run request-review first")
    if report["no_checks"]:
        print(
            f"NO CHECKS on {sha[:7]}: none has registered on the head commit, "
            "so either nothing has started yet or this repo runs none on pull requests"
        )
    for detail in report["failed_details"]:
        print(f"FAILED {detail['name']}: {detail.get('title') or ''}")
        if detail.get("summary"):
            print(detail["summary"].strip())
        if detail.get("details_url"):
            print(f"  {detail['details_url']}")
        for note in detail.get("annotations") or []:
            print(f"  {note['path']}:{note['line']} [{note['level']}] {note['title'] or ''}: {note['message']}")
    if not report["check_runs_visible"]:
        print(
            "WARNING: check runs (GitHub Actions) are NOT visible to this token - "
            "fine-grained PATs cannot be granted the Checks permission (GitHub limitation); "
            "this report covers legacy commit statuses only"
        )


def cmd_pr_status(args):
    repo = resolve_repo(args.repo)
    provider = resolve_provider(args.repo)
    if args.dry_run:
        print(f"[dry-run] would poll checks for PR #{args.pr or '<current branch>'} in {repo}")
        emit(
            "dry run",
            {
                "failed": [],
                "pending": [],
                "passed": 0,
                "skipped": 0,
                "ignored": [],
                "no_checks": False,
                "green": True,
                "review": review_summary("OPEN", False, {}),
                "dry_run": True,
            },
        )
        return
    headers = bitbucket_headers() if provider == "bitbucket" else github_headers()
    pull, sha, report = wait_for_pr(args, provider, repo, headers)
    if provider == "bitbucket":
        report.update({"pr": pull["id"], "title": pull.get("title"), "url": bb_pr_url(pull, repo)})
    else:
        report.update({"pr": pull["number"], "title": pull.get("title"), "url": pull["html_url"]})
        report["merge"] = merge_state_github(repo, pull, headers)
    if report["failed"]:
        state = "FAILED"
    elif report["pending"]:
        state = "PENDING"
    elif report["no_checks"]:
        state = "NO CHECKS"
    else:
        state = "GREEN"
    print_pr_report(report, sha)
    emit(
        f"PR #{report['pr']} checks: {state} "
        f"(pass={report['passed']} fail={len(report['failed'])} "
        f"pending={len(report['pending'])} skip={report['skipped']} "
        f"ignored={len(report['ignored'])})",
        report,
    )


def cmd_update_branch(args):
    """
    Merge the base branch into the PR's head branch server-side, clearing
    GitHub's "This branch is out-of-date with the base branch" state.

    Server-side on purpose: the local checkout may be dirty or on another
    branch, and a local merge would need a clean tree plus a push. GitHub does
    the merge commit itself, which also means the caller never resolves
    conflicts by accident -- a conflicting update returns 422 and is reported as
    such so a human can do the merge deliberately.
    """
    repo = resolve_repo(args.repo)
    if resolve_provider(args.repo) == "bitbucket":
        raise SystemExit("update-branch is GitHub-only; Bitbucket has no equivalent endpoint")
    headers = github_headers()
    if args.dry_run:
        print(f"[dry-run] would update PR #{args.pr or '<current branch>'} in {repo} from its base")
        emit("dry run", {"updated": False, "dry_run": True})
        return
    pull = resolve_pr(repo, headers, args.pr)
    number, base = pull["number"], pull["base"]["ref"]
    # Compare base..head: "behind_by" is how many base commits the branch lacks.
    comparison = http_json("GET", f"{GITHUB_API}/repos/{repo}/compare/{base}...{pull['head']['sha']}", headers)
    behind = (comparison or {}).get("behind_by", 0)
    if not behind:
        emit(
            f"PR #{number} is already up to date with {base}",
            {"pr": number, "base": base, "behind_by": 0, "updated": False, "url": pull["html_url"]},
        )
        return
    # 422 = the merge would conflict, or the branch moved since the sha we sent.
    result = http_json(
        "PUT",
        f"{GITHUB_API}/repos/{repo}/pulls/{number}/update-branch",
        headers,
        payload={"expected_head_sha": pull["head"]["sha"]},
        tolerate=(422,),
    )
    if result is None:
        raise SystemExit(
            f"PR #{number} is {behind} commit(s) behind {base} and GitHub refused the update "
            f"(HTTP 422). Usually a merge conflict, sometimes a concurrent push. Merge {base} "
            f"into the branch by hand, resolve, and push."
        )
    emit(
        f"PR #{number} updated from {base} (was {behind} commit(s) behind) - "
        f"this pushes a merge commit, so CI will re-run",
        {
            "pr": number,
            "base": base,
            "behind_by": behind,
            "updated": True,
            "message": result.get("message"),
            "url": pull["html_url"],
        },
    )


def bb_find_member(workspace, headers, query):
    """Match a workspace member by nickname or display name (case-insensitive).

    Returns (user, near): the exact match or None, and when there is none the
    display names that contain the query, so a first name alone
    says who it could be instead of only that nobody matched.
    """
    wanted = query.lower()
    near = []
    for member in bb_paginate(f"{BITBUCKET_API}/workspaces/{workspace}/members", headers):
        user = member.get("user", {})
        nickname = user.get("nickname") or ""
        display = user.get("display_name") or ""
        if wanted in {nickname.lower(), display.lower()}:
            return user, []
        if wanted in nickname.lower() or wanted in display.lower():
            near.append(f"{display} ({nickname})" if nickname and nickname != display else display)
    return None, near


def github_mark_ready(pull, headers):
    """Take a GitHub PR out of draft. REST cannot; only the GraphQL mutation can."""
    mutation = (
        "mutation($id: ID!) { markPullRequestReadyForReview(input: {pullRequestId: $id}) { pullRequest { isDraft } } }"
    )
    result = http_json(
        "POST", GITHUB_GRAPHQL, headers, payload={"query": mutation, "variables": {"id": pull["node_id"]}}
    )
    if result.get("errors"):
        raise SystemExit(f"failed to mark PR #{pull['number']} ready for review: {result['errors']}")


def cmd_request_review(args):
    repo = resolve_repo(args.repo)
    if resolve_provider(args.repo) == "bitbucket":
        headers = bitbucket_headers()
        pull = None if args.dry_run else bb_resolve_pr(repo, headers, args.pr)
        number = pull["id"] if pull else (args.pr or 0)
        workspace = repo.split("/")[0]
        reviewers = (
            []
            if args.dry_run
            else [{"account_id": r["account_id"]} for r in pull.get("reviewers", []) if r.get("account_id")]
        )
        for name in args.reviewer:
            if args.dry_run:
                print(f"[dry-run] would look up workspace member {name!r}")
                continue
            user, near = bb_find_member(workspace, headers, name)
            if user is None or not user.get("account_id"):
                hint = f"; members whose name contains it: {', '.join(near)}" if near else ""
                raise SystemExit(f"no Bitbucket workspace member matched {name!r}{hint}")
            entry = {"account_id": user["account_id"]}
            if entry not in reviewers:
                reviewers.append(entry)
        # Requesting review means the PR is done cooking - clear the draft flag
        # in the same PUT that sets the reviewers.
        was_draft = bool(pull and pull.get("draft"))
        payload = {"title": pull["title"] if pull else "<title>", "reviewers": reviewers, "draft": False}
        http_json(
            "PUT",
            f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}",
            headers,
            payload=payload,
            dry_run=args.dry_run,
        )
        if args.dry_run:
            return
        refreshed = http_json("GET", f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}", headers)
        if refreshed.get("draft"):
            raise SystemExit(f"PR #{number} is still marked draft after the update")
        names = [r.get("display_name") or r.get("nickname") or "?" for r in refreshed.get("reviewers", [])]
        ready_note = " (marked ready for review)" if was_draft else ""
        emit(
            f"Requested review on PR #{number} from: {', '.join(names)}{ready_note}",
            {"number": number, "requested_reviewers": names, "marked_ready": was_draft},
        )
        return

    headers = github_headers()
    pull = None if args.dry_run else resolve_pr(repo, headers, args.pr)
    number = pull["number"] if pull else (args.pr or 0)
    # Requesting review means the PR is done cooking - clear the draft flag
    # first. REST cannot un-draft a PR; only the GraphQL mutation can.
    was_draft = bool(pull and pull.get("draft"))
    if args.dry_run:
        print(f"[dry-run] would mark PR #{number} ready for review if still a draft")
    elif was_draft:
        github_mark_ready(pull, headers)
    http_json(
        "POST",
        f"{GITHUB_API}/repos/{repo}/pulls/{number}/requested_reviewers",
        headers,
        payload={"reviewers": args.reviewer},
        dry_run=args.dry_run,
    )
    if args.dry_run:
        return
    refreshed = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls/{number}", headers)
    if refreshed.get("draft"):
        raise SystemExit(f"PR #{number} is still marked draft after the ready-for-review mutation")
    logins = [user["login"] for user in refreshed.get("requested_reviewers", [])]
    missing = [login for login in args.reviewer if login not in logins]
    if missing:
        raise SystemExit(f"review request did not stick for: {', '.join(missing)} (currently requested: {logins})")
    ready_note = " (marked ready for review)" if was_draft else ""
    emit(
        f"Requested review on PR #{number} from: {', '.join(logins)}{ready_note}",
        {"number": number, "requested_reviewers": logins, "marked_ready": was_draft},
    )


MERGE_METHODS = ("merge", "rebase", "squash")
MERGE_NOW_STATES = ("clean", "has_hooks")
BITBUCKET_MERGE_STRATEGIES = {"merge": "merge_commit", "rebase": "rebase_merge", "squash": "squash"}


def github_branch_blocker(repo, branch, headers):
    """Why a GitHub branch must stay, or None: the default branch, or one an open PR uses as head or base."""
    info = http_json("GET", f"{GITHUB_API}/repos/{repo}", headers)
    if branch == info["default_branch"]:
        return f"{branch} is the default branch of {repo}"
    owner = repo.split("/")[0]
    sides = (
        ("head", urllib.parse.quote(f"{owner}:{branch}", safe=":/")),
        ("base", urllib.parse.quote(branch, safe="/")),  # deleting a base branch closes the PRs into it
    )
    for side, value in sides:
        open_prs = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls?state=open&{side}={value}", headers)
        if open_prs:
            numbers = ", ".join(f"#{pr['number']}" for pr in open_prs)
            return f"{branch} is the {side} of open PR {numbers}"
    return None


def delete_merged_head_github(repo, pull, headers):
    """
    Delete a just-merged PR's head branch: (deleted, why it was kept). The
    merge has already happened, so nothing here exits; a branch that cannot go
    is reported. A fork's branch is not ours to delete.
    """
    head = pull["head"]
    branch = head.get("ref")
    if not branch or (head.get("repo") or {}).get("full_name") != repo:
        return False, "the head branch is not in this repo"
    try:
        blocker = github_branch_blocker(repo, branch, headers)
        if blocker:
            return False, blocker
        http_json("DELETE", f"{GITHUB_API}/repos/{repo}/git/refs/heads/{branch}", headers)
    except SystemExit as err:
        if "Reference does not exist" in str(err):
            return True, None  # the repo's own delete-on-merge got there first
        return False, str(err).splitlines()[0]
    return True, None


def bb_open_prs(repo, side, branch, headers):
    """Open Bitbucket PRs whose ``side`` (source or destination) is ``branch``."""
    query = urllib.parse.quote(f'state="OPEN" AND {side}.branch.name="{branch}"')
    return list(bb_paginate(f"{BITBUCKET_API}/repositories/{repo}/pullrequests?q={query}", headers))


def bitbucket_branch_blocker(repo, branch, headers):
    """Why a Bitbucket branch must stay, or None: the main branch, or one an open PR uses as source or destination."""
    info = http_json("GET", f"{BITBUCKET_API}/repositories/{repo}", headers)
    if branch == (info.get("mainbranch") or {}).get("name"):
        return f"{branch} is the main branch of {repo}"
    for side in ("source", "destination"):  # deleting a destination branch strands the PRs into it
        open_prs = bb_open_prs(repo, side, branch, headers)
        if open_prs:
            numbers = ", ".join(f"#{pr['id']}" for pr in open_prs)
            return f"{branch} is the {side} of open PR {numbers}"
    return None


def branch_outcome(branch, deleted, kept_because):
    """The branch part of a merge result, and its words for the human line."""
    fields = {"branch": branch, "branch_deleted": deleted, "branch_kept_because": kept_because}
    return fields, (f"branch {branch} deleted" if deleted else f"branch {branch} kept: {kept_because}")


def cmd_merge_pr(args):
    """
    Merge a GitHub PR, or have GitHub merge it once it is allowed to. A PR
    GitHub already calls mergeable merges at once, pinned to the head sha that
    was read so a later push cannot slip in, and its head branch is then
    deleted from the remote (``branch_deleted``; kept, with the reason, when it
    is a fork's, the default branch, or one an open PR still uses). A PR
    queued for auto-merge keeps its branch until it merges. A PR blocked on its approval or
    its required checks gets auto-merge enabled, so GitHub merges it the moment
    they land; GitHub refuses auto-merge on a PR that can already merge, hence
    the split. Any other state (a conflict, a base that must be current, a
    failing check, a draft) is reported for a human rather than worked around.
    --allow-failing-checks is that human's call: it also merges an "unstable"
    PR, one whose only fault is a failing or pending check that branch
    protection does not require. --disable-auto-merge does the one opposite
    thing: it clears a queued auto-merge so an approval no longer merges the PR
    on its own.
    """
    provider, repo = repo_spec(args.repo)
    if provider == "bitbucket":
        _merge_pr_bitbucket(args, repo)
        return
    args.method = args.method or "squash"
    if args.disable_auto_merge:
        _disable_auto_merge(args, repo)
        return
    if args.dry_run:
        print(
            f"[dry-run] would {args.method}-merge PR #{args.pr or '<current branch>'} in {repo} "
            "and delete its head branch, or enable auto-merge while it waits on approval or checks"
        )
        emit("dry run", {"merged": False, "auto_merge": False, "dry_run": True})
        return
    headers = github_headers()
    pull = resolve_pr(repo, headers, args.pr)
    number = pull["number"]
    pull_url = f"{GITHUB_API}/repos/{repo}/pulls/{number}"
    # GitHub computes mergeability in the background: a null mergeable, or an
    # "unknown" state right after a push, means not yet.
    for _ in range(10):
        if pull.get("mergeable") is not None and pull.get("mergeable_state") != "unknown":
            break
        time.sleep(3)
        pull = http_json("GET", pull_url, headers)
    state = pull.get("mergeable_state")
    result = {"pr": number, "mergeable_state": state, "url": pull["html_url"]}
    if state in MERGE_NOW_STATES or (state == "unstable" and args.allow_failing_checks):
        merged = http_json(
            "PUT", f"{pull_url}/merge", headers, payload={"merge_method": args.method, "sha": pull["head"]["sha"]}
        )
        deleted, kept_because = delete_merged_head_github(repo, pull, headers)
        branch, words = branch_outcome(pull["head"].get("ref"), deleted, kept_because)
        emit(
            f"PR #{number} merged ({args.method}): {merged.get('sha')}; {words}",
            {
                **result,
                "merge_method": args.method,
                "merged": True,
                "auto_merge": False,
                "sha": merged.get("sha"),
                **branch,
            },
        )
        return
    if state != "blocked":
        raise SystemExit(
            f"PR #{number} can neither merge nor queue auto-merge from mergeable_state "
            f"{state!r}: dirty is a conflict, behind needs update-branch, unstable is "
            f"a failing or pending check (pr-status; --allow-failing-checks merges it anyway), "
            f"draft needs request-review"
        )
    if not pull.get("auto_merge"):
        mutation = (
            "mutation($id: ID!, $method: PullRequestMergeMethod!) { "
            "enablePullRequestAutoMerge(input: {pullRequestId: $id, mergeMethod: $method}) "
            "{ pullRequest { autoMergeRequest { mergeMethod } } } }"
        )
        response = http_json(
            "POST",
            GITHUB_GRAPHQL,
            headers,
            payload={"query": mutation, "variables": {"id": pull["node_id"], "method": args.method.upper()}},
        )
        if response.get("errors"):
            raise SystemExit(f"failed to enable auto-merge on PR #{number}: {response['errors']}")
        pull = http_json("GET", pull_url, headers)
        if not pull.get("auto_merge"):
            raise SystemExit(f"PR #{number} shows no auto-merge after the enable mutation")
    method = pull["auto_merge"].get("merge_method") or args.method
    emit(
        f"PR #{number} will {method}-merge automatically once its approval and required checks land; "
        "its branch stays until then",
        {**result, "merge_method": method, "merged": False, "auto_merge": True, "branch_deleted": False},
    )


def _merge_pr_bitbucket(args, repo):
    """
    Merge a Bitbucket PR now. Bitbucket has no merge-on-approval (its automatic
    merge only waits on builds after someone presses Merge), so the caller
    waits for the approval and this merges only a PR that is open, out of
    draft, approved with no changes requested, and has no failing or pending
    build; anything else is reported, never worked around. With no --method
    the repo's own default strategy applies. A slow merge answers 202 with no
    body, so the PR's own state decides when it is done. The merge closes the
    source branch (``branch_deleted``, read back from the repo) unless an open
    PR still targets it.
    """
    if args.disable_auto_merge:
        raise SystemExit("Bitbucket has no queued auto-merge to clear")
    strategy = BITBUCKET_MERGE_STRATEGIES.get(args.method)
    label = strategy or "repo default strategy"
    if args.dry_run:
        print(
            f"[dry-run] would merge PR #{args.pr or '<current branch>'} in {repo} ({label}) once it is approved, "
            "closing its source branch"
        )
        emit("dry run", {"merged": False, "auto_merge": False, "dry_run": True})
        return
    headers = bitbucket_headers()
    pull = bb_resolve_pr(repo, headers, args.pr)
    number = pull["id"]
    pull_url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}"
    review = review_rollup_bitbucket(pull)
    sha = pull["source"]["commit"]["hash"]
    statuses = bb_paginate(f"{BITBUCKET_API}/repositories/{repo}/commit/{sha}/statuses", headers)
    checks = rollup(
        [
            {"name": s.get("key") or s.get("name") or "<unnamed>", "bucket": bucket_bitbucket_status(s)}
            for s in statuses
        ],
        [],
    )
    blockers = []
    if review["state"] != "OPEN":
        blockers.append(f"it is {review['state']}")
    if review["draft"]:
        blockers.append("it is still a draft")
    if review["changes_requested_by"]:
        blockers.append("changes requested by " + ", ".join(review["changes_requested_by"]))
    if not review["approved"]:
        blockers.append("no approval yet")
    if checks["failed"] or checks["pending"]:
        blockers.append("builds not green: " + ", ".join(checks["failed"] + checks["pending"]))
    if blockers:
        raise SystemExit(f"PR #{number} cannot merge: {'; '.join(blockers)}")
    branch = pull["source"]["branch"]["name"]
    dependents = bb_open_prs(repo, "destination", branch, headers)  # closing their branch would strand them
    payload = {
        "type": "pullrequest",
        "close_source_branch": not dependents,
        **({"merge_strategy": strategy} if strategy else {}),
    }
    merged = http_json("POST", f"{pull_url}/merge", headers, payload=payload, timeout=120)
    for _ in range(20):
        if (merged or {}).get("state") == "MERGED":
            break
        time.sleep(3)
        merged = http_json("GET", pull_url, headers)
    else:
        raise SystemExit(f"PR #{number} was sent to merge but still shows {merged.get('state')!r}")
    merge_sha = (merged.get("merge_commit") or {}).get("hash")
    if dependents:
        deleted, kept_because = False, "open PR " + ", ".join(f"#{pr['id']}" for pr in dependents) + " targets it"
    else:
        ref_url = f"{BITBUCKET_API}/repositories/{repo}/refs/branches/{urllib.parse.quote(branch, safe='/')}"
        deleted = http_json("GET", ref_url, headers, tolerate=(404,)) is None
        kept_because = None if deleted else "Bitbucket was told to close it and still lists it"
    branch_fields, words = branch_outcome(branch, deleted, kept_because)
    emit(
        f"PR #{number} merged ({label}): {merge_sha}; {words}",
        {
            "pr": number,
            "url": bb_pr_url(merged, repo),
            "review": review_rollup_bitbucket(merged),
            "merge_strategy": strategy,
            "merged": True,
            "auto_merge": False,
            "sha": merge_sha,
            **branch_fields,
        },
    )


def _disable_auto_merge(args, repo):
    """Clear a PR's queued auto-merge; a PR with none is reported, not an error."""
    if args.dry_run:
        print(f"[dry-run] would disable auto-merge on PR #{args.pr or '<current branch>'} in {repo}")
        emit("dry run", {"auto_merge": False, "dry_run": True})
        return
    headers = github_headers()
    pull = resolve_pr(repo, headers, args.pr)
    number = pull["number"]
    pull_url = f"{GITHUB_API}/repos/{repo}/pulls/{number}"
    result = {"pr": number, "url": pull["html_url"], "merged": False, "auto_merge": False}
    if not pull.get("auto_merge"):
        emit(f"PR #{number} has no auto-merge queued", {**result, "changed": False})
        return
    mutation = (
        "mutation($id: ID!) { disablePullRequestAutoMerge(input: {pullRequestId: $id}) "
        "{ pullRequest { autoMergeRequest { mergeMethod } } } }"
    )
    response = http_json(
        "POST", GITHUB_GRAPHQL, headers, payload={"query": mutation, "variables": {"id": pull["node_id"]}}
    )
    if response.get("errors"):
        raise SystemExit(f"failed to disable auto-merge on PR #{number}: {response['errors']}")
    pull = http_json("GET", pull_url, headers)
    if pull.get("auto_merge"):
        raise SystemExit(f"PR #{number} still shows auto-merge after the disable mutation")
    emit(f"PR #{number} auto-merge disabled; it now waits for a manual merge", {**result, "changed": True})


# ---------------------------------------------------------------- review


BB_QUEUE_FIELDS = "%2Bvalues.reviewers,%2Bvalues.participants,%2Bvalues.draft"
DRAFT_TITLE = re.compile(r"^\s*(\[WIP\]|WIP\b|Draft:)", re.IGNORECASE)
REVIEW_EVENTS = {"approve": "APPROVE", "request-changes": "REQUEST_CHANGES", "comment": "COMMENT"}


def repo_spec(spec):
    """(provider, owner/name) for one --repo value."""
    return resolve_provider(spec), resolve_repo(spec)


def queue_skip(own, draft, requested, my_state, since):
    """
    Why a PR is not waiting on this account's review, or None when it is. A
    review of any kind settles the PR until the author pushes ("approved" for
    an approval, "reviewed" for the rest); a commit since puts it back in the
    queue for a re-review, request or not.
    """
    if own:
        return "own"
    if draft:
        return "draft"
    if my_state:
        return None if since else "approved" if my_state == "approved" else "reviewed"
    if not requested:
        return "not_requesting"
    return None


def commits_after(commits, reviewed_at):
    """
    How many of (date, parent count) pairs landed after the review, parsed,
    since stamps carry different UTC offsets. Merges of the base branch change
    nothing the review read, so merge commits are not counted.
    """
    return sum(parents < 2 and datetime.fromisoformat(date) > reviewed_at for date, parents in commits)


def github_my_review(repo, number, headers, me):
    """(state, commits since) for this account's latest GitHub review, or (None, None)."""
    pull_url = f"{GITHUB_API}/repos/{repo}/pulls/{number}"
    mine = [r for r in github_paginate(f"{pull_url}/reviews", headers) if (r.get("user") or {}).get("login") == me]
    mine = [r for r in mine if r.get("submitted_at") and r["state"] != "PENDING"]
    if not mine:
        return None, None
    latest = max(mine, key=lambda r: r["submitted_at"])
    reviewed_at = datetime.fromisoformat(latest["submitted_at"].replace("Z", "+00:00"))
    commits = [
        (c["commit"]["committer"]["date"].replace("Z", "+00:00"), len(c.get("parents", [])))
        for c in github_paginate(f"{pull_url}/commits", headers)
    ]
    return latest["state"].lower(), commits_after(commits, reviewed_at)


def github_my_teams(headers):
    """Every team this account belongs to, as org/slug."""
    return {f"{t['organization']['login']}/{t['slug']}" for t in github_paginate(f"{GITHUB_API}/user/teams", headers)}


def github_queue_entry(pull, repo, me, headers, teams):
    """
    One queue row for a GitHub pull. A request to one of this account's
    ``teams`` (org/slug) counts as a request to it; requested_teams names the
    ones that matched. Submitting a review drops the reviewer from
    requested_reviewers, so a reviewed PR reads as not requesting; its
    my_state and commits_since_my_review say whether anything landed since.
    """
    author = pull["user"]["login"]
    org = repo.split("/", 1)[0]
    my_teams = sorted(t["slug"] for t in pull.get("requested_teams", []) if f"{org}/{t['slug']}" in teams)
    requested = bool(my_teams) or me in [user["login"] for user in pull.get("requested_reviewers", [])]
    draft = bool(pull.get("draft"))
    state, since = (None, None) if author == me or draft else github_my_review(repo, pull["number"], headers, me)
    return {
        "provider": "github",
        "repo": repo,
        "pr": pull["number"],
        "title": pull["title"],
        "author": author,
        "source": pull["head"]["ref"],
        "destination": pull["base"]["ref"],
        "url": pull["html_url"],
        "draft": draft,
        "review_requested": requested,
        "requested_teams": my_teams,
        "my_state": state,
        "commits_since_my_review": since,
        "skip": queue_skip(author == me, draft, requested, state, since),
    }


def github_queue(repo, headers, me, teams):
    """Open PRs in a GitHub repo."""
    query = urllib.parse.urlencode({"state": "open", "per_page": 100})
    return [
        github_queue_entry(pull, repo, me, headers, teams)
        for pull in http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls?{query}", headers)
    ]


def github_requested_queue(org, headers, me, teams, listed):
    """
    Open PRs anywhere in a GitHub org that request this account's review,
    skipping the repos already listed (their queue covers them). A search
    hit is an issue record, so each PR is fetched for its branches and
    reviewers.
    """
    entries = []
    for item in github_search_issues(f"is:pr is:open org:{org} review-requested:{me}", headers):
        repo = item["repository_url"].split("/repos/", 1)[1]
        if repo in listed:
            continue
        pull = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls/{item['number']}", headers)
        entries.append(github_queue_entry(pull, repo, me, headers, teams))
    return entries


def bitbucket_queue(repo, headers, me):
    """
    Open PRs in a Bitbucket repo. Bitbucket keeps a reviewer's vote in
    participants for good, so a review only settles a PR until its source
    branch moves: count the commits after it. A participant with no vote
    commented, which reads as "commented".
    """
    base_url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests"
    entries = []
    for pull in bb_paginate(f"{base_url}?state=OPEN&pagelen=50&fields={BB_QUEUE_FIELDS}", headers):
        author = pull.get("author") or {}
        mine = next((p for p in pull.get("participants", []) if (p.get("user") or {}).get("uuid") == me), {})
        draft = bool(pull.get("draft") or DRAFT_TITLE.match(pull["title"]))
        state, since = None, None
        if mine.get("participated_on") and author.get("uuid") != me and not draft:
            state = mine.get("state") or "commented"
            reviewed_at = datetime.fromisoformat(mine["participated_on"])
            commits = http_json(
                "GET", f"{base_url}/{pull['id']}/commits?pagelen=50&fields=values.date,values.parents.hash", headers
            )
            dated = [(c["date"], len(c.get("parents", []))) for c in commits.get("values", [])]
            since = commits_after(dated, reviewed_at)
        requested = me in [r.get("uuid") for r in pull.get("reviewers", [])]
        entries.append(
            {
                "provider": "bitbucket",
                "repo": repo,
                "pr": pull["id"],
                "title": pull["title"],
                "author": author.get("display_name"),
                "source": pull["source"]["branch"]["name"],
                "destination": pull["destination"]["branch"]["name"],
                "url": bb_pr_url(pull, repo),
                "draft": draft,
                "review_requested": requested,
                "my_state": state,
                "commits_since_my_review": since,
                "skip": queue_skip(author.get("uuid") == me, draft, requested, state, since),
            }
        )
    return entries


def github_account(headers):
    """(login, teams) for whoever the GitHub token belongs to."""
    return http_json("GET", f"{GITHUB_API}/user", headers)["login"], github_my_teams(headers)


def cmd_review_queue(args):
    """
    Every open PR across the given repos, plus any PR in a ``--requested-in``
    GitHub org that requests this account's review, each with ``skip`` naming
    why it is not waiting on this account's review (own, draft, approved,
    reviewed, not_requesting) or null when it is. The account is whoever the token
    belongs to, looked up once per provider.
    """
    specs = [repo_spec(spec) for spec in args.repo or [None]]
    if args.dry_run:
        for provider, repo in specs:
            print(f"[dry-run] would list open PRs in {provider}:{repo}")
        for org in args.requested_in or []:
            print(f"[dry-run] would search github org {org} for PRs requesting this account's review")
        emit("dry run", {"prs": [], "skipped": {}, "dry_run": True})
        return
    accounts, prs = {}, []
    for provider, repo in specs:
        if provider == "bitbucket":
            headers = bitbucket_headers()
            if provider not in accounts:
                accounts[provider] = http_json("GET", f"{BITBUCKET_API}/user", headers)["uuid"]
            prs += bitbucket_queue(repo, headers, accounts[provider])
        else:
            headers = github_headers()
            if provider not in accounts:
                accounts[provider] = github_account(headers)
            prs += github_queue(repo, headers, *accounts[provider])
    if args.requested_in:
        headers = github_headers()
        if "github" not in accounts:
            accounts["github"] = github_account(headers)
        listed = {repo for provider, repo in specs if provider == "github"}
        for org in args.requested_in:
            prs += github_requested_queue(org, headers, *accounts["github"], listed)
    skipped = {}
    for pr in prs:
        if pr["skip"]:
            skipped[pr["skip"]] = skipped.get(pr["skip"], 0) + 1
            continue
        since = pr["commits_since_my_review"]
        note = f" (re-review: {since} commit(s) since your {pr['my_state']} review)" if since else ""
        print(f"{pr['url']} {pr['title']}{note}")
    waiting = sum(not pr["skip"] for pr in prs)
    counts = ", ".join(f"{n} {reason}" for reason, n in skipped.items()) or "none"
    emit(f"{waiting} awaiting review; skipped {sum(skipped.values())}: {counts}", {"prs": prs, "skipped": skipped})


# ---------------------------------------------------------------- activity

# Timeline events that change a PR, as opposed to talking about it (reviews and
# comments are left out). A "committed" event names no GitHub account, so a
# PR's own commits are matched through the pulls commits list instead.
PR_EDIT_EVENTS = (
    "closed",
    "reopened",
    "merged",
    "renamed",
    "ready_for_review",
    "convert_to_draft",
    "head_ref_force_pushed",
    "review_requested",
)
SEARCH_QUERY_LIMIT = 256
# What a Bitbucket PR update's "changes" keys and status values are called
# here, in GitHub's event names so both providers read alike. An update with no
# changes is the PR's creation or a push, which the opened action and the
# commits list already carry.
BB_STATUS_EVENTS = {"fulfilled": "merged", "rejected": "closed", "superseded": "closed", "open": "reopened"}
BB_CHANGE_EVENTS = {"title": "renamed", "description": "edited"}
BB_ACTIVITY_PR_FIELDS = "values.id,values.created_on,next"
BB_ACTIVITY_COMMIT_FIELDS = "values.hash,values.date,values.message,values.author.user.uuid,values.links.html.href,next"


def activity_window(since, until):
    """
    Local-time [start, end) for the inclusive --since..--until dates. With
    neither given it is the previous 7 days through today; --since alone runs
    to today, --until alone starts 7 days before it.
    """
    last = date.fromisoformat(until) if until else datetime.now().astimezone().date()
    first = date.fromisoformat(since) if since else last - timedelta(days=7)
    if first > last:
        raise SystemExit(f"--since {first} is after --until {last}")
    start = datetime.combine(first, datetime.min.time()).astimezone()
    end = datetime.combine(last + timedelta(days=1), datetime.min.time()).astimezone()
    return first, last, start, end


def in_window(stamp, start, end):
    """
    Whether an ISO timestamp from Jira or GitHub falls inside [start, end).
    Jira's "+0000" offset and GitHub's "Z" are rewritten to "+00:00" first:
    fromisoformat only reads either from Python 3.11 on.
    """
    if not stamp:
        return False
    stamp = re.sub(r"(?:Z|([+-]\d\d)(\d\d))$", lambda m: f"{m[1]}:{m[2]}" if m[1] else "+00:00", stamp)
    return start <= datetime.fromisoformat(stamp) < end


def search_dates(start, end):
    """
    A date range for a server-side search, padded a day each side: the server
    reads bare dates in its own timezone, so the exact cut is made here on the
    timestamps that come back.
    """
    pad = timedelta(days=1)
    return f"{(start - pad):%Y-%m-%d}", f"{(end + pad):%Y-%m-%d}"


def jira_search_all(base, headers, jql, fields):
    """Every issue matching ``jql``, following the Cloud search's nextPageToken."""
    token = None
    while True:
        params = {"jql": jql, "fields": fields, "maxResults": 100}
        if token:
            params["nextPageToken"] = token
        found = http_json("GET", f"{base}/rest/api/3/search/jql?{urllib.parse.urlencode(params)}", headers)
        yield from found.get("issues") or []
        token = found.get("nextPageToken")
        if not token:
            return


def jira_changelog(base, headers, key):
    """Every changelog entry on one issue, oldest first."""
    start_at = 0
    while True:
        page = http_json("GET", f"{base}/rest/api/3/issue/{key}/changelog?startAt={start_at}&maxResults=100", headers)
        values = page.get("values") or []
        yield from values
        start_at += len(values)
        if page.get("isLast", True) or not values:
            return


def jira_my_moves(base, headers, start, end):
    """
    The status changes this account made inside the window, per ticket. The JQL
    finds the candidates; the changelog decides, since only it says who made
    each change and when to the second.
    """
    me = http_json("GET", f"{base}/rest/api/2/myself", headers)["accountId"]
    first, last = search_dates(start, end)
    jql = f'status CHANGED BY currentUser() DURING ("{first}", "{last}") ORDER BY updated DESC'
    tickets = []
    for issue in jira_search_all(base, headers, jql, JIRA_SEARCH_FIELDS):
        moves = [
            {"at": entry["created"], "from": item.get("fromString"), "to": item.get("toString")}
            for entry in jira_changelog(base, headers, issue["key"])
            if (entry.get("author") or {}).get("accountId") == me and in_window(entry.get("created"), start, end)
            for item in entry.get("items") or []
            if item.get("fieldId", item.get("field")) == "status"
        ]
        if moves:
            fields = issue.get("fields") or {}
            tickets.append(
                {
                    "key": issue["key"],
                    "summary": fields.get("summary"),
                    "status": (fields.get("status") or {}).get("name"),
                    "type": (fields.get("issuetype") or {}).get("name"),
                    "moves": moves,
                    "url": f"{base}/browse/{issue['key']}",
                }
            )
    return tickets


def github_search_issues(query, headers):
    """Every hit of a GitHub issue/PR search (the API stops at 1000)."""
    page = 1
    while True:
        params = urllib.parse.urlencode({"q": query, "per_page": 100, "page": page})
        items = http_json("GET", f"{GITHUB_API}/search/issues?{params}", headers).get("items") or []
        yield from items
        if len(items) < 100:
            return
        page += 1


def github_pr_candidates(repos, me, headers, start, end):
    """
    (repo, number) of every PR that may hold this account's work in the window:
    the ones it is involved in, plus every PR merged in the window, because
    merging someone else's PR does not make the merger involved.
    """
    first, last = search_dates(start, end)
    found = set()
    for query in (f"is:pr involves:{me} updated:{first}..{last}", f"is:pr is:merged merged:{first}..{last}"):
        for scoped in search_queries(query, repos):
            for item in github_search_issues(scoped, headers):
                found.add((item["repository_url"].split("/repos/", 1)[1], item["number"]))
    return sorted(found)


def search_queries(query, repos):
    """
    ``query`` with the repos as repo: qualifiers, split into as many queries as
    it takes to keep each under GitHub's 256-character search cap.
    """
    queries, current = [], query
    for repo in repos:
        term = f" repo:{repo}"
        if current != query and len(current) + len(term) > SEARCH_QUERY_LIMIT:
            queries.append(current)
            current = query
        current += term
    return queries + [current]


def github_my_pr_work(repo, number, me, headers, start, end):
    """
    What this account did to one PR inside the window: opening it, the timeline
    events it was the actor of, and the commits it authored. None when nothing.
    """
    pull = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls/{number}", headers)
    actions = []
    if pull["user"]["login"] == me and in_window(pull["created_at"], start, end):
        actions.append({"event": "opened", "at": pull["created_at"]})
    for event in github_paginate(f"{GITHUB_API}/repos/{repo}/issues/{number}/timeline", headers):
        if (
            event.get("event") in PR_EDIT_EVENTS
            and (event.get("actor") or {}).get("login") == me
            and in_window(event.get("created_at"), start, end)
        ):
            actions.append({"event": event["event"], "at": event["created_at"]})
    commits = [
        {
            "sha": commit["sha"],
            "message": commit["commit"]["message"].splitlines()[0],
            "at": commit["commit"]["committer"]["date"],
        }
        for commit in github_paginate(f"{GITHUB_API}/repos/{repo}/pulls/{number}/commits", headers)
        if (commit.get("author") or {}).get("login") == me
        and in_window(commit["commit"]["committer"]["date"], start, end)
    ]
    if not actions and not commits:
        return None
    return {
        "provider": "github",
        "repo": repo,
        "pr": number,
        "title": pull["title"],
        "author": pull["user"]["login"],
        "state": "merged" if pull.get("merged_at") else pull["state"],
        "draft": bool(pull.get("draft")),
        "source": pull["head"]["ref"],
        "destination": pull["base"]["ref"],
        "actions": sorted(actions, key=lambda action: action["at"]),
        "commits": commits,
        "url": pull["html_url"],
    }


def github_my_default_branch_commits(repo, me, headers, start, end):
    """This account's commits on the repo's default branch inside the window."""
    utc = "%Y-%m-%dT%H:%M:%SZ"
    params = {
        "author": me,
        "since": start.astimezone(timezone.utc).strftime(utc),
        "until": end.astimezone(timezone.utc).strftime(utc),
        "per_page": 100,
    }
    commits, page = [], 1
    while True:
        batch = http_json(
            "GET", f"{GITHUB_API}/repos/{repo}/commits?{urllib.parse.urlencode({**params, 'page': page})}", headers
        )
        commits += [
            {
                "provider": "github",
                "repo": repo,
                "sha": commit["sha"],
                "message": commit["commit"]["message"].splitlines()[0],
                "at": commit["commit"]["committer"]["date"],
                "url": commit["html_url"],
            }
            for commit in batch
            if (commit.get("author") or {}).get("login") == me
        ]
        if len(batch) < 100:
            return commits
        page += 1


def bitbucket_pr_candidates(repo, headers, start, end):
    """
    Ids of every PR in the repo that may hold work from the window: updated
    since it began and opened before it ended, whatever state it is in now.
    """
    utc = "%Y-%m-%dT%H:%M:%S+00:00"
    query = urllib.parse.urlencode(
        {
            "q": f'updated_on >= "{start.astimezone(timezone.utc).strftime(utc)}" '
            f'AND created_on < "{end.astimezone(timezone.utc).strftime(utc)}"',
            "pagelen": 50,
            "fields": BB_ACTIVITY_PR_FIELDS,
        }
    )
    states = "".join(f"&state={state}" for state in ("OPEN", "MERGED", "DECLINED", "SUPERSEDED"))
    url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests?{query}{states}"
    return sorted(pull["id"] for pull in bb_paginate(url, headers))


def bitbucket_update_events(update):
    """The event names for one update entry of a Bitbucket PR's activity."""
    changes = update.get("changes") or {}
    events = [event for key, event in BB_CHANGE_EVENTS.items() if key in changes]
    if "status" in changes:
        events.append(BB_STATUS_EVENTS.get(changes["status"].get("new"), "closed"))
    if "draft" in changes:
        events.append("convert_to_draft" if changes["draft"].get("new") else "ready_for_review")
    if (changes.get("reviewers") or {}).get("added"):
        events.append("review_requested")
    return events


def bitbucket_my_pr_work(repo, number, me, headers, start, end):
    """
    What this account did to one Bitbucket PR inside the window, in the shape
    github_my_pr_work returns: opening it, the updates it authored, and the
    commits it authored. None when nothing.
    """
    base_url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}"
    pull = http_json("GET", base_url, headers)
    author = pull.get("author") or {}
    actions = []
    if author.get("uuid") == me and in_window(pull["created_on"], start, end):
        actions.append({"event": "opened", "at": pull["created_on"]})
    for entry in bb_paginate(f"{base_url}/activity?pagelen=50", headers):
        update = entry.get("update") or {}
        if (update.get("author") or {}).get("uuid") == me and in_window(update.get("date"), start, end):
            actions += [{"event": event, "at": update["date"]} for event in bitbucket_update_events(update)]
    commits = [
        {"sha": commit["hash"], "message": commit["message"].splitlines()[0], "at": commit["date"]}
        for commit in bb_paginate(f"{base_url}/commits?pagelen=100&fields={BB_ACTIVITY_COMMIT_FIELDS}", headers)
        if ((commit.get("author") or {}).get("user") or {}).get("uuid") == me and in_window(commit["date"], start, end)
    ]
    if not actions and not commits:
        return None
    return {
        "provider": "bitbucket",
        "repo": repo,
        "pr": number,
        "title": pull["title"],
        "author": author.get("display_name"),
        "state": pull["state"].lower(),
        "draft": bool(pull.get("draft")),
        "source": pull["source"]["branch"]["name"],
        "destination": pull["destination"]["branch"]["name"],
        "actions": sorted(actions, key=lambda action: action["at"]),
        "commits": commits,
        "url": bb_pr_url(pull, repo),
    }


def bitbucket_my_default_branch_commits(repo, me, headers, start, end):
    """
    This account's commits on the repo's default branch inside the window.
    Bitbucket cannot filter a commit list by author or date, so the list is
    walked newest first and left at the first page that is wholly older than
    the window.
    """
    base_url = f"{BITBUCKET_API}/repositories/{repo}"
    branch = http_json("GET", f"{base_url}?fields=mainbranch.name", headers)["mainbranch"]["name"]
    url = f"{base_url}/commits/{urllib.parse.quote(branch, safe='')}?pagelen=100&fields={BB_ACTIVITY_COMMIT_FIELDS}"
    commits = []
    while url:
        page = http_json("GET", url, headers)
        batch = page.get("values") or []
        commits += [
            {
                "provider": "bitbucket",
                "repo": repo,
                "sha": commit["hash"],
                "message": commit["message"].splitlines()[0],
                "at": commit["date"],
                "url": commit["links"]["html"]["href"],
            }
            for commit in batch
            if ((commit.get("author") or {}).get("user") or {}).get("uuid") == me
            and in_window(commit["date"], start, end)
        ]
        if not batch or all(datetime.fromisoformat(commit["date"]) < start for commit in batch):
            return commits
        url = page.get("next")
    return commits


def cmd_activity(args):
    """
    This account's own work between --since and --until (inclusive local
    dates; the previous 7 days through today by default): the Jira tickets it
    moved, with each status change it made; the PRs in the given GitHub and
    Bitbucket repos it opened, pushed to, edited or merged, with those actions;
    and its commits on each repo's default branch. Everything is matched to
    the token's own account, never to a name or an email, so another person's
    work in the same tickets and PRs is left out. --no-jira / --no-repos drop
    a side.
    """
    first, last, start, end = activity_window(args.since, args.until)
    specs = [repo_spec(spec) for spec in args.repo or [None]] if not args.no_repos else []
    window = {"since": first.isoformat(), "until": last.isoformat(), "start": start.isoformat(), "end": end.isoformat()}
    if args.dry_run:
        repos = [f"{provider}:{repo}" for provider, repo in specs]
        print(f"[dry-run] would read Jira moves{' (skipped)' if args.no_jira else ''} and {repos} for {window}")
        emit("dry run", {"window": window, "tickets": [], "prs": [], "commits": [], "dry_run": True})
        return
    tickets = [] if args.no_jira else jira_my_moves(jira_base(), jira_headers(), start, end)
    prs, commits = [], []
    github_repos = [repo for provider, repo in specs if provider == "github"]
    if github_repos:
        headers = github_headers()
        me = http_json("GET", f"{GITHUB_API}/user", headers)["login"]
        for repo, number in github_pr_candidates(github_repos, me, headers, start, end):
            work = github_my_pr_work(repo, number, me, headers, start, end)
            if work:
                prs.append(work)
        for repo in github_repos:
            commits += github_my_default_branch_commits(repo, me, headers, start, end)
    bitbucket_repos = [repo for provider, repo in specs if provider == "bitbucket"]
    if bitbucket_repos:
        headers = bitbucket_headers()
        me = http_json("GET", f"{BITBUCKET_API}/user", headers)["uuid"]
        for repo in bitbucket_repos:
            for number in bitbucket_pr_candidates(repo, headers, start, end):
                work = bitbucket_my_pr_work(repo, number, me, headers, start, end)
                if work:
                    prs.append(work)
            commits += bitbucket_my_default_branch_commits(repo, me, headers, start, end)
    lines = [f"{first} to {last}: {len(tickets)} ticket(s) moved, {len(prs)} PR(s), {len(commits)} commit(s)"]
    lines += [f"  {t['key']} " + ", ".join(f"{m['from']} -> {m['to']}" for m in t["moves"]) for t in tickets]
    lines += [f"  {p['url']} " + ", ".join(a["event"] for a in p["actions"]) for p in prs]
    emit("\n".join(lines), {"window": window, "tickets": tickets, "prs": prs, "commits": commits})


def github_pr_files(repo, number, headers):
    return [
        {
            "path": f["filename"],
            "status": f["status"],
            "previous_path": f.get("previous_filename"),
            "additions": f["additions"],
            "deletions": f["deletions"],
        }
        for f in github_paginate(f"{GITHUB_API}/repos/{repo}/pulls/{number}/files", headers)
    ]


def github_pr_diff(repo, number, headers):
    """
    A PR's unified diff. GitHub answers 406 when the diff is past its size
    limit (300 files or 20,000 lines); the diff is then stitched from each
    file's patch on the files endpoint, which also leaves out any single
    file too large for a patch, so that file gets a marker line instead.
    """
    base_url = f"{GITHUB_API}/repos/{repo}/pulls/{number}"
    diff = http_bytes(base_url, {**headers, "Accept": "application/vnd.github.diff"}, tolerate=(406,))
    if diff is not None:
        return diff
    parts = []
    for f in github_paginate(f"{base_url}/files", headers):
        old = f.get("previous_filename") or f["filename"]
        parts.append(f"diff --git a/{old} b/{f['filename']}\n--- a/{old}\n+++ b/{f['filename']}\n")
        patch = f.get("patch")
        parts.append(patch + "\n" if patch else "(no patch from GitHub: file too large or binary)\n")
    return "".join(parts).encode()


def pr_comment_entry(kind, comment_id, author, created, body, path=None, line=None, reply_to=None, state=None):
    """One PR comment in the shape both providers report."""
    return {
        "id": comment_id,
        "kind": kind,
        "author": author,
        "created": created,
        "body": body or "",
        "path": path,
        "line": line,
        "reply_to": reply_to,
        "state": state,
    }


def github_pr_comments(repo, number, headers):
    """
    Every comment on a GitHub PR, oldest first, from the three places GitHub
    keeps them: the conversation (issue comments), comments on diff lines, and
    the body of each submitted review. A review with no body is a bare vote,
    not a comment, and is left out.
    """
    comments = []
    for c in github_paginate(f"{GITHUB_API}/repos/{repo}/issues/{number}/comments", headers):
        comments.append(
            pr_comment_entry("comment", c["id"], (c.get("user") or {}).get("login"), c.get("created_at"), c.get("body"))
        )
    for c in github_paginate(f"{GITHUB_API}/repos/{repo}/pulls/{number}/comments", headers):
        # line is null once the diff moves past the comment; original_line still places it
        comments.append(
            pr_comment_entry(
                "inline",
                c["id"],
                (c.get("user") or {}).get("login"),
                c.get("created_at"),
                c.get("body"),
                path=c.get("path"),
                line=c.get("line") or c.get("original_line"),
                reply_to=c.get("in_reply_to_id"),
            )
        )
    for r in github_paginate(f"{GITHUB_API}/repos/{repo}/pulls/{number}/reviews", headers):
        if (r.get("body") or "").strip():
            comments.append(
                pr_comment_entry(
                    "review",
                    r["id"],
                    (r.get("user") or {}).get("login"),
                    r.get("submitted_at"),
                    r.get("body"),
                    state=r.get("state"),
                )
            )
    return sorted(comments, key=lambda c: c["created"] or "")


def bitbucket_pr_comments(repo, number, headers):
    """
    Every comment on a Bitbucket PR, oldest first. One collection holds them
    all: general comments, inline ones (``inline`` carries the path, with the
    new-side line in ``to`` or the old-side line in ``from`` on a removed
    line) and replies (``parent``). Deleted comments stay in the collection as
    tombstones and are left out.
    """
    comments = []
    url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}/comments?pagelen=100"
    for c in bb_paginate(url, headers):
        if c.get("deleted"):
            continue
        inline = c.get("inline") or {}
        comments.append(
            pr_comment_entry(
                "inline" if inline else "comment",
                c["id"],
                (c.get("user") or {}).get("display_name"),
                c.get("created_on"),
                (c.get("content") or {}).get("raw"),
                path=inline.get("path"),
                line=inline.get("to") or inline.get("from"),
                reply_to=(c.get("parent") or {}).get("id"),
            )
        )
    return sorted(comments, key=lambda c: c["created"] or "")


def cmd_pr_diff(args):
    """
    One PR's metadata, per-file line counts and every comment, with the full
    unified diff written to disk, so a reviewer never goes to the API on its
    own and never sees a PR without its discussion.
    """
    provider, repo = repo_spec(args.repo)
    path = args.out or os.path.join(tempfile.gettempdir(), "ticket_pr", f"{repo.replace('/', '_')}_{args.pr}.diff")
    if args.dry_run:
        print(f"[dry-run] would fetch PR #{args.pr} in {provider}:{repo} and write its diff to {path}")
        emit("dry run", {"pr": args.pr, "diff_path": path, "dry_run": True})
        return
    if provider == "bitbucket":
        headers = bitbucket_headers()
        base_url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{args.pr}"
        pull = http_json("GET", base_url, headers)
        # diff and diffstat 302 to a signed URL; urllib follows it with the auth header
        diff = http_bytes(f"{base_url}/diff", headers)
        files = [
            {
                "path": (s.get("new") or s.get("old") or {}).get("path"),
                "status": s.get("status"),
                "previous_path": (s.get("old") or {}).get("path") if s.get("status") == "renamed" else None,
                "additions": s.get("lines_added"),
                "deletions": s.get("lines_removed"),
            }
            for s in bb_paginate(f"{base_url}/diffstat", headers)
        ]
        comments = bitbucket_pr_comments(repo, args.pr, headers)
        result = {
            "pr": pull["id"],
            "title": pull["title"],
            "author": (pull.get("author") or {}).get("display_name"),
            "source": pull["source"]["branch"]["name"],
            "destination": pull["destination"]["branch"]["name"],
            "head": pull["source"]["commit"]["hash"],
            "description": pull.get("description") or "",
            "url": bb_pr_url(pull, repo),
        }
    else:
        headers = github_headers()
        base_url = f"{GITHUB_API}/repos/{repo}/pulls/{args.pr}"
        pull = http_json("GET", base_url, headers)
        diff = github_pr_diff(repo, args.pr, headers)
        files = github_pr_files(repo, args.pr, headers)
        comments = github_pr_comments(repo, args.pr, headers)
        result = {
            "pr": pull["number"],
            "title": pull["title"],
            "author": pull["user"]["login"],
            "source": pull["head"]["ref"],
            "destination": pull["base"]["ref"],
            "head": pull["head"]["sha"],
            "description": pull.get("body") or "",
            "url": pull["html_url"],
        }
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(diff)
    result.update({"files": files, "comments": comments, "diff_path": path})
    emit(f"PR #{result['pr']} {result['title']}: {len(files)} files, {len(comments)} comments, diff in {path}", result)


def cmd_pr_review(args):
    """
    Approve, request changes on, or comment on a PR. GitHub takes all three as
    one review. Bitbucket has no review object: the body goes up as a PR
    comment and the vote is its own bodiless POST, sent after the comment so
    the author sees the reason with it.
    """
    provider, repo = repo_spec(args.repo)
    body = body_text(args).strip()
    if not body and (args.action == "comment" or (provider == "github" and args.action == "request-changes")):
        raise SystemExit(f"empty review body: {args.action} needs --body or --body-file")
    refuse_leaks({"review": body}, repo=repo)
    if provider == "bitbucket":
        headers = bitbucket_headers()
        base_url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{args.pr}"
        comment_id = None
        if body:
            response = bb_post_comment(repo, args.pr, body, headers, args.dry_run)
            comment_id = response["id"] if response else 0
        state = "commented"
        if args.action != "comment":
            response = http_json("POST", f"{base_url}/{args.action}", headers, dry_run=args.dry_run)
            state = response.get("state") if response else args.action
        url = f"https://bitbucket.org/{repo}/pull-requests/{args.pr}"
        emit(
            f"PR #{args.pr} {args.action}: {state} {url}",
            {"pr": args.pr, "action": args.action, "state": state, "comment_id": comment_id, "url": url},
        )
        return
    headers = github_headers()
    payload = {"event": REVIEW_EVENTS[args.action]}
    if body:
        payload["body"] = body
    response = http_json(
        "POST", f"{GITHUB_API}/repos/{repo}/pulls/{args.pr}/reviews", headers, payload=payload, dry_run=args.dry_run
    )
    state = response["state"] if response else REVIEW_EVENTS[args.action]
    url = response["html_url"] if response else f"https://github.com/{repo}/pull/{args.pr}"
    emit(
        f"PR #{args.pr} {args.action}: {state} {url}",
        {"pr": args.pr, "action": args.action, "state": state, "url": url},
    )


def cmd_dismiss_review(args):
    """
    Withdraw this account's own standing approval (or request for changes) on
    a GitHub PR by dismissing it, without filing a new review. GitHub keeps no
    delete for a submitted review, and its dismissal requires a message, which
    shows on the PR timeline beside the dismissed review. Every approval or
    request for changes by this account that is not already dismissed is
    dismissed; reviews by anyone else are never touched.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit(
            "dismiss-review is GitHub-only: Bitbucket withdraws an approval with pr-review's vote endpoints"
        )
    message = body_text(args).strip()
    if not message:
        raise SystemExit("empty dismissal message: GitHub requires one, give --body or --body-file")
    refuse_leaks({"dismissal": message}, repo=repo)
    headers = github_headers()
    pull_url = f"{GITHUB_API}/repos/{repo}/pulls/{args.pr}"
    if args.dry_run:
        print(f"[dry-run] would dismiss this account's approvals and change requests on {repo}#{args.pr}")
        http_json(
            "PUT",
            f"{pull_url}/reviews/<id>/dismissals",
            headers,
            payload={"message": message, "event": "DISMISS"},
            dry_run=True,
        )
        emit("dry run", {"pr": args.pr, "dismissed": [], "dry_run": True})
        return
    me = http_json("GET", f"{GITHUB_API}/user", headers)["login"]
    standing = [
        r
        for r in github_paginate(f"{pull_url}/reviews", headers)
        if (r.get("user") or {}).get("login") == me and r.get("state") in ("APPROVED", "CHANGES_REQUESTED")
    ]
    dismissed = []
    for review in standing:
        response = http_json(
            "PUT",
            f"{pull_url}/reviews/{review['id']}/dismissals",
            headers,
            payload={"message": message, "event": "DISMISS"},
        )
        dismissed.append({"id": review["id"], "was": review["state"], "state": response.get("state")})
    url = f"https://github.com/{repo}/pull/{args.pr}"
    summary = (
        f"PR #{args.pr}: dismissed {len(dismissed)} review(s) by {me} {url}"
        if dismissed
        else (f"PR #{args.pr}: {me} has no standing approval or change request to dismiss {url}")
    )
    emit(summary, {"pr": args.pr, "account": me, "dismissed": dismissed, "url": url})


def cmd_pr_comment(args):
    """
    A plain comment on a PR's conversation, as opposed to pr-review, which
    files a review (on Bitbucket, a comment plus a vote). On GitHub it is an
    issue comment, which is what bots and gates read; Bitbucket has one kind of
    PR comment.
    """
    provider, repo = repo_spec(args.repo)
    body = body_text(args).strip()
    if not body:
        raise SystemExit("empty comment: pr-comment needs --body or --body-file")
    refuse_leaks({"comment": body}, repo=repo)
    if args.edit:
        if provider != "github":
            raise SystemExit("pr-comment --edit is GitHub-only")
        response = http_json(
            "PATCH",
            f"{GITHUB_API}/repos/{repo}/issues/comments/{args.edit}",
            github_headers(),
            payload={"body": body},
            dry_run=args.dry_run,
        )
        comment_id = response["id"] if response else int(args.edit)
        url = response["html_url"] if response else f"https://github.com/{repo}/pull/{args.pr}"
    elif provider == "bitbucket":
        response = bb_post_comment(repo, args.pr, body, bitbucket_headers(), args.dry_run)
        comment_id = response["id"] if response else 0
        url = (((response or {}).get("links") or {}).get("html") or {}).get(
            "href", f"https://bitbucket.org/{repo}/pull-requests/{args.pr}"
        )
    else:
        response = http_json(
            "POST",
            f"{GITHUB_API}/repos/{repo}/issues/{args.pr}/comments",
            github_headers(),
            payload={"body": body},
            dry_run=args.dry_run,
        )
        comment_id = response["id"] if response else 0
        url = response["html_url"] if response else f"https://github.com/{repo}/pull/{args.pr}"
    emit(f"PR #{args.pr} comment {comment_id}: {url}", {"pr": args.pr, "comment_id": comment_id, "url": url})


def cmd_rerun_job(args):
    """
    Re-run one GitHub Actions job by id (the number at the end of a check's
    details URL). This is what a gate means by "re-run this check from the
    checks tab": the job runs again on the same commit, nothing is pushed.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("rerun-job is GitHub-only")
    http_json(
        "POST", f"{GITHUB_API}/repos/{repo}/actions/jobs/{args.job}/rerun", github_headers(), dry_run=args.dry_run
    )
    url = f"https://github.com/{repo}/actions/jobs/{args.job}"
    emit(f"job {args.job} queued: {url}", {"job": args.job, "url": url})


def parse_workflow_inputs(pairs):
    """KEY=VALUE strings from repeatable --input flags into the dispatch inputs object."""
    inputs = {}
    for pair in pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--input wants KEY=VALUE, got {pair!r}")
        inputs[key] = value
    return inputs


def cmd_dispatch_workflow(args):
    """
    Start a workflow_dispatch workflow (the "Run workflow" button) on a ref,
    with its inputs. GitHub answers 204 with no run id, so the run is found
    afterwards with workflow-runs --commit <ref>.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("dispatch-workflow is GitHub-only")
    payload = {"ref": args.ref, "inputs": parse_workflow_inputs(args.input)}
    http_json(
        "POST",
        f"{GITHUB_API}/repos/{repo}/actions/workflows/{args.workflow}/dispatches",
        github_headers(),
        payload,
        dry_run=args.dry_run,
    )
    url = f"https://github.com/{repo}/actions/workflows/{args.workflow}"
    emit(
        f"workflow {args.workflow} dispatched on {args.ref}: {url}",
        {"workflow": args.workflow, "ref": args.ref, "inputs": payload["inputs"], "url": url},
    )


def summarize_run(run):
    """The fields of one workflow run a caller acts on."""
    return {
        "id": run["id"],
        "status": run["status"],
        "conclusion": run.get("conclusion"),
        "event": run.get("event"),
        "branch": run.get("head_branch"),
        "sha": run.get("head_sha"),
        "title": run.get("display_title"),
        "created_at": run.get("created_at"),
        "url": run.get("html_url"),
    }


def resolve_commit(repo, ref, headers):
    """The full sha a commit, short sha, branch or tag names right now, so a later push cannot move it."""
    return http_json("GET", f"{GITHUB_API}/repos/{repo}/commits/{urllib.parse.quote(ref, safe='/')}", headers)["sha"]


def list_workflow_runs(url, headers, sha=None):
    """
    One listing, newest first by our own sort rather than GitHub's order, and
    with --commit only that sha's runs, even if GitHub returns others.
    """
    runs = [summarize_run(r) for r in http_json("GET", url, headers)["workflow_runs"]]
    if sha:
        runs = [r for r in runs if r["sha"] == sha]
    return sorted(runs, key=lambda r: (r["created_at"] or "", r["id"]), reverse=True)


def wait_for_commit_run(repo, url, headers, sha, args):
    """
    Poll until the commit has a run, then follow that run by id until it
    completes, so no later listing can swap it for another commit's run.

    Returns:
        (runs, timed_out): the listing with its newest run refreshed, and True
        when the timeout hit first, else None.
    """
    deadline = time.monotonic() + args.timeout
    runs = list_workflow_runs(url, headers, sha)
    while not runs:
        if time.monotonic() >= deadline:
            return runs, True
        print(f"waiting for a {args.workflow} run on {sha[:12]} ...", flush=True)
        time.sleep(args.interval)
        runs = list_workflow_runs(url, headers, sha)
    while runs[0]["status"] != "completed":
        if time.monotonic() >= deadline:
            return runs, True
        print(f"waiting on run {runs[0]['id']} ({runs[0]['status']}) ...", flush=True)
        time.sleep(args.interval)
        runs[0] = summarize_run(http_json("GET", f"{GITHUB_API}/repos/{repo}/actions/runs/{runs[0]['id']}", headers))
    return runs, None


def cmd_workflow_runs(args):
    """
    The newest runs of one workflow, newest first, optionally filtered by
    branch, event and commit. --jobs lists each run's jobs with the ids
    job-log takes.

    --wait follows the run for one --commit to its conclusion, so a deploy
    started by a merge or by dispatch-workflow can be watched. It never means
    "the newest run": right after a push the commit's run does not exist yet,
    and GitHub has listed a weeks-old run as the newest, so following the
    newest reports some other commit's result. Runs for any other sha are
    dropped even when GitHub returns them, the wait keeps polling until the
    commit's run appears, and once found that run is followed by id rather
    than re-listed.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("workflow-runs is GitHub-only")
    if args.wait and not args.commit:
        raise SystemExit(
            "--wait needs --commit <sha|branch|tag>: the newest run of a workflow is not necessarily "
            "the run for the commit you mean"
        )
    query = {"per_page": args.limit}
    if args.branch:
        query["branch"] = args.branch
    if args.event:
        query["event"] = args.event
    if args.dry_run:
        if args.commit:
            query["head_sha"] = args.commit
        url = f"{GITHUB_API}/repos/{repo}/actions/workflows/{args.workflow}/runs?{urllib.parse.urlencode(query)}"
        print(f"[dry-run] GET {url}")
        emit("dry run", {"workflow": args.workflow, "runs": [], "timed_out": None})
        return
    headers = github_headers()
    sha = resolve_commit(repo, args.commit, headers) if args.commit else None
    if sha:
        query["head_sha"] = sha
    url = f"{GITHUB_API}/repos/{repo}/actions/workflows/{args.workflow}/runs?{urllib.parse.urlencode(query)}"
    if args.wait:
        runs, timed_out = wait_for_commit_run(repo, url, headers, sha, args)
    else:
        runs, timed_out = list_workflow_runs(url, headers, sha), None
    for run in runs:
        print(f"{run['id']} {run['status']} {run['conclusion'] or '-'} {run['event']} {run['branch']} {run['title']}")
        if args.jobs:
            jobs_url = f"{GITHUB_API}/repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100"
            run["jobs"] = [
                {"id": j["id"], "name": j["name"], "status": j["status"], "conclusion": j.get("conclusion")}
                for j in http_json("GET", jobs_url, headers)["jobs"]
            ]
            for job in run["jobs"]:
                print(f"  {job['id']} {job['conclusion'] or job['status']} {job['name']}")
    emit(f"{len(runs)} run(s) of {args.workflow}", {"workflow": args.workflow, "runs": runs, "timed_out": timed_out})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Hand the redirect back instead of following it, so its Location can be read."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def github_job_log(repo, job, headers, timeout=120):
    """
    One Actions job's log as text. GitHub answers with a redirect to a signed
    URL on its file store; that URL is fetched without the token, because the
    store refuses a request that carries two kinds of authorization.
    """
    url = f"{GITHUB_API}/repos/{repo}/actions/jobs/{job}/logs"
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
            return response.read().decode(errors="replace")
    except urllib.error.HTTPError as err:
        location = err.headers.get("Location") if err.code in (301, 302, 303, 307, 308) else None
        if not location:
            raise SystemExit(f"GET {url} failed: HTTP {err.code}")
    except urllib.error.URLError as err:
        raise SystemExit(f"GET {url} failed: {err.reason}")
    return http_bytes(location, {}, timeout=timeout).decode(errors="replace")


def cmd_update_pr(args):
    """
    Change a PR's title, description, state and/or draft flag. A PR opened
    before a design changed describes work that is no longer there, which is
    what a reviewer reads first; this rewrites it in place rather than burying
    a correction in the comments. --state closed parks a PR without merging
    (the branch and its commits stay; on Bitbucket it declines the PR); --state open
    reopens it, GitHub only since Bitbucket cannot reopen a declined PR. --ready takes
    a draft out of draft without requesting anyone's review. --label adds
    labels (GitHub only), for a required label the PR was opened without.
    """
    provider, repo = repo_spec(args.repo)
    body = body_text(args) if (args.body or args.body_file) else None
    if args.title is None and body is None and args.state is None and not args.ready and not args.label:
        raise SystemExit("update-pr needs --title, --body/--body-file, --state, --ready and/or --label")
    refuse_leaks({"title": args.title, "body": body}, repo=repo)
    if provider == "bitbucket":
        if args.label:
            raise SystemExit("--label is GitHub-only")
        _update_pr_bitbucket(args, repo, body)
        return
    payload = {}
    if args.title is not None:
        payload["title"] = args.title
    if body is not None:
        payload["body"] = body
    if args.state is not None:
        payload["state"] = args.state
    updated = sorted(payload) + (["ready"] if args.ready else []) + (["labels"] if args.label else [])
    headers = github_headers()
    number = args.pr or resolve_pr(repo, headers, None)["number"]
    if args.ready:
        if args.dry_run:
            print(f"[dry-run] would mark PR #{number} ready for review if still a draft")
        else:
            current = resolve_pr(repo, headers, number)
            if current.get("draft"):
                github_mark_ready(current, headers)
    pull = None
    if payload:
        pull = http_json("PATCH", f"{GITHUB_API}/repos/{repo}/pulls/{number}", headers, payload, dry_run=args.dry_run)
    if args.label:
        # Labels live on the issues endpoint; POST adds them and keeps the ones already there.
        http_json(
            "POST",
            f"{GITHUB_API}/repos/{repo}/issues/{number}/labels",
            headers,
            payload={"labels": args.label},
            dry_run=args.dry_run,
        )
    if args.dry_run:
        emit("dry run", {"pr": number, "updated": updated})
        return
    if args.ready or pull is None:
        pull = http_json("GET", f"{GITHUB_API}/repos/{repo}/pulls/{number}", headers)
        if args.ready and pull.get("draft"):
            raise SystemExit(f"PR #{number} is still marked draft after the ready-for-review mutation")
    emit(
        f"PR #{number} updated: {', '.join(updated)}",
        {
            "pr": pull["number"],
            "url": pull["html_url"],
            "title": pull["title"],
            "state": pull.get("state"),
            "draft": bool(pull.get("draft")),
            "updated": updated,
        },
    )


def _update_pr_bitbucket(args, repo, body):
    """update-pr on Bitbucket: one PUT for the fields, which needs the title even
    when it is not changing, then --state closed declines the PR (branch and
    commits stay). Bitbucket cannot reopen a declined PR, so --state open is
    refused."""
    if args.state == "open":
        raise SystemExit("Bitbucket cannot reopen a declined PR; open a new one from the branch")
    headers = bitbucket_headers()
    pull = None if args.dry_run else bb_resolve_pr(repo, headers, args.pr)
    number = pull["id"] if pull else (args.pr or 0)
    url = f"{BITBUCKET_API}/repositories/{repo}/pullrequests/{number}"
    updated = ["title"] if args.title is not None else []
    if args.title is not None or body is not None or args.ready:
        payload = {"title": args.title if args.title is not None else (pull["title"] if pull else "<title>")}
        if body is not None:
            payload["description"] = body
            updated.append("body")
        if args.ready:
            payload["draft"] = False
            updated.append("ready")
        http_json("PUT", url, headers, payload=payload, dry_run=args.dry_run)
    if args.state == "closed":
        http_json("POST", f"{url}/decline", headers, payload={}, dry_run=args.dry_run)
        updated.append("state")
    if args.dry_run:
        emit("dry run", {"pr": number, "updated": updated})
        return
    refreshed = http_json("GET", url, headers)
    if args.ready and refreshed.get("draft"):
        raise SystemExit(f"PR #{number} is still marked draft after the update")
    emit(
        f"PR #{number} updated: {', '.join(updated)}",
        {
            "pr": refreshed["id"],
            "url": bb_pr_url(refreshed, repo),
            "title": refreshed["title"],
            "state": refreshed.get("state"),
            "draft": bool(refreshed.get("draft")),
            "updated": updated,
        },
    )


def cmd_archive_repo(args):
    """
    Archive a GitHub repo: it stays where it is and stays readable, and takes
    no more pushes, issues or PRs. For a project nobody maintains any more.
    --unarchive puts it back. The repo is always named outright; this never
    acts on whatever checkout it happens to be run from.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("archive-repo is GitHub-only")
    archived = not args.unarchive
    payload = {"archived": archived}
    result = http_json("PATCH", f"{GITHUB_API}/repos/{repo}", github_headers(), payload, dry_run=args.dry_run)
    if args.dry_run:
        emit("dry run", {"repo": repo, "archived": archived})
        return
    emit(
        f"{repo} {'archived' if result.get('archived') else 'not archived'}",
        {"repo": result["full_name"], "url": result["html_url"], "archived": result.get("archived")},
    )


def cmd_create_repo(args):
    """
    Create an empty GitHub repo, named outright, with its visibility always
    stated. It goes under the token's own account when the owner is that
    account, and under the org otherwise. Nothing is pushed: the first commit
    comes from the local checkout. A dry run assumes the owner is the token's
    account, since it never learns which account that is.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("create-repo is GitHub-only")
    owner, name = repo.split("/", 1)
    me = http_json("GET", f"{GITHUB_API}/user", github_headers(), dry_run=args.dry_run)
    if me is None or me.get("login", "").lower() == owner.lower():
        url = f"{GITHUB_API}/user/repos"
    else:
        url = f"{GITHUB_API}/orgs/{owner}/repos"
    payload = {"name": name, "private": args.visibility == "private", "auto_init": False}
    if args.description:
        payload["description"] = args.description
    result = http_json("POST", url, github_headers(), payload, dry_run=args.dry_run)
    if args.dry_run:
        emit("dry run", {"repo": repo, "visibility": args.visibility})
        return
    visibility = "private" if result.get("private") else "public"
    emit(
        f"{result['full_name']} created, {visibility}",
        {
            "repo": result["full_name"],
            "url": result["html_url"],
            "ssh_url": result["ssh_url"],
            "visibility": visibility,
        },
    )


def cmd_repo_visibility(args):
    """
    Make a GitHub repo private or public. Like archive-repo the repo is always
    named outright, never taken from the checkout this runs in. Set it before
    archiving: an archived repo takes no settings changes.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("repo-visibility is GitHub-only")
    payload = {"private": args.visibility == "private"}
    result = http_json("PATCH", f"{GITHUB_API}/repos/{repo}", github_headers(), payload, dry_run=args.dry_run)
    if args.dry_run:
        emit("dry run", {"repo": repo, "visibility": args.visibility})
        return
    visibility = "private" if result.get("private") else "public"
    emit(f"{repo} is {visibility}", {"repo": result["full_name"], "url": result["html_url"], "visibility": visibility})


def cmd_delete_branch_on_merge(args):
    """
    Turn on GitHub's "Automatically delete head branches" for a repo, so a
    merged PR's branch is removed by GitHub itself, whichever way the PR was
    merged. --off turns it back off.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("delete-branch-on-merge is GitHub-only")
    enabled = not args.off
    payload = {"delete_branch_on_merge": enabled}
    result = http_json("PATCH", f"{GITHUB_API}/repos/{repo}", github_headers(), payload, dry_run=args.dry_run)
    if args.dry_run:
        emit("dry run", {"repo": repo, "delete_branch_on_merge": enabled})
        return
    emit(
        f"{repo} delete branch on merge {'on' if result.get('delete_branch_on_merge') else 'off'}",
        {"repo": result["full_name"], "delete_branch_on_merge": result.get("delete_branch_on_merge")},
    )


def cmd_delete_branch(args):
    """
    Delete one branch from a GitHub or Bitbucket repo, for the head branch of
    a PR that was closed or merged: the one merge-pr could not remove, or one a
    merge in the web UI left behind. Refuses the repo's default branch and any
    branch an open PR still uses as its head or base, so it never closes a PR
    as a side effect.
    """
    provider, repo = repo_spec(args.repo)
    if provider == "bitbucket":
        headers, blocker_for = bitbucket_headers(), bitbucket_branch_blocker
        url = f"{BITBUCKET_API}/repositories/{repo}/refs/branches/{urllib.parse.quote(args.branch, safe='/')}"
    else:
        headers, blocker_for = github_headers(), github_branch_blocker
        url = f"{GITHUB_API}/repos/{repo}/git/refs/heads/{args.branch}"
    if not args.dry_run:
        blocker = blocker_for(repo, args.branch, headers)
        if blocker:
            raise SystemExit(f"{blocker}; not deleting it")
    http_json("DELETE", url, headers, dry_run=args.dry_run)
    emit(
        "dry run" if args.dry_run else f"deleted {args.branch} from {repo}",
        {"repo": repo, "branch": args.branch, "deleted": not args.dry_run},
    )


def cmd_repo_description(args):
    """
    Show a GitHub repo's one-line description, or set it when a new one is
    given. Like archive-repo the repo is always named outright, never taken
    from the checkout this runs in.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("repo-description is GitHub-only")
    if args.description is None:
        result = http_json("GET", f"{GITHUB_API}/repos/{repo}", github_headers(), dry_run=args.dry_run)
        if args.dry_run:
            emit("dry run", {"repo": repo, "description": None})
            return
        emit(
            f"{repo}: {result.get('description') or '(no description)'}",
            {"repo": result["full_name"], "description": result.get("description")},
        )
        return
    payload = {"description": args.description}
    result = http_json("PATCH", f"{GITHUB_API}/repos/{repo}", github_headers(), payload, dry_run=args.dry_run)
    if args.dry_run:
        emit("dry run", {"repo": repo, "description": args.description})
        return
    emit(
        f"{repo}: {result.get('description')}", {"repo": result["full_name"], "description": result.get("description")}
    )


def cmd_job_log(args):
    """
    Save one GitHub Actions job's log to disk (the job id is the number at the
    end of a failed check's details URL, as pr-status prints it) and print the
    lines matching --grep, so a failed linter or test job can be read without
    opening the browser.
    """
    provider, repo = repo_spec(args.repo)
    if provider != "github":
        raise SystemExit("job-log is GitHub-only")
    if args.dry_run:
        print(f"[dry-run] GET {GITHUB_API}/repos/{repo}/actions/jobs/{args.job}/logs")
        emit("dry run", {"job": args.job, "path": None, "lines": 0, "matches": 0})
        return
    text = github_job_log(repo, args.job, github_headers())
    out_dir = args.out_dir or os.path.join(tempfile.gettempdir(), "ticket_pr")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{repo.replace('/', '_')}_job_{args.job}.log")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    lines = text.splitlines()
    matches = []
    if args.grep:
        pattern = re.compile(args.grep, re.IGNORECASE)
        matches = [line for line in lines if pattern.search(line)]
        for line in matches[: args.max_lines]:
            print(line)
    emit(
        f"job {args.job}: {len(lines)} lines in {path}",
        {"job": args.job, "path": path, "lines": len(lines), "matches": len(matches)},
    )


# ---------------------------------------------------------------- cli


def build_parser():
    parser = argparse.ArgumentParser(
        description="Jira ticket + GitHub/Bitbucket PR workflow harness (see module docstring)"
    )
    parser.add_argument(
        "--env-file", action="append", default=[], help="dotenv file(s) to load; repeatable; real env vars win"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="print requests instead of sending them; return canned ids"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ticket = sub.add_parser("create-ticket", help="create a Jira ticket, print its key + URL")
    ticket.add_argument("--project", help="Jira project key (default: JIRA_PROJECT env)")
    ticket.add_argument("--type", default="Task", help="issue type name (default: Task)")
    ticket.add_argument("--summary", required=True)
    ticket.add_argument("--description", default="")
    ticket.add_argument("--assignee", help="email/name to assign (default: JIRA_USER; 'none' to skip)")
    ticket.add_argument("--label", action="append", default=[], help="label; repeatable")
    ticket.set_defaults(func=cmd_create_ticket)

    get_ticket = sub.add_parser(
        "get-ticket", help="fetch everything on a Jira ticket: fields, description, comments, attachments"
    )
    get_ticket.add_argument("--key", required=True, help="issue key, e.g. ACME-401")
    get_ticket.add_argument("--attachments-dir", help="where attachments are saved (default: <tmp>/ticket_pr/<KEY>)")
    get_ticket.set_defaults(func=cmd_get_ticket)

    search = sub.add_parser("search-tickets", help="list the Jira tickets matching a JQL query")
    search.add_argument(
        "--jql", required=True, help="JQL, e.g. 'project = ACME AND text ~ \"dag-name\" ORDER BY created DESC'"
    )
    search.add_argument("--max-results", type=int, default=50, help="cap on the number of tickets listed (default 50)")
    search.set_defaults(func=cmd_search_tickets)

    comment = sub.add_parser("add-comment", help="post a comment on a Jira ticket")
    comment.add_argument("--key", required=True, help="issue key, e.g. ACME-401")
    comment.add_argument("--body", help="comment text (Jira wiki markup)")
    comment.add_argument("--body-file", help="file containing the comment text")
    comment.set_defaults(func=cmd_add_comment)

    transition = sub.add_parser(
        "transition-ticket", help="move a Jira ticket to another status; no --to lists the options"
    )
    transition.add_argument("--key", required=True, help="issue key, e.g. ACME-401")
    transition.add_argument("--to", help="transition or target status name as Jira shows it, e.g. Done")
    transition.add_argument("--resolution", help="resolution name when the transition's screen requires one, e.g. Done")
    transition.set_defaults(func=cmd_transition_ticket)

    update = sub.add_parser("update-ticket", help="rename a Jira ticket (set its summary)")
    update.add_argument("--key", required=True, help="issue key, e.g. ACME-401")
    update.add_argument("--summary", required=True, help="the new summary")
    update.set_defaults(func=cmd_update_ticket)

    rank = sub.add_parser("rank-tickets", help="order Jira tickets on the board, first key on top")
    rank.add_argument("--keys", required=True, nargs="+", help="issue keys in the wanted order, e.g. ACME-7 ACME-3")
    rank.set_defaults(func=cmd_rank_tickets)

    create_pr = sub.add_parser("create-pr", help="open a GitHub PR for the current branch")
    create_pr.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    create_pr.add_argument("--title", required=True)
    create_pr.add_argument("--body", help="PR body text")
    create_pr.add_argument("--body-file", help="file containing the PR body")
    create_pr.add_argument("--head", help="head branch (default: current branch)")
    create_pr.add_argument("--base", help="base branch (default: repo default branch)")
    create_pr.add_argument("--draft", action="store_true", default=True, help="open as a draft PR (the default)")
    create_pr.add_argument(
        "--no-draft", dest="draft", action="store_false", help="open ready for review instead of as a draft"
    )
    create_pr.add_argument(
        "--label", action="append", default=[], help="PR label to add after creation; repeatable (GitHub only)"
    )
    create_pr.set_defaults(func=cmd_create_pr)

    pr_comment = sub.add_parser("pr-comment", help="post a plain comment on a GitHub or Bitbucket PR")
    pr_comment.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    pr_comment.add_argument("--pr", required=True, help="PR number")
    pr_comment.add_argument("--body", help="comment text (Markdown)")
    pr_comment.add_argument("--body-file", help="file containing the comment text")
    pr_comment.add_argument(
        "--edit", metavar="COMMENT_ID", help="replace this existing comment's text instead of posting (GitHub)"
    )
    pr_comment.set_defaults(func=cmd_pr_comment)

    rerun = sub.add_parser("rerun-job", help="re-run one GitHub Actions job on the same commit")
    rerun.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    rerun.add_argument("--job", required=True, help="job id from the check's details URL")
    rerun.set_defaults(func=cmd_rerun_job)

    dispatch = sub.add_parser("dispatch-workflow", help="start a workflow_dispatch workflow on a ref, with inputs")
    dispatch.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    dispatch.add_argument("--workflow", required=True, help="workflow file name (e.g. deploy.yaml) or id")
    dispatch.add_argument("--ref", required=True, help="branch or tag the workflow runs on")
    dispatch.add_argument("--input", action="append", default=[], help="workflow input as KEY=VALUE; repeatable")
    dispatch.set_defaults(func=cmd_dispatch_workflow)

    runs = sub.add_parser(
        "workflow-runs", help="a workflow's newest runs; --wait follows one --commit's run to completion"
    )
    runs.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    runs.add_argument("--workflow", required=True, help="workflow file name (e.g. deploy.yaml) or id")
    runs.add_argument("--branch", help="only runs on this branch")
    runs.add_argument("--event", help="only runs from this event, e.g. push, release, workflow_dispatch")
    runs.add_argument(
        "--commit", help="only runs for this commit: a sha, short sha, branch or tag, resolved once at call time"
    )
    runs.add_argument("--limit", type=int, default=5, help="number of runs listed (default 5)")
    runs.add_argument(
        "--wait",
        action="store_true",
        help="with --commit, poll until that commit's run exists and has completed",
    )
    runs.add_argument("--jobs", action="store_true", help="also list each run's jobs, with the ids job-log takes")
    runs.add_argument("--interval", type=int, default=60, help="poll interval seconds")
    runs.add_argument("--timeout", type=int, default=3600, help="max wait seconds")
    runs.set_defaults(func=cmd_workflow_runs)

    update_pr = sub.add_parser("update-pr", help="change a PR's title, description, state and/or draft flag")
    update_pr.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    update_pr.add_argument("--pr", help="PR number (default: current branch's open PR)")
    update_pr.add_argument("--title", help="new title; left alone when omitted")
    update_pr.add_argument("--body", help="new description text")
    update_pr.add_argument("--body-file", help="file containing the new description")
    update_pr.add_argument(
        "--state",
        choices=["open", "closed"],
        help="close a PR without merging (declines it on Bitbucket), or reopen it (GitHub only)",
    )
    update_pr.add_argument("--ready", action="store_true", help="take a draft PR out of draft, requesting no reviews")
    update_pr.add_argument(
        "--label", action="append", default=[], help="label to add, keeping existing ones; repeatable (GitHub only)"
    )
    update_pr.set_defaults(func=cmd_update_pr)

    archive = sub.add_parser("archive-repo", help="archive a GitHub repo (read-only, kept), or unarchive it")
    archive.add_argument("--repo", required=True, help="owner/name; always explicit, never taken from the checkout")
    archive.add_argument("--unarchive", action="store_true", help="make an archived repo writable again")
    archive.set_defaults(func=cmd_archive_repo)

    create_repo = sub.add_parser("create-repo", help="create an empty GitHub repo, private or public")
    create_repo.add_argument("--repo", required=True, help="owner/name; always explicit, never taken from the checkout")
    create_repo.add_argument("visibility", choices=["private", "public"])
    create_repo.add_argument("--description", help="one-line repo description")
    create_repo.set_defaults(func=cmd_create_repo)

    visibility = sub.add_parser("repo-visibility", help="make a GitHub repo private or public")
    visibility.add_argument("--repo", required=True, help="owner/name; always explicit, never taken from the checkout")
    visibility.add_argument("visibility", choices=["private", "public"])
    visibility.set_defaults(func=cmd_repo_visibility)

    description = sub.add_parser("repo-description", help="show a GitHub repo's description, or set a new one")
    description.add_argument("--repo", required=True, help="owner/name; always explicit, never taken from the checkout")
    description.add_argument(
        "description", nargs="?", help="the new one-line description (omit to show the current one)"
    )
    description.set_defaults(func=cmd_repo_description)

    delete_on_merge = sub.add_parser(
        "delete-branch-on-merge", help="make GitHub delete a PR's head branch when it merges, or stop it"
    )
    delete_on_merge.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    delete_on_merge.add_argument("--off", action="store_true", help="stop deleting head branches on merge")
    delete_on_merge.set_defaults(func=cmd_delete_branch_on_merge)

    delete_branch = sub.add_parser(
        "delete-branch", help="delete a closed or merged PR's head branch from a GitHub or Bitbucket repo"
    )
    delete_branch.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    delete_branch.add_argument("--branch", required=True, help="branch name, slashes and all")
    delete_branch.set_defaults(func=cmd_delete_branch)

    job_log = sub.add_parser(
        "job-log", help="save one GitHub Actions job's log to disk, print the lines matching --grep"
    )
    job_log.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    job_log.add_argument("--job", required=True, help="job id from the check's details URL")
    job_log.add_argument("--grep", help="case-insensitive regular expression; matching lines are printed")
    job_log.add_argument("--max-lines", type=int, default=200, help="cap on printed matches (default 200)")
    job_log.add_argument("--out-dir", help="where the log is saved (default: <tmp>/ticket_pr)")
    job_log.set_defaults(func=cmd_job_log)

    status = sub.add_parser("pr-status", help="bucket a PR's checks into a green/failed report, with its review state")
    status.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    status.add_argument("--pr", type=int, help="PR number (default: current branch's open PR)")
    status.add_argument(
        "--ignore",
        action="append",
        default=[],
        help="ignore checks whose name contains this substring; repeatable "
        "(e.g. --ignore approval for human-approval gates)",
    )
    status.add_argument(
        "--wait",
        action="store_true",
        help="poll until the head commit's checks have registered and none is pending (returns early on any failure)",
    )
    status.add_argument(
        "--checks-grace",
        type=int,
        default=90,
        help="with --wait, seconds to give a head commit's first check to register "
        "before reporting no_checks (0 reports at once)",
    )
    status.add_argument(
        "--until-reviewed",
        action="store_true",
        help="--wait, then keep polling until a reviewer approves or requests changes, or the PR is merged or "
        "closed; ends at once as no_reviewer on a draft or a PR with no reviewer requested",
    )
    status.add_argument("--interval", type=int, default=90, help="poll interval seconds")
    status.add_argument(
        "--timeout",
        type=int,
        help=f"max wait seconds (default {CHECKS_WAIT_TIMEOUT_SECONDS}; {REVIEW_WAIT_TIMEOUT_SECONDS} with "
        "--until-reviewed, so the wait ends by itself inside the two hours a background shell is allowed)",
    )
    status.set_defaults(func=cmd_pr_status)

    update = sub.add_parser("update-branch", help="merge the base branch into the PR branch (GitHub only)")
    update.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    update.add_argument("--pr", type=int, help="PR number (default: current branch's open PR)")
    update.set_defaults(func=cmd_update_branch)

    review = sub.add_parser("request-review", help="request PR reviewers via the REST API")
    review.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    review.add_argument("--pr", type=int, help="PR number (default: current branch's open PR)")
    review.add_argument(
        "--reviewer",
        action="append",
        required=True,
        help="GitHub login / Bitbucket nickname or display name; repeatable",
    )
    review.set_defaults(func=cmd_request_review)

    merge = sub.add_parser(
        "merge-pr",
        help="merge a PR now, or on GitHub enable auto-merge while it waits; Bitbucket merges only an approved PR",
    )
    merge.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    merge.add_argument("--pr", type=int, help="PR number (default: current branch's open PR)")
    merge.add_argument(
        "--method", choices=MERGE_METHODS, help="merge method (default: squash on GitHub, the repo's own on Bitbucket)"
    )
    merge.add_argument(
        "--disable-auto-merge", action="store_true", help="clear a queued auto-merge instead of merging or queueing"
    )
    merge.add_argument(
        "--allow-failing-checks",
        action="store_true",
        help="GitHub: also merge an 'unstable' PR, whose failing or pending checks are not required",
    )
    merge.set_defaults(func=cmd_merge_pr)

    queue = sub.add_parser(
        "review-queue", help="open PRs across repos, each marked with whether it waits on this account"
    )
    queue.add_argument(
        "--repo",
        action="append",
        help="github:owner/name or bitbucket:workspace/slug; repeatable (default: parsed from origin remote)",
    )
    queue.add_argument(
        "--requested-in",
        action="append",
        metavar="ORG",
        help="GitHub org to search for open PRs requesting this account's review, beyond --repo; repeatable",
    )
    queue.set_defaults(func=cmd_review_queue)

    pr_diff = sub.add_parser(
        "pr-diff", help="a PR's metadata, file stats and every comment, with its full diff on disk"
    )
    pr_diff.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    pr_diff.add_argument("--pr", type=int, required=True, help="PR number")
    pr_diff.add_argument("--out", help="diff path (default: <tmp>/ticket_pr/<owner>_<name>_<pr>.diff)")
    pr_diff.set_defaults(func=cmd_pr_diff)

    pr_review = sub.add_parser("pr-review", help="approve, request changes on, or comment on a PR")
    pr_review.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    pr_review.add_argument("--pr", type=int, required=True, help="PR number")
    pr_review.add_argument("--action", required=True, choices=sorted(REVIEW_EVENTS))
    pr_review.add_argument("--body", help="review text, posted as the author will read it")
    pr_review.add_argument("--body-file", help="file containing the review text")
    pr_review.set_defaults(func=cmd_pr_review)

    dismiss = sub.add_parser(
        "dismiss-review", help="dismiss this account's own approval or change request on a GitHub PR"
    )
    dismiss.add_argument("--repo", help="owner/name (default: parsed from origin remote)")
    dismiss.add_argument("--pr", type=int, required=True, help="PR number")
    dismiss.add_argument("--body", help="dismissal message GitHub requires; shown on the PR timeline")
    dismiss.add_argument("--body-file", help="file containing the dismissal message")
    dismiss.set_defaults(func=cmd_dismiss_review)

    activity = sub.add_parser(
        "activity", help="this account's own Jira moves, PR work and default-branch commits in a date window"
    )
    activity.add_argument("--since", help="first day, YYYY-MM-DD (default: 7 days before --until)")
    activity.add_argument("--until", help="last day, inclusive, YYYY-MM-DD (default: today)")
    activity.add_argument(
        "--repo",
        action="append",
        help="github:owner/name or bitbucket:workspace/slug; repeatable (default: parsed from origin remote)",
    )
    activity.add_argument("--no-jira", action="store_true", help="skip the Jira side")
    activity.add_argument("--no-repos", action="store_true", help="skip the PR and commit side")
    activity.set_defaults(func=cmd_activity)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    load_env_files(args.env_file)
    args.func(args)


if __name__ == "__main__":
    main()
