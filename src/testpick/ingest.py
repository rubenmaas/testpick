"""Turn per-test coverage output into an impact map.

testpick never runs your tests and never parses your language. It reads
coverage data your test runner already knows how to emit, which is what makes
it work the same way for Python, JavaScript, Go, Java, Rust or a monorepo
containing all five.

Three sources:

``coverage``
    A coverage.py data file recorded with dynamic contexts
    (``pytest --cov --cov-context=test``). Read directly with sqlite3.
``lcov``
    A directory of ``.info`` files. LCOV carries a ``TN:`` (test name) record,
    so a single file can hold many tests; when ``TN:`` is empty the file's own
    name is used as the test id.
``json``
    ``{"test id": ["file", ...]}``. The escape hatch: any runner that can be
    coaxed into reporting what each test touched can feed testpick this.

Only the *file* granularity is kept. Line-level impact analysis is more
precise in theory and far more fragile in practice -- a moved line invalidates
it -- and file granularity is what makes the map survive ordinary refactors.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from .mapfile import ImpactMap

# coverage.py appends a phase to dynamic contexts: "test_x|run", "test_x|setup".
_CONTEXT_PHASE = re.compile(r"\|(run|setup|teardown)$")


class IngestError(RuntimeError):
    """Raised when a coverage source cannot be read or carries no per-test data."""


def normalise_path(path: str, root: str) -> Optional[str]:
    """Make a coverage path repo-relative and posix-style.

    Coverage tools emit absolute paths, ``./`` prefixes and Windows
    separators interchangeably. Anything landing outside the repository is
    dropped: site-packages and the standard library are not files anyone is
    going to change in a pull request.
    """
    if not path:
        return None
    cleaned = path.replace("\\", "/")
    try:
        abs_path = os.path.realpath(os.path.join(root, cleaned))
        rel = os.path.relpath(abs_path, os.path.realpath(root))
    except (OSError, ValueError):
        return None
    rel = rel.replace(os.sep, "/")
    if rel.startswith("../") or rel == ".." or os.path.isabs(rel):
        return None
    return rel


def clean_context(context: str) -> Optional[str]:
    """Strip coverage.py's phase suffix; drop the empty (aggregate) context."""
    if not context:
        return None
    return _CONTEXT_PHASE.sub("", context).strip() or None


# -- coverage.py --------------------------------------------------------


def from_coverage(data_file: str, root: str) -> ImpactMap:
    """Read a coverage.py SQLite database recorded with dynamic contexts."""
    if not os.path.exists(data_file):
        raise IngestError("no coverage data file at {}".format(data_file))
    try:
        conn = sqlite3.connect("file:{}?mode=ro".format(data_file), uri=True)
    except sqlite3.Error as exc:
        raise IngestError("cannot open {}: {}".format(data_file, exc))

    imap = ImpactMap()
    try:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
        if "context" not in tables or "file" not in tables:
            raise IngestError(
                "{} is not a coverage.py data file (no context/file tables)".format(data_file))
        # coverage 6+ stores line_bits; older versions stored a line table.
        # Either way we only need distinct (context, file) pairs.
        pair_tables = [t for t in ("line_bits", "line", "arc") if t in tables]
        if not pair_tables:
            raise IngestError("{} holds no coverage rows".format(data_file))
        seen_any_context = False
        for table in pair_tables:
            query = (
                "SELECT DISTINCT c.context, f.path "
                "FROM {t} b JOIN context c ON c.id = b.context_id "
                "JOIN file f ON f.id = b.file_id".format(t=table)
            )
            try:
                rows = list(conn.execute(query))
            except sqlite3.Error:
                continue
            for context, path in rows:
                test_id = clean_context(context)
                if test_id is None:
                    continue
                seen_any_context = True
                rel = normalise_path(path, root)
                if rel:
                    imap.add(test_id, [rel])
            if imap.tests:
                break
    finally:
        conn.close()

    if not imap.tests:
        if seen_any_context:
            raise IngestError(
                "{} has per-test contexts, but none of the covered files are inside "
                "{}. Check that --root points at the repository the tests import "
                "from.".format(data_file, root)
            )
        raise IngestError(
            "{} has no per-test contexts, only aggregate coverage. Record it with "
            "dynamic contexts, e.g. 'pytest --cov=. --cov-context=test'.".format(data_file)
        )
    return imap


# -- LCOV ---------------------------------------------------------------


def from_lcov(target: str, root: str) -> ImpactMap:
    """Read one ``.info`` file, or every ``.info`` file in a directory."""
    files: List[str] = []
    if os.path.isdir(target):
        for dirpath, _dirnames, filenames in os.walk(target):
            for fn in sorted(filenames):
                if fn.endswith((".info", ".lcov")):
                    files.append(os.path.join(dirpath, fn))
    elif os.path.exists(target):
        files.append(target)
    if not files:
        raise IngestError("no .info or .lcov files found at {}".format(target))

    imap = ImpactMap()
    for path in files:
        fallback_id = os.path.splitext(os.path.basename(path))[0]
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh:
                _parse_lcov(fh, imap, root, fallback_id)
        except OSError as exc:
            raise IngestError("cannot read {}: {}".format(path, exc))

    if not imap.tests:
        raise IngestError("no usable records in the LCOV data at {}".format(target))
    return imap


def _parse_lcov(lines: Iterable[str], imap: ImpactMap, root: str, fallback_id: str) -> None:
    current_test = fallback_id
    for raw in lines:
        line = raw.strip()
        if line.startswith("TN:"):
            name = line[3:].strip()
            current_test = name or fallback_id
        elif line.startswith("SF:"):
            rel = normalise_path(line[3:].strip(), root)
            if rel:
                imap.add(current_test, [rel])
        elif line == "end_of_record":
            current_test = fallback_id


# -- generic JSON --------------------------------------------------------


def from_json(path: str, root: str) -> ImpactMap:
    """Read ``{"test id": ["file", ...]}`` written by anything at all."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        raise IngestError("no file at {}".format(path))
    except OSError as exc:
        raise IngestError("cannot read {}: {}".format(path, exc))
    except json.JSONDecodeError as exc:
        raise IngestError("{} is not valid JSON: {}".format(path, exc))

    if isinstance(raw, dict) and isinstance(raw.get("tests"), dict):
        raw = raw["tests"]
    if not isinstance(raw, dict):
        raise IngestError(
            "{} should be an object of test id -> list of files".format(path))

    imap = ImpactMap()
    for test_id, files in raw.items():
        if not isinstance(files, list):
            raise IngestError("{}: value for {!r} is not a list".format(path, test_id))
        rels = [r for r in (normalise_path(str(f), root) for f in files) if r]
        if rels:
            imap.add(str(test_id), rels)
    if not imap.tests:
        raise IngestError("{} produced no usable test entries".format(path))
    return imap


_ADAPTERS: Dict[str, Callable[[str, str], ImpactMap]] = {
    "coverage": from_coverage,
    "lcov": from_lcov,
    "json": from_json,
}

DEFAULT_TARGETS = {
    "coverage": ".coverage",
    "lcov": "coverage",
    "json": "testpick-input.json",
}


def parse_source(spec: str) -> Tuple[str, str]:
    """Split ``kind:path`` into its parts, applying the per-kind default path."""
    if ":" in spec:
        kind, _, target = spec.partition(":")
    else:
        kind, target = spec, ""
    kind = kind.strip().lower()
    if kind not in _ADAPTERS:
        raise IngestError(
            "unknown coverage source {!r}; expected one of: {}".format(
                kind, ", ".join(sorted(_ADAPTERS)))
        )
    return kind, (target.strip() or DEFAULT_TARGETS[kind])


def ingest(spec: str, root: str) -> ImpactMap:
    """Read one ``kind:path`` coverage source into an impact map."""
    kind, target = parse_source(spec)
    return _ADAPTERS[kind](target, root)
