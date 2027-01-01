import contextlib
import io
import json
import subprocess
import unittest
from unittest import mock

from scripts import find_unassigned


def item(kind, number, state, *assignees, repo="mod"):
    page = "issues" if kind == "Issue" else "pull"
    return {
        "content": {
            "__typename": kind,
            "number": number,
            "state": state,
            "title": f"{state.lower()} work",
            "url": f"https://github.com/Org/{repo}/{page}/{number}",
            "assignees": {"nodes": [{"login": login} for login in assignees]},
        }
    }


class ReportTests(unittest.TestCase):
    def report(self, members, items, *options):
        def page(nodes):
            return {"pageInfo": {"hasNextPage": False}, "nodes": nodes}

        def gh(cmd, **_):
            if any("projectV2" in part for part in cmd):
                found = {"projectV2": {"items": page(items)}}
            else:
                found = {"team": {"members": page([{"login": login} for login in members])}}
            body = json.dumps({"data": {"organization": found}})
            return subprocess.CompletedProcess(cmd, 0, body, "")

        output = io.StringIO()
        arguments = ["find_unassigned.py", "--team", "devs", "--project", "1", *options]
        with (
            mock.patch("subprocess.run", gh),
            mock.patch("sys.argv", arguments),
            contextlib.redirect_stdout(output),
        ):
            find_unassigned.main()
        return output.getvalue()

    def test_only_open_items_count_as_work(self):
        items = [
            item("Issue", 1, "OPEN", "busy", "guest"),
            item("Issue", 2, "CLOSED", "idle"),
            item("PullRequest", 3, "MERGED", "idle", "former-guest"),
        ]
        report = json.loads(self.report(["busy", "idle"], items, "--json"))
        self.assertEqual(report["team_members_with_no_items"], ["idle"])
        self.assertEqual(report["non_team_assignees"], ["guest"])

    def test_items_without_an_assignee_are_listed_with_their_link(self):
        items = [
            item("Issue", 1, "OPEN"),
            item("PullRequest", 1, "OPEN", repo="tools"),
            item("Issue", 2, "CLOSED"),
        ]
        lines = self.report(["busy"], items).splitlines()
        start = lines.index("Open project items with no assignee: 2")
        self.assertEqual(
            lines[start + 1 : start + 4],
            [
                "  https://github.com/Org/mod/issues/1  open work",
                "  https://github.com/Org/tools/pull/1  open work",
                "",
            ],
        )


if __name__ == "__main__":
    unittest.main()
