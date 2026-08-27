"""The impact map: which source files each test actually executed.

The map is a plain JSON document so it can be diffed, inspected and checked
into CI artifacts. ``.json.gz`` is read and written transparently, because on
a large repository the uncompressed map gets unwieldy.

The map records the commit it was built at. Selection needs that: a map built
on a divergent branch describes a codebase that no longer exists, and acting
on it would silently skip tests.
"""

from __future__ import annotations

import gzip
import io
import json
import os
from typing import Dict, Iterable, List, Optional, Set

SCHEMA = "testpick/1"


class MapError(RuntimeError):
    """Raised when a map cannot be read or is not a map we understand."""


class ImpactMap:
    """Test id -> the set of source files that test executed."""

    def __init__(
        self,
        tests: Optional[Dict[str, Set[str]]] = None,
        commit: Optional[str] = None,
        created_utc: Optional[str] = None,
        sources: Optional[Iterable[str]] = None,
    ):
        self.tests: Dict[str, Set[str]] = {
            k: set(v) for k, v in (tests or {}).items()
        }
        self.commit = commit
        self.created_utc = created_utc
        self._reverse: Optional[Dict[str, Set[str]]] = None
        self._extra_sources: Set[str] = set(sources or ())

    # -- construction ---------------------------------------------------

    def add(self, test_id: str, files: Iterable[str]) -> None:
        bucket = self.tests.setdefault(test_id, set())
        bucket.update(f for f in files if f)
        self._reverse = None

    def merge(self, other: "ImpactMap") -> None:
        for test_id, files in other.tests.items():
            self.add(test_id, files)
        self._extra_sources.update(other._extra_sources)

    # -- queries --------------------------------------------------------

    @property
    def reverse(self) -> Dict[str, Set[str]]:
        """Source file -> the tests that executed it."""
        if self._reverse is None:
            rev: Dict[str, Set[str]] = {}
            for test_id, files in self.tests.items():
                for f in files:
                    rev.setdefault(f, set()).add(test_id)
            self._reverse = rev
        return self._reverse

    @property
    def covered_files(self) -> Set[str]:
        return set(self.reverse.keys()) | self._extra_sources

    def tests_touching(self, path: str) -> Set[str]:
        return set(self.reverse.get(path, ()))

    def files_for(self, test_id: str) -> Set[str]:
        return set(self.tests.get(test_id, ()))

    def __len__(self) -> int:
        return len(self.tests)

    def __bool__(self) -> bool:
        return bool(self.tests)

    # -- persistence -----------------------------------------------------

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "created_utc": self.created_utc,
            "commit": self.commit,
            "test_count": len(self.tests),
            "file_count": len(self.covered_files),
            "tests": {k: sorted(v) for k, v in sorted(self.tests.items())},
        }

    def save(self, path: str) -> None:
        payload = json.dumps(self.to_dict(), indent=1, sort_keys=False)
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        if path.endswith(".gz"):
            with gzip.open(path, "wt", encoding="utf-8") as fh:
                fh.write(payload)
        else:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(payload)

    @classmethod
    def load(cls, path: str) -> "ImpactMap":
        try:
            if path.endswith(".gz"):
                with gzip.open(path, "rt", encoding="utf-8") as fh:
                    raw = json.load(fh)
            else:
                with open(path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
        except FileNotFoundError:
            raise MapError("no impact map at {} - run 'testpick build' first".format(path))
        except (OSError, gzip.BadGzipFile) as exc:
            raise MapError("cannot read {}: {}".format(path, exc))
        except json.JSONDecodeError as exc:
            raise MapError("{} is not valid JSON: {}".format(path, exc))

        if not isinstance(raw, dict):
            raise MapError("{} is not an impact map".format(path))
        schema = raw.get("schema")
        if schema != SCHEMA:
            raise MapError(
                "{} has schema {!r}, this testpick understands {!r}; rebuild the map".format(
                    path, schema, SCHEMA)
            )
        tests = raw.get("tests")
        if not isinstance(tests, dict):
            raise MapError("{} has no usable 'tests' section".format(path))
        return cls(
            tests={k: set(v) for k, v in tests.items() if isinstance(v, list)},
            commit=raw.get("commit"),
            created_utc=raw.get("created_utc"),
        )
