import json
import subprocess
import unittest
from unittest import mock

from scripts import last_commit


def push(branch, day, repo="Org/mod"):
    payload = {"ref": f"refs/heads/{branch}", "head": "a" * 40}
    return event("PushEvent", day, repo, payload)


def create(name, day, kind="branch"):
    return event("CreateEvent", day, "Org/mod", {"ref": name, "ref_type": kind})


def event(kind, day, repo, payload):
    date = f"2026-12-{day:02}T10:00:00Z"
    return {"type": kind, "created_at": date, "repo": {"name": repo}, "payload": payload}


class BranchWorkTests(unittest.TestCase):
    def last_branch(self, *pages, org: str | None = "Org", repo: str | None = None):
        """The branch of the user's last work if GitHub lists these pages of events."""

        def gh(cmd, **_):
            fields = dict(part.split("=", 1) for part in cmd if "=" in part)
            if cmd[4].endswith("/events/public"):
                body = (*pages, [], [])[int(fields.get("page", 1)) - 1]
            elif cmd[4] == "search/commits":
                body = {"items": []}
            else:
                return subprocess.CompletedProcess(cmd, 1, "", "gh: Not Found (HTTP 404)")
            return subprocess.CompletedProcess(cmd, 0, json.dumps(body), "")

        with mock.patch("subprocess.run", gh):
            found = last_commit.last_commit("alice", org=org, repo=repo)
        return found["branch"] if found else None

    def test_case_does_not_matter_in_names(self):
        events = [push("fix/name", 1)]
        self.assertEqual(self.last_branch(events, org="org"), "fix/name")
        self.assertEqual(self.last_branch(events, org=None, repo="org/Mod"), "fix/name")

    def test_a_single_repository_leaves_out_the_others(self):
        events = [push("fix/other", 2, repo="Org/mod-tools"), push("fix/name", 1)]
        self.assertEqual(self.last_branch(events, org=None, repo="Org/mod"), "fix/name")

    def test_a_push_on_the_third_page_is_found(self):
        elsewhere = push("main", 3, repo="Someone/else")
        # GitHub's second page had 99 events when this was written, and the third one 100.
        pages = [elsewhere] * 100, [elsewhere] * 99, [push("fix/name", 1)]
        self.assertEqual(self.last_branch(*pages), "fix/name")

    def test_the_newest_push_need_not_come_first(self):
        events = [push("fix/older", 1), push("fix/newest", 3), push("fix/old", 2)]
        self.assertEqual(self.last_branch(events), "fix/newest")

    def test_a_new_branch_is_work_and_a_new_tag_is_not(self):
        tag = event("PushEvent", 4, "Org/mod", {"ref": "refs/tags/v2.0"})
        events = [tag, create("v1.0", 3, kind="tag"), create("feat/new", 2), push("fix/older", 1)]
        self.assertEqual(self.last_branch(events), "feat/new")

    def test_a_push_with_a_sha_wins_a_tie_with_branch_creation(self):
        events = [create("feat/new", 2), push("feat/new", 2)]
        with mock.patch.object(last_commit, "user_events", return_value=events):
            found = last_commit.last_push_event("alice", org="Org", repo=None)
        self.assertEqual((found or {}).get("full_sha"), "a" * 40)


if __name__ == "__main__":
    unittest.main()
