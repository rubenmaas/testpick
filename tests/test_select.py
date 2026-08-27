"""Selection tests.

The fail-safe cases are the important ones. Every test named
``..._forces_full_run`` guards against the single failure mode that would make
this tool dangerous: skipping a test that would have caught a regression.
"""

import datetime
import unittest

from testpick.config import Config
from testpick.mapfile import ImpactMap
from testpick.select import ALL, NONE, SUBSET, check_map_health, select

NOW = datetime.datetime(2026, 8, 27, tzinfo=datetime.timezone.utc)


def make_map(commit="abc123", age_days=0, **tests):
    created = (NOW - datetime.timedelta(days=age_days)).isoformat(timespec="seconds")
    imap = ImpactMap(commit=commit, created_utc=created)
    for test_id, files in tests.items():
        imap.add(test_id.replace("__", "::"), files)
    return imap


class TestHappyPath(unittest.TestCase):
    def setUp(self):
        self.imap = make_map(
            test_api__test_get=["src/api.py", "src/util.py"],
            test_db__test_write=["src/db.py", "src/util.py"],
            test_ui__test_render=["src/ui.py"],
        )
        self.config = Config()

    def test_selects_only_affected_tests(self):
        d = select(["src/api.py"], self.imap, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.outcome, SUBSET)
        self.assertEqual(d.tests, ["test_api::test_get"])

    def test_shared_file_selects_both(self):
        d = select(["src/util.py"], self.imap, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.outcome, SUBSET)
        self.assertEqual(d.tests, ["test_api::test_get", "test_db::test_write"])

    def test_reports_how_many_are_skipped(self):
        d = select(["src/ui.py"], self.imap, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.saved, 2)

    def test_triggers_explain_each_file(self):
        d = select(["src/api.py"], self.imap, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.triggers["src/api.py"], ["test_api::test_get"])

    def test_no_changes_means_no_tests(self):
        d = select([], self.imap, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.outcome, NONE)

    def test_only_ignored_files_means_no_tests(self):
        d = select(["README.md", "docs/guide.md"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, NONE)
        self.assertEqual(d.tests, [])
        self.assertEqual(len(d.ignored), 2)


class TestFailSafe(unittest.TestCase):
    """Every case here must end in 'run everything'."""

    def setUp(self):
        self.imap = make_map(test_a__test_x=["src/a.py"])
        self.config = Config()

    def test_missing_map_forces_full_run(self):
        d = select(["src/a.py"], None, self.config, now=NOW)
        self.assertEqual(d.outcome, ALL)
        self.assertIn("no impact map", d.reasons[0])

    def test_empty_map_forces_full_run(self):
        d = select(["src/a.py"], ImpactMap(commit="x"), self.config, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_unknown_file_forces_full_run(self):
        # A brand new source file no test covers. Blast radius unknowable.
        d = select(["src/brand_new.py"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)
        self.assertIn("not in the impact map", d.reasons[0])

    def test_new_test_file_forces_full_run(self):
        d = select(["tests/test_brand_new.py"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_lockfile_change_forces_full_run(self):
        for path in ("poetry.lock", "package-lock.json", "go.sum", "uv.lock"):
            d = select([path], self.imap, self.config, known_commit=True, now=NOW)
            self.assertEqual(d.outcome, ALL, path)

    def test_ci_config_change_forces_full_run(self):
        d = select([".github/workflows/ci.yml"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_conftest_change_forces_full_run(self):
        d = select(["tests/conftest.py"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_dockerfile_change_forces_full_run(self):
        d = select(["Dockerfile"], self.imap, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_divergent_map_commit_forces_full_run(self):
        d = select(["src/a.py"], self.imap, self.config, known_commit=False, now=NOW)
        self.assertEqual(d.outcome, ALL)
        self.assertIn("not an ancestor", d.reasons[0])

    def test_stale_map_forces_full_run(self):
        old = make_map(age_days=30, test_a__test_x=["src/a.py"])
        d = select(["src/a.py"], old, self.config, known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)
        self.assertIn("days old", d.reasons[0])

    def test_always_run_beats_a_selectable_file(self):
        # One dangerous file in the changeset escalates the whole run.
        d = select(["src/a.py", "pyproject.toml"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_always_run_beats_an_overlapping_ignore_pattern(self):
        # requirements.txt matches *.txt (ignore) and requirements*.txt (always).
        d = select(["requirements.txt"], self.imap, self.config,
                   known_commit=True, now=NOW)
        self.assertEqual(d.outcome, ALL)

    def test_unknown_commit_state_does_not_escalate(self):
        # A shallow CI clone cannot resolve the map's commit. That alone is
        # not evidence of staleness, so it must not force a full run.
        d = select(["src/a.py"], self.imap, self.config, known_commit=None, now=NOW)
        self.assertEqual(d.outcome, SUBSET)


class TestMapHealth(unittest.TestCase):
    def test_healthy_map_has_no_complaints(self):
        imap = make_map(test_a__test_x=["src/a.py"])
        self.assertEqual(check_map_health(imap, Config(), known_commit=True, now=NOW), [])

    def test_age_check_can_be_disabled(self):
        old = make_map(age_days=999, test_a__test_x=["src/a.py"])
        config = Config(max_age_days=0)
        self.assertEqual(check_map_health(old, config, known_commit=True, now=NOW), [])

    def test_unparseable_timestamp_is_not_treated_as_stale(self):
        imap = ImpactMap({"t": {"src/a.py"}}, commit="x", created_utc="not a date")
        self.assertEqual(check_map_health(imap, Config(), known_commit=True, now=NOW), [])


class TestDecisionSerialisation(unittest.TestCase):
    def test_round_trips_to_dict(self):
        imap = make_map(test_a__test_x=["src/a.py"])
        payload = select(["src/a.py"], imap, Config(), known_commit=True, now=NOW).to_dict()
        self.assertEqual(payload["outcome"], SUBSET)
        self.assertEqual(payload["selected_count"], 1)
        self.assertIn("reasons", payload)


if __name__ == "__main__":
    unittest.main()
