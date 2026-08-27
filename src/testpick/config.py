"""Configuration, and the defaults that decide what is safe to skip.

Two lists carry all the risk in this tool.

``always_run``
    Files whose change could affect anything: build config, lockfiles, CI
    definitions, test fixtures shared across a suite. A change here forces a
    full run. When in doubt, a pattern belongs in this list.

``ignore``
    Files whose change provably cannot affect a test result: documentation,
    licences, images. This is the *only* place testpick takes a risk on your
    behalf, so the list is short, boring, and printed in ``testpick explain``.

Every other changed file that no test is known to touch also forces a full
run. Unknown means dangerous, not irrelevant.

Patterns use :mod:`fnmatch` semantics against the repo-relative posix path,
where ``*`` crosses directory separators -- so ``*.md`` matches
``docs/guide/intro.md``.
"""

from __future__ import annotations

import fnmatch
import json
import os
from typing import Iterable, List, Optional

CONFIG_NAME = ".testpick.json"

DEFAULT_ALWAYS_RUN = [
    # Build and dependency definitions
    "pyproject.toml", "setup.py", "setup.cfg", "tox.ini", "requirements*.txt",
    "Pipfile*", "poetry.lock", "uv.lock",
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
    "go.mod", "go.sum", "Cargo.toml", "Cargo.lock",
    "Gemfile", "Gemfile.lock", "composer.json", "composer.lock",
    "pom.xml", "build.gradle*", "settings.gradle*",
    "*BUILD", "*BUILD.bazel", "*.bzl", "WORKSPACE",
    "Makefile", "CMakeLists.txt", "*.cmake",
    # Environment
    "Dockerfile*", "docker-compose*.y*ml", ".dockerignore",
    ".github/workflows/*", ".gitlab-ci.yml", "Jenkinsfile", ".circleci/*",
    # Shared test scaffolding
    "*conftest.py", "*jest.config.*", "*vitest.config.*", "*setup.cfg",
    "*.testpick.json",
]

DEFAULT_IGNORE = [
    "*.md", "*.rst", "*.txt", "docs/*", "LICENSE*", "COPYING*", "NOTICE*",
    "AUTHORS*", "CHANGELOG*", "CONTRIBUTORS*", ".gitignore", ".gitattributes",
    "*.png", "*.jpg", "*.jpeg", "*.gif", "*.svg", "*.ico", "*.pdf",
    # testpick's own artifacts. The impact map is committed in many setups and
    # would otherwise appear in every diff as an unknown file, escalating every
    # run to a full one. It cannot affect a test result.
    ".testpick/*", ".coverage*", "*.lcov", "*.info",
]

# requirements.txt matches both *.txt (ignore) and requirements*.txt
# (always_run). always_run is checked first, so the safe rule wins.

DEFAULT_MAX_AGE_DAYS = 14


class Config:
    """Resolved settings for a run."""

    def __init__(
        self,
        always_run: Optional[Iterable[str]] = None,
        ignore: Optional[Iterable[str]] = None,
        max_age_days: Optional[int] = None,
        map_path: str = ".testpick/impact.json",
    ):
        self.always_run: List[str] = list(
            DEFAULT_ALWAYS_RUN if always_run is None else always_run)
        self.ignore: List[str] = list(DEFAULT_IGNORE if ignore is None else ignore)
        self.max_age_days = DEFAULT_MAX_AGE_DAYS if max_age_days is None else max_age_days
        self.map_path = map_path

    # -- classification --------------------------------------------------

    def is_always_run(self, path: str) -> Optional[str]:
        """The pattern that forces a full run for this path, if any."""
        return _first_match(path, self.always_run)

    def is_ignored(self, path: str) -> Optional[str]:
        """The pattern marking this path irrelevant, if any.

        Checked only after ``is_always_run``, so an overlap resolves toward
        running more tests rather than fewer.
        """
        return _first_match(path, self.ignore)

    def to_dict(self) -> dict:
        return {
            "always_run": self.always_run,
            "ignore": self.ignore,
            "max_age_days": self.max_age_days,
            "map_path": self.map_path,
        }

    # -- loading ----------------------------------------------------------

    @classmethod
    def load(cls, root: str, explicit: Optional[str] = None) -> "Config":
        path = explicit or os.path.join(root, CONFIG_NAME)
        if not os.path.exists(path):
            if explicit:
                raise ConfigError("no config file at {}".format(path))
            return cls()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except OSError as exc:
            raise ConfigError("cannot read {}: {}".format(path, exc))
        except json.JSONDecodeError as exc:
            raise ConfigError("{} is not valid JSON: {}".format(path, exc))
        if not isinstance(raw, dict):
            raise ConfigError("{} should contain a JSON object".format(path))

        for key in ("always_run", "ignore"):
            if key in raw and not isinstance(raw[key], list):
                raise ConfigError("{}: {!r} should be a list of patterns".format(path, key))
        if "max_age_days" in raw and not isinstance(raw["max_age_days"], int):
            raise ConfigError("{}: 'max_age_days' should be an integer".format(path))

        return cls(
            always_run=raw.get("always_run"),
            ignore=raw.get("ignore"),
            max_age_days=raw.get("max_age_days"),
            map_path=raw.get("map_path", ".testpick/impact.json"),
        )


class ConfigError(RuntimeError):
    """Raised when a config file is unreadable or malformed."""


def _first_match(path: str, patterns: Iterable[str]) -> Optional[str]:
    base = path.rsplit("/", 1)[-1]
    for pattern in patterns:
        if fnmatch.fnmatch(path, pattern) or fnmatch.fnmatch(base, pattern):
            return pattern
    return None
