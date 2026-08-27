"""testpick - run only the tests your change can actually break.

testpick builds an *impact map* from per-test coverage data your runner
already produces, then intersects that map with a git diff to choose the tests
a change can affect. It does not parse your language, so it works the same for
Python, JavaScript, Go, Java or a monorepo containing all of them.

Its governing property is failing safe: whenever testpick cannot prove a test
is unaffected -- an unknown file, a stale map, a missing map -- it says run
everything. A selector that silently skips a failing test turns a red build
green, which is a far worse outcome than a slow build.

    from testpick import Config, ImpactMap, select

    decision = select(["src/api.py"], ImpactMap.load(".testpick/impact.json"), Config())
    if decision.run_everything:
        ...
    else:
        run(decision.tests)
"""

from .config import Config, ConfigError
from .ingest import IngestError, ingest
from .mapfile import ImpactMap, MapError
from .select import ALL, NONE, SUBSET, Decision, select
from .vcs import VcsError, changed_files

__version__ = "0.1.0"

__all__ = [
    "ALL", "NONE", "SUBSET",
    "Config", "ConfigError", "Decision", "ImpactMap", "IngestError", "MapError",
    "VcsError", "changed_files", "ingest", "select", "__version__",
]
