import json
import subprocess
import unittest
from unittest import mock

from scripts import last_commit

PUSH = {
    "type": "PushEvent",
    "created_at": "2026-12-02T10:00:00Z",
    "repo": {"name": "Org/mod"},
    "payload": {"ref": "refs/heads/fix/name", "head": "b" * 40, "before": "c" * 40},
}


class PushMessageTests(unittest.TestCase):
    def last_commit(self, *, default_branch=None, commits=None):
        """Look up a user with one push. `commits` is what GitHub still has of it."""
        self.lookups = []

        def gh(cmd, **_):
            if cmd[4].endswith("/events/public"):
                body = [PUSH]
            elif cmd[4] == "search/commits":
                body = {"items": [default_branch] if default_branch else []}
            else:
                self.lookups.append(cmd[4:])
                if commits is None:
                    return subprocess.CompletedProcess(cmd, 1, "", "gh: Not Found (HTTP 404)")
                body = commits
            return subprocess.CompletedProcess(cmd, 0, json.dumps(body), "")

        with mock.patch("subprocess.run", gh):
            found = last_commit.last_commit("alice", org="Org", repo=None)
        if found is None:
            self.fail("expected the activity row to be kept")
        return found

    def test_a_push_shows_the_message_of_its_last_commit(self):
        url = f"https://github.com/Org/mod/commit/{'b' * 40}"
        commit = {"sha": "b" * 40, "html_url": url, "commit": {"message": "Fix it\n\nDetails"}}
        found = self.last_commit(commits=[commit])
        self.assertEqual((found["message"], found["url"]), ("Fix it", url))
        self.assertEqual(self.lookups[0][:3], ["repos/Org/mod/commits", "-f", f"sha={'b' * 40}"])

    def test_a_push_whose_commit_is_gone_still_counts(self):
        found = self.last_commit()
        self.assertEqual((found["sha"], found["branch"]), ("bbbbbbb", "fix/name"))
        self.assertEqual(found["message"], "")

    def test_an_empty_commit_list_keeps_the_push(self):
        found = self.last_commit(commits=[])
        self.assertEqual((found["sha"], found["message"]), ("bbbbbbb", ""))

    def test_branch_creation_does_not_look_up_a_moving_ref(self):
        push = {"repo": "Org/mod", "branch": "fix/name", "full_sha": "", "message": ""}
        branch_tip = {"sha": "d" * 40, "html_url": "url", "commit": {"message": "Later change"}}
        result = subprocess.CompletedProcess([], 0, json.dumps([branch_tip]), "")
        with mock.patch("subprocess.run", return_value=result) as run:
            last_commit.add_commit(push)
        self.assertEqual((push["full_sha"], push["message"]), ("", ""))
        run.assert_not_called()

    def test_a_different_sha_is_not_used_as_the_push_commit(self):
        other = {"sha": "d" * 40, "html_url": "url", "commit": {"message": "Another commit"}}
        found = self.last_commit(commits=[other])
        self.assertEqual((found["full_sha"], found["message"]), ("b" * 40, ""))

    def test_only_a_push_that_is_shown_is_looked_up(self):
        date = {"date": "2026-12-03T10:00:00Z"}
        newer = {"sha": "a" * 40, "commit": {"committer": date, "message": "Newer"}}
        self.assertEqual(self.last_commit(default_branch=newer)["message"], "Newer")
        self.assertEqual(self.lookups, [])


if __name__ == "__main__":
    unittest.main()
