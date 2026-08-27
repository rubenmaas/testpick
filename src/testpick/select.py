"""Decide which tests a change can affect.

The whole tool lives or dies on one property: **if testpick is not certain a
test is unaffected, that test runs.** A selector that silently skips a test
which would have failed is worse than no selector at all, because it converts
a red build into a green one and nobody finds out until production.

So the engine is default-deny. Every changed file must be accounted for by one
of three explanations, and anything unaccounted for escalates the whole run:

1. it matches ``always_run``            -> run everything
2. it matches ``ignore``                -> contributes nothing
3. the map knows which tests touch it   -> those tests are selected
4. anything else                        -> run everything

Plus the escalations that have nothing to do with individual files: a missing
map, a stale map, a map built on a commit this checkout has never seen.
"""

from __future__ import annotations

import datetime
from typing import Dict, List, Optional, Sequence, Set

from .config import Config
from .mapfile import ImpactMap

ALL = "all"
SUBSET = "subset"
NONE = "none"


class Decision:
    """What to run, and the full reasoning that led there.

    ``reasons`` is not decoration. A developer who is told to trust a tool that
    skips tests deserves to see exactly why each test was skipped, and a
    maintainer debugging a miss needs it to file a usable bug.
    """

    def __init__(
        self,
        outcome: str,
        tests: Optional[Sequence[str]] = None,
        reasons: Optional[Sequence[str]] = None,
        changed: Optional[Sequence[str]] = None,
        triggers: Optional[Dict[str, List[str]]] = None,
        ignored: Optional[Sequence[str]] = None,
        total_tests: int = 0,
    ):
        self.outcome = outcome
        self.tests = sorted(tests or ())
        self.reasons = list(reasons or ())
        self.changed = sorted(changed or ())
        self.triggers = triggers or {}
        self.ignored = sorted(ignored or ())
        self.total_tests = total_tests

    @property
    def run_everything(self) -> bool:
        return self.outcome == ALL

    @property
    def saved(self) -> Optional[int]:
        """How many known tests are being skipped, if that is knowable."""
        if self.outcome == ALL or not self.total_tests:
            return None
        return max(0, self.total_tests - len(self.tests))

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "tests": self.tests,
            "selected_count": len(self.tests),
            "total_tests": self.total_tests,
            "skipped_count": self.saved,
            "changed_files": self.changed,
            "ignored_files": self.ignored,
            "triggers": {k: sorted(v) for k, v in sorted(self.triggers.items())},
            "reasons": self.reasons,
        }


def _parse_created(created_utc: Optional[str]) -> Optional[datetime.datetime]:
    if not created_utc:
        return None
    try:
        text = created_utc.replace("Z", "+00:00")
        parsed = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def check_map_health(
    imap: Optional[ImpactMap],
    config: Config,
    known_commit: Optional[bool] = None,
    now: Optional[datetime.datetime] = None,
) -> List[str]:
    """Reasons the map cannot be trusted. Empty list means it can.

    ``known_commit`` is whether the commit the map was built at exists in this
    checkout and is an ancestor of HEAD. ``None`` means the caller could not
    determine it, which is itself not a reason to escalate -- a shallow CI
    clone legitimately cannot answer it.
    """
    reasons: List[str] = []
    if imap is None:
        return ["no impact map is available"]
    if not imap.tests:
        return ["the impact map is empty"]

    if known_commit is False:
        reasons.append(
            "the map was built at commit {} which is not an ancestor of HEAD, so it "
            "describes a different history".format((imap.commit or "?")[:12])
        )

    if config.max_age_days > 0:
        created = _parse_created(imap.created_utc)
        if created is not None:
            now = now or datetime.datetime.now(datetime.timezone.utc)
            age = (now - created).days
            if age > config.max_age_days:
                reasons.append(
                    "the map is {} days old (limit {}); coverage has probably moved "
                    "since".format(age, config.max_age_days)
                )
    return reasons


def select(
    changed: Sequence[str],
    imap: Optional[ImpactMap],
    config: Config,
    known_commit: Optional[bool] = None,
    now: Optional[datetime.datetime] = None,
) -> Decision:
    """Choose the tests to run for a set of changed files."""
    changed = sorted({c.replace("\\", "/") for c in changed if c})

    health = check_map_health(imap, config, known_commit=known_commit, now=now)
    if health:
        return Decision(ALL, reasons=health, changed=changed,
                        total_tests=len(imap) if imap else 0)

    assert imap is not None  # guaranteed by check_map_health
    total = len(imap)

    if not changed:
        return Decision(
            NONE, reasons=["nothing changed between the two revisions"],
            changed=changed, total_tests=total,
        )

    selected: Set[str] = set()
    triggers: Dict[str, List[str]] = {}
    ignored: List[str] = []
    reasons: List[str] = []
    covered = imap.covered_files

    for path in changed:
        pattern = config.is_always_run(path)
        if pattern:
            return Decision(
                ALL,
                reasons=["{} matches always_run pattern {!r}".format(path, pattern)],
                changed=changed, total_tests=total,
            )

    for path in changed:
        if path in covered:
            hits = imap.tests_touching(path)
            selected.update(hits)
            triggers[path] = sorted(hits)
            continue

        pattern = config.is_ignored(path)
        if pattern:
            ignored.append(path)
            continue

        # Not covered, not ignored: a new file, an untested file, or a gap in
        # the coverage data. We cannot tell which, so we do not guess.
        return Decision(
            ALL,
            reasons=[
                "{} is not in the impact map and not matched by any ignore pattern, "
                "so its blast radius is unknown".format(path)
            ],
            changed=changed, total_tests=total,
        )

    if ignored:
        reasons.append(
            "{} changed file(s) matched ignore patterns and were treated as "
            "irrelevant".format(len(ignored))
        )

    if not selected:
        reasons.insert(0, "no test in the map touches any changed file")
        return Decision(NONE, reasons=reasons, changed=changed,
                        triggers=triggers, ignored=ignored, total_tests=total)

    reasons.insert(0, "{} of {} known tests touch the changed files".format(
        len(selected), total))
    return Decision(SUBSET, tests=selected, reasons=reasons, changed=changed,
                    triggers=triggers, ignored=ignored, total_tests=total)
