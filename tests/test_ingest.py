"""Ingest tests: coverage.py, LCOV and the generic JSON escape hatch."""

import json
import os
import shutil
import sqlite3
import tempfile
import unittest

from testpick.ingest import (
    IngestError, clean_context, from_coverage, from_json, from_lcov, ingest,
    normalise_path, parse_source,
)


class Tmp:
    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix="testpick-")
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)


def make_coverage_db(path, rows, table="line_bits"):
    """Build a minimal coverage.py-shaped database."""
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE file (id INTEGER PRIMARY KEY, path TEXT)")
    conn.execute("CREATE TABLE context (id INTEGER PRIMARY KEY, context TEXT)")
    conn.execute(
        "CREATE TABLE {} (file_id INTEGER, context_id INTEGER, numbits BLOB)".format(table))
    files, contexts = {}, {}
    for context, filepath in rows:
        if filepath not in files:
            files[filepath] = len(files) + 1
            conn.execute("INSERT INTO file VALUES (?, ?)", (files[filepath], filepath))
        if context not in contexts:
            contexts[context] = len(contexts) + 1
            conn.execute("INSERT INTO context VALUES (?, ?)", (contexts[context], context))
        conn.execute("INSERT INTO {} VALUES (?, ?, ?)".format(table),
                     (files[filepath], contexts[context], b""))
    conn.commit()
    conn.close()


class TestNormalisePath(unittest.TestCase):
    def test_absolute_inside_repo_becomes_relative(self):
        with Tmp() as root:
            target = os.path.join(root, "src", "a.py")
            self.assertEqual(normalise_path(target, root), "src/a.py")

    def test_outside_repo_is_dropped(self):
        with Tmp() as root:
            self.assertIsNone(normalise_path("/usr/lib/python3/site-packages/x.py", root))

    def test_windows_separators_are_handled(self):
        with Tmp() as root:
            self.assertEqual(normalise_path("src\\pkg\\a.py", root), "src/pkg/a.py")

    def test_dot_prefix_is_handled(self):
        with Tmp() as root:
            self.assertEqual(normalise_path("./src/a.py", root), "src/a.py")

    def test_empty_is_dropped(self):
        with Tmp() as root:
            self.assertIsNone(normalise_path("", root))


class TestCleanContext(unittest.TestCase):
    def test_strips_phase_suffix(self):
        self.assertEqual(clean_context("tests/test_a.py::test_x|run"), "tests/test_a.py::test_x")
        self.assertEqual(clean_context("t::x|setup"), "t::x")

    def test_empty_context_is_dropped(self):
        self.assertIsNone(clean_context(""))
        self.assertIsNone(clean_context("|run"))


class TestCoverageAdapter(unittest.TestCase):
    def test_reads_contexts_and_files(self):
        with Tmp() as root:
            db = os.path.join(root, ".coverage")
            make_coverage_db(db, [
                ("tests/test_a.py::test_x|run", os.path.join(root, "src/a.py")),
                ("tests/test_a.py::test_x|run", os.path.join(root, "src/util.py")),
                ("tests/test_b.py::test_y|run", os.path.join(root, "src/b.py")),
            ])
            imap = from_coverage(db, root)
            self.assertEqual(len(imap), 2)
            self.assertEqual(imap.files_for("tests/test_a.py::test_x"), {"src/a.py", "src/util.py"})

    def test_supports_the_older_line_table(self):
        with Tmp() as root:
            db = os.path.join(root, ".coverage")
            make_coverage_db(db, [("t::x|run", os.path.join(root, "src/a.py"))], table="line")
            self.assertEqual(len(from_coverage(db, root)), 1)

    def test_aggregate_only_coverage_is_rejected_with_guidance(self):
        with Tmp() as root:
            db = os.path.join(root, ".coverage")
            make_coverage_db(db, [("", os.path.join(root, "src/a.py"))])
            with self.assertRaises(IngestError) as ctx:
                from_coverage(db, root)
            self.assertIn("--cov-context=test", str(ctx.exception))

    def test_missing_file_is_reported(self):
        with Tmp() as root:
            with self.assertRaises(IngestError):
                from_coverage(os.path.join(root, "nope"), root)

    def test_non_coverage_database_is_reported(self):
        with Tmp() as root:
            db = os.path.join(root, "other.db")
            conn = sqlite3.connect(db)
            conn.execute("CREATE TABLE unrelated (id INTEGER)")
            conn.commit()
            conn.close()
            with self.assertRaises(IngestError):
                from_coverage(db, root)

    def test_files_outside_the_repo_are_dropped(self):
        with Tmp() as root:
            db = os.path.join(root, ".coverage")
            make_coverage_db(db, [
                ("t::x|run", os.path.join(root, "src/a.py")),
                ("t::x|run", "/usr/lib/python3.12/json/__init__.py"),
            ])
            self.assertEqual(from_coverage(db, root).files_for("t::x"), {"src/a.py"})


class TestLcovAdapter(unittest.TestCase):
    def test_reads_test_names_from_tn_records(self):
        with Tmp() as root:
            info = os.path.join(root, "cov.info")
            with open(info, "w") as fh:
                fh.write("TN:suite_one\nSF:src/a.js\nDA:1,1\nend_of_record\n"
                         "TN:suite_two\nSF:src/b.js\nDA:1,1\nend_of_record\n")
            imap = from_lcov(info, root)
            self.assertEqual(set(imap.tests), {"suite_one", "suite_two"})
            self.assertEqual(imap.files_for("suite_one"), {"src/a.js"})

    def test_empty_tn_falls_back_to_filename(self):
        with Tmp() as root:
            info = os.path.join(root, "checkout.info")
            with open(info, "w") as fh:
                fh.write("TN:\nSF:src/a.js\nend_of_record\n")
            self.assertIn("checkout", from_lcov(info, root).tests)

    def test_reads_a_directory_of_reports(self):
        with Tmp() as root:
            covdir = os.path.join(root, "coverage")
            os.makedirs(covdir)
            for name in ("one", "two"):
                with open(os.path.join(covdir, name + ".info"), "w") as fh:
                    fh.write("TN:{}\nSF:src/{}.js\nend_of_record\n".format(name, name))
            self.assertEqual(len(from_lcov(covdir, root)), 2)

    def test_missing_directory_is_reported(self):
        with Tmp() as root:
            with self.assertRaises(IngestError):
                from_lcov(os.path.join(root, "nope"), root)


class TestJsonAdapter(unittest.TestCase):
    def test_reads_plain_mapping(self):
        with Tmp() as root:
            path = os.path.join(root, "in.json")
            with open(path, "w") as fh:
                json.dump({"suite::a": ["src/a.go"], "suite::b": ["src/b.go"]}, fh)
            self.assertEqual(len(from_json(path, root)), 2)

    def test_accepts_a_wrapped_tests_key(self):
        with Tmp() as root:
            path = os.path.join(root, "in.json")
            with open(path, "w") as fh:
                json.dump({"tests": {"a": ["src/a.go"]}}, fh)
            self.assertEqual(len(from_json(path, root)), 1)

    def test_rejects_wrong_shape(self):
        with Tmp() as root:
            path = os.path.join(root, "in.json")
            with open(path, "w") as fh:
                json.dump({"a": "not-a-list"}, fh)
            with self.assertRaises(IngestError):
                from_json(path, root)

    def test_rejects_invalid_json(self):
        with Tmp() as root:
            path = os.path.join(root, "in.json")
            with open(path, "w") as fh:
                fh.write("{not json")
            with self.assertRaises(IngestError):
                from_json(path, root)


class TestSourceSpec(unittest.TestCase):
    def test_parses_kind_and_path(self):
        self.assertEqual(parse_source("coverage:.coverage"), ("coverage", ".coverage"))
        self.assertEqual(parse_source("lcov:out/"), ("lcov", "out/"))

    def test_applies_default_path(self):
        self.assertEqual(parse_source("coverage"), ("coverage", ".coverage"))
        self.assertEqual(parse_source("lcov"), ("lcov", "coverage"))

    def test_rejects_unknown_kind(self):
        with self.assertRaises(IngestError) as ctx:
            parse_source("magic:path")
        self.assertIn("unknown coverage source", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
