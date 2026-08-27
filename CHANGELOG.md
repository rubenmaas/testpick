# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-08-27

First release.

### Added

- `testpick build` — construct an impact map from per-test coverage data.
  Adapters for coverage.py dynamic contexts, LCOV directories (using `TN:`
  test-name records) and a generic JSON format. Multiple sources merge, so a
  monorepo can feed in one map per language.
- `testpick select` — intersect a git diff with the map to choose tests.
  Output as lines, pytest node ids, JSON, or a human summary.
- `testpick stats` and `testpick explain` — inspect a map, and see why any test
  or file is connected to any other.
- Fail-safe escalation to a full run on: a missing, empty, stale or
  schema-mismatched map; a map built on a commit that is not an ancestor of
  HEAD; a changed file matching `always_run`; and any changed file the map does
  not know about.
- Exit code `10` to signal "run everything", distinct from `0` (a definite
  selection) and `3` (error).
- Configuration via `.testpick.json`, with `always_run` taking precedence over
  `ignore` so ambiguity resolves toward running more tests.
- Zero runtime dependencies; standard library only.
