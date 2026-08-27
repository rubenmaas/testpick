"""Command line entry point for testpick."""

from __future__ import annotations

import argparse
import datetime
import os
import sys
from typing import List, Optional, Sequence

from . import __version__
from .config import Config, ConfigError
from .ingest import IngestError, ingest
from .mapfile import ImpactMap, MapError
from .render import FORMATS, render_explain, render_selection, render_stats, supports_colour
from .select import ALL, NONE, SUBSET, select
from .vcs import VcsError, changed_files, commit_exists, head_commit, is_ancestor, is_repo

EXIT_SELECTED = 0    # a definite selection (subset, or nothing to run)
EXIT_RUN_ALL = 10    # testpick could not narrow it down -- run the full suite
EXIT_ERROR = 3

_EPILOG = """\
typical CI use:

  testpick build --from coverage:.coverage --output .testpick/impact.json
  testpick select --since origin/main --format pytest > selected.txt || FULL=1
  if [ -n "$FULL" ]; then pytest; else pytest $(cat selected.txt); fi

exit codes for 'select':
   0  a selection was made -- run exactly what was printed (possibly nothing)
  10  testpick could not narrow it down -- run the whole suite
   3  testpick could not run
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="testpick",
        description=(
            "Run only the tests your change can actually break, using coverage "
            "data your test runner already produces. Language agnostic, and it "
            "runs the whole suite whenever it cannot prove a test is safe to skip."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version="testpick {}".format(__version__))
    sub = p.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", default=".", help="repository root (default: .)")
    common.add_argument("--map", dest="map_path", default=None,
                        help="impact map path (default: .testpick/impact.json)")
    common.add_argument("--config", default=None, help="path to a .testpick.json")

    b = sub.add_parser("build", parents=[common],
                       help="build an impact map from per-test coverage data")
    b.add_argument("--from", dest="sources", action="append", required=True,
                   metavar="KIND:PATH",
                   help="coverage source: coverage:.coverage | lcov:DIR | json:FILE "
                        "(repeatable, results are merged)")
    b.add_argument("--output", "-o", default=None,
                   help="where to write the map (default: the --map path)")

    s = sub.add_parser("select", parents=[common],
                       help="choose the tests affected by a change")
    s.add_argument("--since", default=None, metavar="REF",
                   help="compare against this git ref (e.g. origin/main)")
    s.add_argument("--changed-file", action="append", default=[], metavar="PATH",
                   help="a changed path, bypassing git (repeatable)")
    s.add_argument("--changed-from", default=None, metavar="FILE",
                   help="read changed paths from a file, one per line, or - for stdin")
    s.add_argument("--include-uncommitted", action="store_true",
                   help="also count working tree and untracked changes")
    s.add_argument("--format", "-f", default="lines", choices=FORMATS,
                   help="output format (default: lines)")
    s.add_argument("--no-color", action="store_true", help="disable colour")

    st = sub.add_parser("stats", parents=[common], help="summarise an impact map")

    e = sub.add_parser("explain", parents=[common],
                       help="show what a test touches, or what touches a file")
    e.add_argument("target", help="a test id or a source file path")

    return p


def _resolve_map_path(args, config: Config) -> str:
    if args.map_path:
        return args.map_path
    return os.path.join(args.root, config.map_path)


def _load_config(args) -> Config:
    config = Config.load(args.root, args.config)
    return config


def _read_changed_from(spec: str) -> List[str]:
    if spec == "-":
        return [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]
    with open(spec, "r", encoding="utf-8") as fh:
        return [ln.strip() for ln in fh.read().splitlines() if ln.strip()]


def cmd_build(args) -> int:
    config = _load_config(args)
    combined = ImpactMap()
    for spec in args.sources:
        part = ingest(spec, args.root)
        combined.merge(part)
        print("testpick: {} -> {} test(s), {} file(s)".format(
            spec, len(part), len(part.covered_files)), file=sys.stderr)

    combined.commit = head_commit(args.root) if is_repo(args.root) else None
    combined.created_utc = datetime.datetime.now(datetime.timezone.utc).isoformat(
        timespec="seconds")

    out = args.output or _resolve_map_path(args, config)
    combined.save(out)
    print("testpick: wrote {} ({} tests, {} files, commit {})".format(
        out, len(combined), len(combined.covered_files),
        (combined.commit or "unknown")[:12]))
    return EXIT_SELECTED


def cmd_select(args) -> int:
    config = _load_config(args)
    map_path = _resolve_map_path(args, config)

    try:
        imap: Optional[ImpactMap] = ImpactMap.load(map_path)
    except MapError as exc:
        # A missing or unusable map is not an error: it means run everything.
        print("testpick: {}".format(exc), file=sys.stderr)
        imap = None

    changed: List[str] = list(args.changed_file)
    if args.changed_from:
        changed += _read_changed_from(args.changed_from)

    known_commit: Optional[bool] = None
    if not changed:
        if not args.since:
            print("testpick: give --since REF, --changed-file or --changed-from",
                  file=sys.stderr)
            return EXIT_ERROR
        if not is_repo(args.root):
            print("testpick: {} is not a git repository; use --changed-file".format(args.root),
                  file=sys.stderr)
            return EXIT_ERROR
        changed = changed_files(args.root, args.since,
                                include_uncommitted=args.include_uncommitted)

    if imap is not None and imap.commit and is_repo(args.root):
        known_commit = (commit_exists(args.root, imap.commit)
                        and is_ancestor(args.root, imap.commit, "HEAD"))
        if not commit_exists(args.root, imap.commit):
            # A shallow CI clone genuinely cannot answer this. Do not punish it.
            known_commit = None

    decision = select(changed, imap, config, known_commit=known_commit)

    colour = supports_colour() and not args.no_color
    rendered = render_selection(decision, args.format, colour=colour)
    if rendered:
        print(rendered)
    elif args.format == "human":
        print(render_selection(decision, "human", colour=colour))

    if decision.outcome == ALL:
        if args.format != "human":
            for reason in decision.reasons:
                print("testpick: running everything - {}".format(reason), file=sys.stderr)
        return EXIT_RUN_ALL
    return EXIT_SELECTED


def cmd_stats(args) -> int:
    config = _load_config(args)
    map_path = _resolve_map_path(args, config)
    imap = ImpactMap.load(map_path)
    print(render_stats(imap, map_path))
    return EXIT_SELECTED


def cmd_explain(args) -> int:
    config = _load_config(args)
    map_path = _resolve_map_path(args, config)
    imap = ImpactMap.load(map_path)
    print(render_explain(imap, args.target), end="")
    return EXIT_SELECTED


_COMMANDS = {
    "build": cmd_build,
    "select": cmd_select,
    "stats": cmd_stats,
    "explain": cmd_explain,
}


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _COMMANDS[args.command](args)
    except (IngestError, MapError, ConfigError, VcsError) as exc:
        print("testpick: {}".format(exc), file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print("testpick: {}".format(exc), file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
