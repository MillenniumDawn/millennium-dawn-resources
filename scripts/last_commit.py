#!/usr/bin/env python3
"""Find the last commit a user (or every member of a team) made in an org.

Combines two GitHub data sources to avoid the default-branch blind spot:

  * `search/commits`        — every commit on a repo's **default branch**,
                              lifetime data, no time window.
  * `users/{u}/events/public` — pushes to **any branch**, including feature
                              branches, last 30 days, up to 300 events.

The two are merged per user and the more recent timestamp wins. Without the
events source, anyone whose work lives on unmerged feature branches looks
inactive (which is the symptom this script was originally hiding).

Usage:
    # one user
    ./last_commit.py --user AngriestBird

    # every member of a team, oldest activity first
    ./last_commit.py --team team-members

    # constrain to a single repo
    ./last_commit.py --user AngriestBird --repo MillenniumDawn/Millennium-Dawn

    # JSON
    ./last_commit.py --team team-members --json > activity.json

Auth: requires `gh auth login` with `read:org` (for --team) and `repo` (the
search/commits endpoint reads commit data; public repos work with the
default token). No PAT plumbing needed.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import subprocess
import sys
import time
from typing import Any


def gh_api(path: str, params: dict[str, Any]) -> dict[str, Any] | list[dict[str, Any]]:
    """GET a REST endpoint through the gh CLI and return the parsed body."""
    cmd = ["gh", "api", "-X", "GET", path]
    for key, value in params.items():
        if isinstance(value, bool):
            cmd += ["-F", f"{key}={'true' if value else 'false'}"]
        elif isinstance(value, int):
            cmd += ["-F", f"{key}={value}"]
        else:
            cmd += ["-f", f"{key}={value}"]
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        raise GhError(f"gh api failed (exit {result.returncode}): {result.stderr.strip()}")
    return json.loads(result.stdout)


class GhError(Exception):
    """GitHub refused a request, or gh couldn't reach it."""


def search_retry_delay() -> int:
    try:
        limits = gh_api("rate_limit", {})
        if isinstance(limits, dict):
            search = limits["resources"]["search"]
            if search["remaining"] == 0:
                return max(1, math.ceil(search["reset"] - time.time()))
    except (GhError, KeyError, TypeError, ValueError):
        return 60
    return 60


def gh_graphql(query: str, variables: dict[str, Any]) -> dict[str, Any]:
    cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if value is None:
            cmd += ["-F", f"{key}=null"]
        elif isinstance(value, int):
            cmd += ["-F", f"{key}={value}"]
        else:
            cmd += ["-f", f"{key}={value}"]
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        sys.exit(f"gh api failed (exit {result.returncode}): {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    if payload.get("errors"):
        sys.exit(f"GraphQL errors: {json.dumps(payload['errors'], indent=2)}")
    return payload["data"]


TEAM_MEMBERS_QUERY = """
query($org: String!, $slug: String!, $cursor: String) {
  organization(login: $org) {
    team(slug: $slug) {
      members(first: 100, after: $cursor) {
        pageInfo { hasNextPage endCursor }
        nodes { login }
      }
    }
  }
}
"""


def team_members(org: str, slug: str) -> list[str]:
    members: list[str] = []
    cursor: str | None = None
    while True:
        data = gh_graphql(TEAM_MEMBERS_QUERY, {"org": org, "slug": slug, "cursor": cursor})
        team = data["organization"]["team"]
        if team is None:
            sys.exit(f"Team '{slug}' not found in org '{org}' (or insufficient scopes).")
        page = team["members"]
        members.extend(node["login"] for node in page["nodes"])
        if not page["pageInfo"]["hasNextPage"]:
            return sorted(members)
        cursor = page["pageInfo"]["endCursor"]


def _first_line(text: str | None) -> str:
    if not text:
        return ""
    return text.splitlines()[0]


def _utc(date: str) -> str:
    """The date in UTC, written like the ones of push events, so that both compare as text."""
    if not date:
        return ""
    # Python reads a "Z" at the end only since 3.11.
    moment = datetime.datetime.fromisoformat(date.replace("Z", "+00:00"))
    return moment.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def last_default_branch_commit(
    user: str, *, org: str | None, repo: str | None
) -> dict[str, Any] | None:
    """Most recent commit by `user` indexed by search/commits.

    Important caveat: GitHub's search/commits endpoint only indexes commits
    on each repo's default branch. Feature-branch work is invisible here —
    see `last_push_event` for that.
    """
    if repo:
        query = f"repo:{repo} author:{user}"
    elif org:
        query = f"org:{org} author:{user}"
    else:
        query = f"author:{user}"

    params = {"q": query, "sort": "committer-date", "order": "desc", "per_page": 1}
    try:
        body = gh_api("search/commits", params)
    except GhError as error:
        if "rate limit" not in str(error).lower():
            raise
        delay = search_retry_delay()
        print(f"GitHub's search limit is reached. Waiting {delay} seconds.", file=sys.stderr)
        time.sleep(delay)
        body = gh_api("search/commits", params)
    items = body.get("items") if isinstance(body, dict) else None
    if not items:
        return None
    item = items[0]
    commit = item.get("commit", {})
    return {
        "sha": item["sha"][:7],
        "full_sha": item["sha"],
        # In the time zone of whoever made the commit.
        "date": _utc((commit.get("committer") or {}).get("date", "")),
        "repo": (item.get("repository") or {}).get("full_name", ""),
        "branch": "(default)",
        "message": _first_line(commit.get("message")),
        "url": item.get("html_url", ""),
        "source": "search-commits",
    }


def user_events(user: str) -> list[dict[str, Any]]:
    """The user's public events that GitHub still lists: 30 days, at most three pages."""
    events: list[dict[str, Any]] = []
    for page in range(1, 4):
        # A page with fewer than 100 events need not be the last one.
        found: Any = gh_api(f"users/{user}/events/public", {"per_page": 100, "page": page})
        if not isinstance(found, list) or not found:
            break
        events.extend(found)
    return events


def is_push(event: dict[str, Any]) -> bool:
    """GitHub lists the first push of a new branch only as the creation of that branch."""
    if event["type"] == "CreateEvent":
        return event["payload"]["ref_type"] == "branch"
    return event["type"] == "PushEvent" and event["payload"]["ref"].startswith("refs/heads/")


def last_push_event(user: str, *, org: str | None, repo: str | None) -> dict[str, Any] | None:
    """Most recent push by `user` to any branch of `repo`, or of any repo in `org`.

    Catches commits to feature branches that the search/commits API does not
    index. Returns None if the listed events hold no such push.
    """

    def in_scope(event: dict[str, Any]) -> bool:
        # GitHub ignores case in names, so --org and --repo can differ in case.
        name = event["repo"]["name"].lower()
        return name == repo.lower() if repo else name.startswith(f"{org}/".lower())

    pushes = [event for event in user_events(user) if is_push(event) and in_scope(event)]
    # Prefer the event with a recorded SHA when push and creation timestamps tie.
    event = max(
        pushes,
        key=lambda push: (push["created_at"], bool(push["payload"].get("head"))),
        default=None,
    )
    if event:
        repo_name = event["repo"]["name"]
        payload = event.get("payload") or {}
        ref = payload.get("ref") or ""
        branch = ref.removeprefix("refs/heads/") if ref.startswith("refs/heads/") else ref
        sha = payload.get("head") or ""
        return {
            "sha": sha[:7] if sha else "",
            "full_sha": sha,
            "date": event.get("created_at") or "",
            "repo": repo_name,
            "branch": branch,
            "message": "",
            "url": f"https://github.com/{repo_name}/commit/{sha}" if sha and repo_name else "",
            "source": "push-event",
        }
    return None


def add_commit(push: dict[str, Any]) -> None:
    """Look up the message for the SHA recorded in the event."""
    sha = push["full_sha"]
    if not sha:
        # A branch creation has no SHA, and its tip may have changed since then.
        return
    path = f"repos/{push['repo']}/commits"
    cmd = ["gh", "api", "-X", "GET", path, "-f", f"sha={sha}", "-F", "per_page=1"]
    result = subprocess.run(cmd, capture_output=True, encoding="utf-8", check=False)
    if result.returncode == 0:
        commits = json.loads(result.stdout)
        if commits and commits[0]["sha"] == sha:
            push["message"] = _first_line(commits[0]["commit"]["message"])


def last_commit(user: str, *, org: str | None, repo: str | None) -> dict[str, Any] | None:
    """Combine the default-branch and PushEvent signals; return the newer one."""
    candidates: list[dict[str, Any]] = []
    push = last_push_event(user, org=org, repo=repo)
    if push:
        candidates.append(push)
    commit = last_default_branch_commit(user, org=org, repo=repo)
    if commit:
        candidates.append(commit)
    if not candidates:
        return None
    newest = max(candidates, key=lambda c: c["date"])
    if newest["source"] == "push-event":
        add_commit(newest)
    return newest


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--org",
        default=os.environ.get("MD_ORG", "MillenniumDawn"),
        help="GitHub organization to scope the search to (default: MillenniumDawn or $MD_ORG).",
    )
    parser.add_argument(
        "--repo",
        help="Limit search to a single repo (owner/name). Overrides --org scoping.",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--user", help="Look up the last commit for one GitHub login.")
    target.add_argument(
        "--team",
        help="Iterate over every member of this team (slug within --org).",
    )
    parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Emit machine-readable JSON instead of text.",
    )
    args = parser.parse_args()

    users = [args.user] if args.user else team_members(args.org, args.team)

    rows: list[dict[str, Any]] = []
    for login in users:
        row: dict[str, Any] = {"user": login, "last_commit": None}
        try:
            row["last_commit"] = last_commit(
                login, org=args.org if not args.repo else None, repo=args.repo
            )
        except GhError as error:
            if args.user:
                sys.exit(str(error))
            row["error"] = str(error)
        rows.append(row)

    # Sort: users with no commits first (most stale), then by date ascending.
    rows.sort(
        key=lambda r: (r["last_commit"] is not None, (r["last_commit"] or {}).get("date", ""))
    )

    if args.as_json:
        json.dump(
            {
                "org": args.org,
                "repo": args.repo,
                "scope": "user" if args.user else f"team:{args.team}",
                "results": rows,
            },
            sys.stdout,
            indent=2,
        )
        sys.stdout.write("\n")
        return 0

    scope = f"repo {args.repo}" if args.repo else f"org {args.org}"
    if args.user:
        print(f"Last commit by {args.user} in {scope}:")
    else:
        print(f"Last commit per member of team '{args.team}' in {scope} (stalest first):\n")
        print(f"{'USER':<24} {'DATE':<20} {'BRANCH':<24} {'SHA':<8} " f"{'REPO':<36} MESSAGE")

    for row in rows:
        info = row["last_commit"]
        if info is None:
            if args.user:
                print("  (no commits found)")
            else:
                date = "(failed)" if "error" in row else "(no commits)"
                message = " ".join(row.get("error", "-").split())
                print(f"{row['user']:<24} {date:<20} {'-':<24} {'-':<8} {'-':<36} {message}")
            continue
        date = info["date"][:19].replace("T", " ")
        branch = info.get("branch") or "(default)"
        if args.user:
            print(f"  {date} UTC  {info['sha']}  {info['repo']}  [{branch}]  ({info['source']})")
            print(f"  {info['message']}")
            print(f"  {info['url']}")
        else:
            msg = info["message"]
            if len(msg) > 50:
                msg = msg[:47] + "..."
            if len(branch) > 23:
                branch = branch[:20] + "..."
            print(
                f"{row['user']:<24} {date:<20} {branch:<24} {info['sha']:<8} "
                f"{info['repo']:<36} {msg}"
            )

    return 0


if __name__ == "__main__":
    # Windows would write a redirected report in a code page that lacks many letters.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8")
    raise SystemExit(main())
