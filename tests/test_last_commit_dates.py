import contextlib
import io
import json
import subprocess
import unittest
from unittest import mock

from scripts import last_commit


class DateTests(unittest.TestCase):
    def run_script(self, commits, pushes, *options):
        """Run the script against a stand-in for gh with one commit or push date per login."""

        def answer(body):
            return subprocess.CompletedProcess([], 0, json.dumps(body), "")

        def gh(cmd, **_):
            if "graphql" in cmd:
                nodes = [{"login": login} for login in commits]
                page = {"pageInfo": {"hasNextPage": False}, "nodes": nodes}
                return answer({"data": {"organization": {"team": {"members": page}}}})
            path = cmd[4]
            if path == "search/commits":
                date = commits[cmd[6].rpartition("author:")[2]]
                commit = {"committer": {"date": date}, "message": "On main"}
                repository = {"full_name": "Org/mod"}
                return answer(
                    {"items": [{"sha": "a" * 40, "commit": commit, "repository": repository}]}
                )
            if path.endswith("/events/public"):
                date = pushes.get(path.split("/")[1])
                push = {"type": "PushEvent", "repo": {"name": "Org/mod"}, "created_at": date}
                push["payload"] = {"ref": "refs/heads/fix/name", "head": "b" * 40}
                return answer([push] if date else [])
            return subprocess.CompletedProcess([], 1, "", "gh: Not Found (HTTP 404)")

        output = io.StringIO()
        with (
            mock.patch("subprocess.run", gh),
            mock.patch("sys.argv", ["last_commit.py", "--org", "Org", *options]),
            contextlib.redirect_stdout(output),
        ):
            last_commit.main()
        return output.getvalue()

    def test_the_later_moment_wins_in_any_time_zone(self):
        # 23:30 on the evening before in UTC, 40 minutes before the push.
        commits = {"alice": "2026-12-05T01:30:00.000+02:00"}
        output = self.run_script(commits, {"alice": "2026-12-05T00:10:00Z"}, "--user", "alice")
        self.assertIn("2026-12-05 00:10:00 UTC  bbbbbbb  Org/mod  [fix/name]", output)

        output = self.run_script(commits, {}, "--user", "alice")
        self.assertIn("2026-12-04 23:30:00 UTC  aaaaaaa", output)

    def test_a_team_is_sorted_by_the_moment(self):
        commits = {"alice": "2026-12-05T00:10:00.000Z", "bob": "2026-12-05T01:30:00.000+02:00"}
        report = json.loads(self.run_script(commits, {}, "--team", "devs", "--json"))
        self.assertEqual([row["user"] for row in report["results"]], ["bob", "alice"])


if __name__ == "__main__":
    unittest.main()
