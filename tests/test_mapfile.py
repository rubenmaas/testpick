"""Impact map persistence and query tests."""

import json
import os
import shutil
import tempfile
import unittest

from testpick.mapfile import ImpactMap, MapError


class Tmp:
    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix="testpick-map-")
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)


class TestQueries(unittest.TestCase):
    def setUp(self):
        self.imap = ImpactMap()
        self.imap.add("t1", ["src/a.py", "src/shared.py"])
        self.imap.add("t2", ["src/b.py", "src/shared.py"])

    def test_reverse_index(self):
        self.assertEqual(self.imap.tests_touching("src/shared.py"), {"t1", "t2"})
        self.assertEqual(self.imap.tests_touching("src/a.py"), {"t1"})
        self.assertEqual(self.imap.tests_touching("src/missing.py"), set())

    def test_reverse_index_invalidates_on_add(self):
        self.assertEqual(self.imap.tests_touching("src/c.py"), set())
        self.imap.add("t3", ["src/c.py"])
        self.assertEqual(self.imap.tests_touching("src/c.py"), {"t3"})

    def test_covered_files(self):
        self.assertEqual(self.imap.covered_files,
                         {"src/a.py", "src/b.py", "src/shared.py"})

    def test_merge_unions_files(self):
        other = ImpactMap()
        other.add("t1", ["src/extra.py"])
        other.add("t9", ["src/z.py"])
        self.imap.merge(other)
        self.assertIn("src/extra.py", self.imap.files_for("t1"))
        self.assertEqual(len(self.imap), 3)

    def test_len_and_bool(self):
        self.assertEqual(len(self.imap), 2)
        self.assertTrue(self.imap)
        self.assertFalse(ImpactMap())


class TestPersistence(unittest.TestCase):
    def _sample(self):
        imap = ImpactMap(commit="deadbeef", created_utc="2026-08-27T10:00:00+00:00")
        imap.add("t1", ["src/a.py"])
        return imap

    def test_round_trip(self):
        with Tmp() as root:
            path = os.path.join(root, "impact.json")
            self._sample().save(path)
            loaded = ImpactMap.load(path)
            self.assertEqual(loaded.commit, "deadbeef")
            self.assertEqual(loaded.files_for("t1"), {"src/a.py"})

    def test_gzip_round_trip(self):
        with Tmp() as root:
            path = os.path.join(root, "impact.json.gz")
            self._sample().save(path)
            self.assertTrue(os.path.exists(path))
            self.assertEqual(ImpactMap.load(path).files_for("t1"), {"src/a.py"})

    def test_creates_parent_directory(self):
        with Tmp() as root:
            path = os.path.join(root, "nested", "deep", "impact.json")
            self._sample().save(path)
            self.assertTrue(os.path.exists(path))

    def test_missing_file_names_the_fix(self):
        with Tmp() as root:
            with self.assertRaises(MapError) as ctx:
                ImpactMap.load(os.path.join(root, "nope.json"))
            self.assertIn("testpick build", str(ctx.exception))

    def test_invalid_json_is_reported(self):
        with Tmp() as root:
            path = os.path.join(root, "impact.json")
            with open(path, "w") as fh:
                fh.write("{broken")
            with self.assertRaises(MapError):
                ImpactMap.load(path)

    def test_wrong_schema_asks_for_a_rebuild(self):
        with Tmp() as root:
            path = os.path.join(root, "impact.json")
            with open(path, "w") as fh:
                json.dump({"schema": "testpick/99", "tests": {}}, fh)
            with self.assertRaises(MapError) as ctx:
                ImpactMap.load(path)
            self.assertIn("rebuild", str(ctx.exception))

    def test_map_without_tests_section_is_rejected(self):
        with Tmp() as root:
            path = os.path.join(root, "impact.json")
            with open(path, "w") as fh:
                json.dump({"schema": "testpick/1"}, fh)
            with self.assertRaises(MapError):
                ImpactMap.load(path)

    def test_saved_map_is_human_readable_and_sorted(self):
        with Tmp() as root:
            path = os.path.join(root, "impact.json")
            imap = ImpactMap(commit="c")
            imap.add("z_test", ["src/b.py", "src/a.py"])
            imap.add("a_test", ["src/a.py"])
            imap.save(path)
            with open(path) as fh:
                raw = json.load(fh)
            self.assertEqual(list(raw["tests"]), ["a_test", "z_test"])
            self.assertEqual(raw["tests"]["z_test"], ["src/a.py", "src/b.py"])


if __name__ == "__main__":
    unittest.main()
