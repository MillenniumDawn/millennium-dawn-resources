import contextlib
import io
import json
import subprocess
import unittest
from unittest import mock

from scripts import last_commit


def answer(body, error=""):
    return subprocess.CompletedProcess([], 1 if error else 0, json.dumps(body), error)


def commit(_login):
    found = {
        "sha": "a" * 40,
        "commit": {"committer": {"date": "2026-12-01T10:00:00Z"}, "message": "Fix it"},
        "repository": {"full_name": "Org/mod"},
    }
    return answer({"items": [found]})


class TeamRunTests(unittest.TestCase):
    def run_script(self, members, search, *options, search_limit=None):
        """Run the script against a stand-in for gh. `search` answers the commit search for a login."""

        def gh(cmd, **_):
            if "graphql" in cmd:
                nodes = [{"login": login} for login in members]
                page = {"pageInfo": {"hasNextPage": False}, "nodes": nodes}
                return answer({"data": {"organization": {"team": {"members": page}}}})
            if cmd[4].endswith("/events/public"):
                return answer([])
            if cmd[4] == "rate_limit":
                if search_limit is None:
                    return answer({}, "gh: Service Unavailable (HTTP 503)")
                return answer({"resources": {"search": search_limit}})
            return search(cmd[6].rpartition("author:")[2])

        output = io.StringIO()
        with (
            mock.patch("subprocess.run", gh),
            mock.patch("sys.argv", ["last_commit.py", *options]),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            last_commit.main()
        return output.getvalue()

    def test_a_failed_lookup_is_noted_and_the_run_goes_on(self):
        def search(login):
            if login == "bob":
                return answer({}, "gh: Validation Failed (HTTP 422)\n")
            return commit(login)

        members = ["alice", "bob", "carol"]
        rows = self.run_script(members, search, "--team", "devs").splitlines()[-3:]
        self.assertRegex(rows[0], r"^bob +\(failed\) .*gh: Validation Failed \(HTTP 422\)$")
        self.assertRegex(rows[1], r"^alice +2026-12-01 10:00:00 .*Fix it$")
        self.assertRegex(rows[2], r"^carol +2026-12-01 10:00:00 .*Fix it$")

        report = json.loads(self.run_script(members, search, "--team", "devs", "--json"))
        self.assertEqual([row["user"] for row in report["results"] if "error" in row], ["bob"])

        with self.assertRaisesRegex(SystemExit, "Validation Failed"):
            self.run_script([], search, "--user", "bob")

    def test_search_limit_that_persists_does_not_lose_later_rows(self):
        def search(login):
            return answer({}, "gh: API rate limit exceeded") if login == "alice" else commit(login)

        with mock.patch("time.sleep") as sleep:
            output = self.run_script(["alice", "bob"], search, "--team", "devs", "--json")
        sleep.assert_called_once_with(60)
        failed, success = json.loads(output)["results"]
        self.assertIn("rate limit", failed["error"])
        self.assertEqual(success["last_commit"]["message"], "Fix it")

    def test_a_large_team_waits_for_the_search_limit(self):
        members = [f"member{i}" for i in range(10, 45)]
        searches = []

        def search(login):
            searches.append(login)
            if len(searches) > 30:
                return answer({}, "gh: API rate limit exceeded for user ID 1. (HTTP 403)\n")
            return commit(login)

        with (
            mock.patch("time.time", return_value=100.25),
            mock.patch("time.sleep", side_effect=lambda _: searches.clear()) as sleep,
        ):
            output = self.run_script(
                members,
                search,
                "--team",
                "devs",
                "--json",
                search_limit={"remaining": 0, "reset": 108},
            )
        report = json.loads(output)

        sleep.assert_called_once_with(8)
        self.assertEqual([row["user"] for row in report["results"] if row["last_commit"]], members)


if __name__ == "__main__":
    unittest.main()
