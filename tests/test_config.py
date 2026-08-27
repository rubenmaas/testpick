"""Config tests, focused on the two lists that carry the safety risk."""

import json
import os
import shutil
import tempfile
import unittest

from testpick.config import Config, ConfigError


class Tmp:
    def __enter__(self):
        self.path = tempfile.mkdtemp(prefix="testpick-cfg-")
        return self.path

    def __exit__(self, *exc):
        shutil.rmtree(self.path, ignore_errors=True)


class TestDefaults(unittest.TestCase):
    def setUp(self):
        self.config = Config()

    def test_lockfiles_always_run(self):
        for path in ("poetry.lock", "package-lock.json", "Cargo.lock",
                     "go.sum", "yarn.lock", "pnpm-lock.yaml", "composer.lock"):
            self.assertIsNotNone(self.config.is_always_run(path), path)

    def test_nested_ci_config_always_runs(self):
        self.assertIsNotNone(self.config.is_always_run(".github/workflows/ci.yml"))

    def test_nested_conftest_always_runs(self):
        self.assertIsNotNone(self.config.is_always_run("tests/deep/conftest.py"))

    def test_docs_are_ignored(self):
        for path in ("README.md", "docs/guide/intro.md", "LICENSE", "CHANGELOG.md"):
            self.assertIsNotNone(self.config.is_ignored(path), path)

    def test_source_files_are_neither(self):
        for path in ("src/api.py", "lib/thing.go", "app/main.ts"):
            self.assertIsNone(self.config.is_always_run(path), path)
            self.assertIsNone(self.config.is_ignored(path), path)

    def test_requirements_txt_is_dangerous_not_ignorable(self):
        # It matches both lists; the caller checks always_run first.
        self.assertIsNotNone(self.config.is_always_run("requirements.txt"))

    def test_patterns_match_nested_paths(self):
        self.assertIsNotNone(self.config.is_ignored("a/b/c/notes.md"))


class TestLoading(unittest.TestCase):
    def test_absent_config_yields_defaults(self):
        with Tmp() as root:
            self.assertEqual(Config.load(root).always_run, Config().always_run)

    def test_loads_overrides(self):
        with Tmp() as root:
            with open(os.path.join(root, ".testpick.json"), "w") as fh:
                json.dump({"ignore": ["*.foo"], "max_age_days": 3}, fh)
            config = Config.load(root)
            self.assertEqual(config.ignore, ["*.foo"])
            self.assertEqual(config.max_age_days, 3)
            self.assertEqual(config.always_run, Config().always_run)

    def test_rejects_non_list_patterns(self):
        with Tmp() as root:
            with open(os.path.join(root, ".testpick.json"), "w") as fh:
                json.dump({"ignore": "*.md"}, fh)
            with self.assertRaises(ConfigError):
                Config.load(root)

    def test_rejects_non_integer_age(self):
        with Tmp() as root:
            with open(os.path.join(root, ".testpick.json"), "w") as fh:
                json.dump({"max_age_days": "many"}, fh)
            with self.assertRaises(ConfigError):
                Config.load(root)

    def test_rejects_invalid_json(self):
        with Tmp() as root:
            with open(os.path.join(root, ".testpick.json"), "w") as fh:
                fh.write("{broken")
            with self.assertRaises(ConfigError):
                Config.load(root)

    def test_explicit_missing_path_is_an_error(self):
        with Tmp() as root:
            with self.assertRaises(ConfigError):
                Config.load(root, os.path.join(root, "nope.json"))


if __name__ == "__main__":
    unittest.main()


class TestOwnArtifacts(unittest.TestCase):
    """testpick's own output must not escalate every run to a full one."""

    def test_impact_map_is_ignored(self):
        self.assertIsNotNone(Config().is_ignored(".testpick/impact.json"))

    def test_coverage_data_is_ignored(self):
        for path in (".coverage", ".coverage.host.1234", "out/report.lcov"):
            self.assertIsNotNone(Config().is_ignored(path), path)

    def test_the_config_file_itself_still_forces_a_full_run(self):
        # Changing ignore/always_run patterns changes what is safe to skip.
        self.assertIsNotNone(Config().is_always_run(".testpick.json"))
