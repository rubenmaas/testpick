"""End-to-end CLI tests against a real git repository."""

import io
import json
import os
import shutil
import subprocess
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

from testpick.cli import EXIT_ERROR, EXIT_RUN_ALL, EXIT_SELECTED, main

from .test_ingest import make_coverage_db


def git_available():
    return shutil.which("git") is not None


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


class GitRepo:
    """A repo with two source files, two tests, and a coverage database."""

    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix="testpick-repo-")
        self._write("src/api.py", "def get():\n    return 1\n")
        self._write("src/db.py", "def write():\n    return 2\n")
        self._write("src/shared.py", "VALUE = 3\n")
        self._write("README.md", "# demo\n")
        self._git("init", "-q", "-b", "main")
        self._git("config", "user.email", "t@example.com")
        self._git("config", "user.name", "T")
        self._git("add", "-A")
        self._git("commit", "-qm", "initial")
        make_coverage_db(os.path.join(self.path, ".coverage"), [
            ("tests/test_api.py::test_get|run", os.path.join(self.path, "src/api.py")),
            ("tests/test_api.py::test_get|run", os.path.join(self.path, "src/shared.py")),
            ("tests/test_db.py::test_write|run", os.path.join(self.path, "src/db.py")),
            ("tests/test_db.py::test_write|run", os.path.join(self.path, "src/shared.py")),
        ])
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)

    def _write(self, rel, content):
        full = os.path.join(self.path, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(content)

    def _git(self, *args):
        subprocess.run(["git", "-C", self.path] + list(args),
                       capture_output=True, check=False)

    def commit_change(self, rel, content, message="change"):
        self._write(rel, content)
        self._git("add", "-A")
        self._git("commit", "-qm", message)

    def build_map(self):
        return run(["build", "--root", self.path, "--from",
                    "coverage:" + os.path.join(self.path, ".coverage"),
                    "--map", os.path.join(self.path, ".testpick/impact.json")])

    def select(self, *extra):
        return run(["select", "--root", self.path,
                    "--map", os.path.join(self.path, ".testpick/impact.json")] + list(extra))


@unittest.skipUnless(git_available(), "git is not installed")
class TestBuild(unittest.TestCase):
    def test_build_writes_a_map_with_the_head_commit(self):
        with GitRepo() as repo:
            code, out, _ = repo.build_map()
            self.assertEqual(code, EXIT_SELECTED)
            self.assertIn("2 tests", out)
            path = os.path.join(repo.path, ".testpick/impact.json")
            with open(path) as fh:
                payload = json.load(fh)
            self.assertEqual(payload["schema"], "testpick/1")
            self.assertEqual(len(payload["commit"]), 40)
            self.assertIn("tests/test_api.py::test_get", payload["tests"])

    def test_build_reports_a_bad_source(self):
        with GitRepo() as repo:
            code, _, err = run(["build", "--root", repo.path, "--from", "coverage:/nope"])
            self.assertEqual(code, EXIT_ERROR)
            self.assertIn("no coverage data file", err)


@unittest.skipUnless(git_available(), "git is not installed")
class TestSelect(unittest.TestCase):
    def test_selects_the_affected_test(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("src/api.py", "def get():\n    return 99\n")
            code, out, _ = repo.select("--since", "main~1")
            self.assertEqual(code, EXIT_SELECTED)
            self.assertEqual(out.strip(), "tests/test_api.py::test_get")

    def test_shared_file_selects_both_tests(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("src/shared.py", "VALUE = 99\n")
            code, out, _ = repo.select("--since", "main~1")
            self.assertEqual(code, EXIT_SELECTED)
            self.assertIn("tests/test_api.py::test_get", out)
            self.assertIn("tests/test_db.py::test_write", out)

    def test_doc_change_selects_nothing(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("README.md", "# updated\n")
            code, out, _ = repo.select("--since", "main~1")
            self.assertEqual(code, EXIT_SELECTED)
            self.assertEqual(out.strip(), "")

    def test_unknown_file_exits_run_all(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("src/brand_new.py", "x = 1\n")
            code, out, err = repo.select("--since", "main~1")
            self.assertEqual(code, EXIT_RUN_ALL)
            self.assertEqual(out.strip(), "")
            self.assertIn("running everything", err)

    def test_missing_map_exits_run_all(self):
        with GitRepo() as repo:
            repo.commit_change("src/api.py", "def get():\n    return 99\n")
            code, _, err = repo.select("--since", "main~1")
            self.assertEqual(code, EXIT_RUN_ALL)
            self.assertIn("testpick build", err)

    def test_pytest_format_is_space_separated(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("src/shared.py", "VALUE = 99\n")
            _, out, _ = repo.select("--since", "main~1", "--format", "pytest")
            self.assertEqual(len(out.split()), 2)

    def test_json_format_carries_the_reasoning(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("src/api.py", "def get():\n    return 99\n")
            _, out, _ = repo.select("--since", "main~1", "--format", "json")
            payload = json.loads(out)
            self.assertEqual(payload["outcome"], "subset")
            self.assertIn("src/api.py", payload["changed_files"])
            self.assertIn(".testpick/impact.json", payload["ignored_files"])
            self.assertTrue(payload["reasons"])

    def test_human_format_explains_itself(self):
        with GitRepo() as repo:
            repo.build_map()
            repo.commit_change("src/api.py", "def get():\n    return 99\n")
            _, out, _ = repo.select("--since", "main~1", "--format", "human", "--no-color")
            self.assertIn("run 1 of 2 tests", out)
            self.assertIn("src/api.py", out)

    def test_changed_file_bypasses_git(self):
        with GitRepo() as repo:
            repo.build_map()
            code, out, _ = repo.select("--changed-file", "src/db.py")
            self.assertEqual(code, EXIT_SELECTED)
            self.assertEqual(out.strip(), "tests/test_db.py::test_write")

    def test_changed_from_stdin(self):
        import sys
        with GitRepo() as repo:
            repo.build_map()
            saved = sys.stdin
            sys.stdin = io.StringIO("src/db.py\n")
            try:
                code, out, _ = repo.select("--changed-from", "-")
            finally:
                sys.stdin = saved
            self.assertEqual(code, EXIT_SELECTED)
            self.assertIn("test_write", out)

    def test_missing_arguments_is_an_error(self):
        with GitRepo() as repo:
            repo.build_map()
            code, _, err = repo.select()
            self.assertEqual(code, EXIT_ERROR)
            self.assertIn("--since", err)

    def test_bad_ref_is_an_error(self):
        with GitRepo() as repo:
            repo.build_map()
            code, _, err = repo.select("--since", "no-such-ref")
            self.assertEqual(code, EXIT_ERROR)


@unittest.skipUnless(git_available(), "git is not installed")
class TestStatsAndExplain(unittest.TestCase):
    def test_stats_summarises_the_map(self):
        with GitRepo() as repo:
            repo.build_map()
            code, out, _ = run(["stats", "--root", repo.path, "--map",
                                os.path.join(repo.path, ".testpick/impact.json")])
            self.assertEqual(code, EXIT_SELECTED)
            self.assertIn("tests         2", out)
            self.assertIn("most-depended-on files", out)

    def test_explain_a_file_lists_its_tests(self):
        with GitRepo() as repo:
            repo.build_map()
            _, out, _ = run(["explain", "src/shared.py", "--root", repo.path, "--map",
                             os.path.join(repo.path, ".testpick/impact.json")])
            self.assertIn("touched by 2 test(s)", out)

    def test_explain_a_test_lists_its_files(self):
        with GitRepo() as repo:
            repo.build_map()
            _, out, _ = run(["explain", "tests/test_api.py::test_get", "--root", repo.path,
                             "--map", os.path.join(repo.path, ".testpick/impact.json")])
            self.assertIn("touches 2 source file", out)

    def test_explain_an_unknown_target_says_what_that_means(self):
        with GitRepo() as repo:
            repo.build_map()
            _, out, _ = run(["explain", "src/mystery.py", "--root", repo.path, "--map",
                             os.path.join(repo.path, ".testpick/impact.json")])
            self.assertIn("forces a full run", out)


if __name__ == "__main__":
    unittest.main()
