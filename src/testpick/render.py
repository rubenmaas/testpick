"""Output formats.

``lines``   one test id per line -- the default, pipe it anywhere
``pytest``  space separated node ids for ``pytest $(...)``
``json``    the full decision including every reason
``human``   a summary for a terminal
"""

from __future__ import annotations

import json
import os
import sys
from typing import Optional

from .mapfile import ImpactMap
from .select import ALL, NONE, SUBSET, Decision

FORMATS = ("lines", "pytest", "json", "human")


def supports_colour(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    return hasattr(stream, "isatty") and stream.isatty()


def render_selection(decision: Decision, fmt: str, colour: bool = False) -> str:
    if fmt == "json":
        return json.dumps(decision.to_dict(), indent=2)
    if fmt == "human":
        return render_human(decision, colour=colour)
    if fmt == "pytest":
        return " ".join(decision.tests)
    return "\n".join(decision.tests)


def render_human(decision: Decision, colour: bool = False) -> str:
    bold = "\033[1m" if colour else ""
    dim = "\033[2m" if colour else ""
    green = "\033[32m" if colour else ""
    yellow = "\033[33m" if colour else ""
    reset = "\033[0m" if colour else ""

    if decision.outcome == ALL:
        head = "{}run everything{}".format(yellow, reset)
    elif decision.outcome == NONE:
        head = "{}no tests affected{}".format(green, reset)
    else:
        head = "{}run {} of {} tests{}".format(
            green, len(decision.tests), decision.total_tests, reset)

    lines = ["{}testpick{}  {}".format(bold, reset, head), ""]
    for reason in decision.reasons:
        lines.append("  - {}".format(reason))
    if decision.changed:
        lines.append("")
        lines.append("  {}{} changed file(s){}".format(dim, len(decision.changed), reset))
        for path in decision.changed[:10]:
            hits = decision.triggers.get(path)
            if path in decision.ignored:
                note = "{}ignored{}".format(dim, reset)
            elif hits is None:
                note = ""
            elif hits:
                note = "{}{} test(s){}".format(dim, len(hits), reset)
            else:
                note = "{}no tests{}".format(dim, reset)
            lines.append("    {} {}".format(path, note).rstrip())
        if len(decision.changed) > 10:
            lines.append("    {}... and {} more{}".format(
                dim, len(decision.changed) - 10, reset))
    saved = decision.saved
    if decision.outcome == SUBSET and saved:
        lines.append("")
        lines.append("  {} test(s) skipped".format(saved))
    lines.append("")
    return "\n".join(lines)


def render_stats(imap: ImpactMap, map_path: str) -> str:
    files = imap.covered_files
    per_test = [len(v) for v in imap.tests.values()] or [0]
    per_file = [len(v) for v in imap.reverse.values()] or [0]
    widest = sorted(imap.reverse.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:5]

    lines = [
        "testpick impact map",
        "  path          {}".format(map_path),
        "  built at      {}".format(imap.commit or "unknown commit"),
        "  created       {}".format(imap.created_utc or "unknown"),
        "  tests         {:,}".format(len(imap.tests)),
        "  source files  {:,}".format(len(files)),
        "  files/test    min {}, max {}, mean {:.1f}".format(
            min(per_test), max(per_test), sum(per_test) / len(per_test)),
        "  tests/file    min {}, max {}, mean {:.1f}".format(
            min(per_file), max(per_file), sum(per_file) / len(per_file)),
    ]
    if widest:
        lines.append("")
        lines.append("  most-depended-on files (changing these runs the most tests)")
        for path, tests in widest:
            lines.append("    {:>5}  {}".format(len(tests), path))
    lines.append("")
    return "\n".join(lines)


def render_explain(imap: ImpactMap, target: str) -> str:
    """Explain a test or a file: what it touches, or what touches it."""
    if target in imap.tests:
        files = sorted(imap.files_for(target))
        lines = ["test  {}".format(target),
                 "touches {} source file(s):".format(len(files))]
        lines += ["  {}".format(f) for f in files]
        lines.append("")
        lines.append("A change to any of these selects this test.")
        return "\n".join(lines) + "\n"

    tests = sorted(imap.tests_touching(target))
    if tests:
        lines = ["file  {}".format(target),
                 "touched by {} test(s):".format(len(tests))]
        lines += ["  {}".format(t) for t in tests]
        lines.append("")
        lines.append("A change to this file selects exactly these tests.")
        return "\n".join(lines) + "\n"

    return (
        "{!r} is neither a test nor a covered file in this map.\n\n"
        "If it is a source file, no test in the map executes it -- so changing it "
        "forces a full run rather than a selection, unless it matches an ignore "
        "pattern.\n".format(target)
    )
