import contextlib
import io
import json
import os
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

TITLE = "Fix Łódź and İzmir names"

# Runs a script with a stand-in for gh, which prints UTF-8 on every system.
CHILD = """
import json, runpy, subprocess, sys
answers, sys.argv = json.loads(sys.argv[1]), sys.argv[2:]
run = subprocess.run
def gh(command, **options):
    body = next(body for key, body in answers.items() if key in " ".join(command))
    code = f"import sys; sys.stdout.buffer.write({body.encode()!r})"
    return run([sys.executable, "-c", code], **options)
subprocess.run = gh
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class EncodingTests(unittest.TestCase):
    def run_script(self, answers, script, *options):
        """The output of a script on a system that doesn't use UTF-8, such as most Windows PCs."""
        path = Path(__file__).parents[1] / "scripts" / script
        bodies = {key: json.dumps(body, ensure_ascii=False) for key, body in answers.items()}
        result = subprocess.run(
            [sys.executable, "-X", "utf8=0", "-c", CHILD, json.dumps(bodies), path, *options],
            env={**os.environ, "LC_ALL": "C", "PYTHONCOERCECLOCALE": "0"},
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_find_unassigned(self):
        item = {"__typename": "Issue", "number": 1, "state": "OPEN", "title": TITLE}
        item["assignees"] = {"nodes": []}
        page = {"pageInfo": {"hasNextPage": False}}
        items, members = {**page, "nodes": [{"content": item}]}, {**page, "nodes": []}
        answers = {
            "projectV2": {"data": {"organization": {"projectV2": {"items": items}}}},
            "team(": {"data": {"organization": {"team": {"members": members}}}},
        }
        output = self.run_script(answers, "find_unassigned.py", "--team", "devs", "--project", "1")
        self.assertIn(TITLE, output)

    def test_last_commit(self):
        commit = {"committer": {"date": "2026-12-01T10:00:00Z"}, "message": TITLE}
        answers = {
            "events/public": [],
            "search/commits": {"items": [{"sha": "a" * 40, "commit": commit}]},
        }
        self.assertIn(TITLE, self.run_script(answers, "last_commit.py", "--user", "alice"))

    def test_help_with_stdout_that_cannot_be_reconfigured(self):
        for script in ("find_unassigned.py", "last_commit.py"):
            with self.subTest(script=script):
                path = Path(__file__).parents[1] / "scripts" / script
                output = io.StringIO()
                with (
                    mock.patch.object(sys, "argv", [str(path), "--help"]),
                    contextlib.redirect_stdout(output),
                    self.assertRaises(SystemExit) as exit_status,
                ):
                    runpy.run_path(str(path), run_name="__main__")
                self.assertEqual(exit_status.exception.code, 0)
                self.assertIn("usage:", output.getvalue())


if __name__ == "__main__":
    unittest.main()
