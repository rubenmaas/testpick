# Contributing to testpick

## The bug report we want most

**testpick selected a subset, and a test it skipped would have failed.**

That is the only failure mode that makes this tool dangerous rather than
merely unhelpful, and it outranks every feature request. Please include:

- `testpick stats` output for the map in play
- the diff, or the list of changed files
- `testpick select ... --format json`, which carries the full reasoning
- which test was skipped and how it would have failed

Selecting *too many* tests is a performance bug. It is real, we want to know,
and it is a lower severity by design — the tool is supposed to be wrong in
that direction.

## Running the tests

```bash
PYTHONPATH=src python -m unittest discover -s tests -t . -v
```

No dependencies to install. Please keep it that way: testpick runs inside other
people's CI, where every dependency is another thing that can break a pipeline.

## The rule that governs changes to `select.py`

Any change to the selection engine must answer: *can this cause a test to be
skipped that would have failed?* If the answer is anything other than a
confident no, the change needs a new escalation path and a test named
`..._forces_full_run` that proves it.

The existing fail-safe tests in `tests/test_select.py` are the specification.
Do not weaken one to make a feature work.

## Adding a coverage adapter

1. Write it in `src/testpick/ingest.py` as `from_<kind>(target, root)`, returning
   an `ImpactMap`.
2. Run every path through `normalise_path`, which makes paths repo-relative and
   drops anything outside the repository.
3. Raise `IngestError` with a message that says how to *fix* it. The coverage.py
   adapter telling users to add `--cov-context=test` is the standard to match:
   a coverage file without per-test data is the mistake everyone makes first.
4. Register it in `_ADAPTERS` and add a default target in `DEFAULT_TARGETS`.
5. Test it with a synthetic fixture, as `tests/test_ingest.py` does — no network,
   no real test runs.

## House rules

- No runtime dependencies.
- Failing safe beats selecting well. Every time.
- Every decision carries a human-readable reason. A developer told to trust a
  tool that skips tests is owed an explanation of why each one was skipped.
