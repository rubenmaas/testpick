"""The small amount of git testpick needs: what changed, and where we are."""

from __future__ import annotations

import subprocess
from typing import List, Optional, Sequence, Tuple


class VcsError(RuntimeError):
    """Raised when git cannot answer a question testpick needs answered."""


def _git(root: str, args: Sequence[str], check: bool = True) -> str:
    try:
        proc = subprocess.run(
            ["git", "-C", root] + list(args),
            capture_output=True, text=True, timeout=120,
        )
    except FileNotFoundError:
        raise VcsError("git is not installed or not on PATH")
    except (OSError, subprocess.SubprocessError) as exc:
        raise VcsError("git failed: {}".format(exc))
    if proc.returncode != 0:
        if check:
            raise VcsError((proc.stderr or proc.stdout).strip() or "git failed")
        return ""
    return proc.stdout


def is_repo(root: str) -> bool:
    return _git(root, ["rev-parse", "--git-dir"], check=False).strip() != ""


def head_commit(root: str) -> Optional[str]:
    out = _git(root, ["rev-parse", "HEAD"], check=False).strip()
    return out or None


def resolve(root: str, ref: str) -> str:
    out = _git(root, ["rev-parse", "--verify", "{}^{{commit}}".format(ref)], check=False).strip()
    if not out:
        raise VcsError("no such git ref: {}".format(ref))
    return out


def is_ancestor(root: str, ancestor: str, descendant: str = "HEAD") -> bool:
    try:
        proc = subprocess.run(
            ["git", "-C", root, "merge-base", "--is-ancestor", ancestor, descendant],
            capture_output=True, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def commit_exists(root: str, commit: str) -> bool:
    return bool(_git(root, ["rev-parse", "--verify", "-q", "{}^{{commit}}".format(commit)],
                     check=False).strip())


def changed_files(root: str, base: str, head: str = "HEAD",
                  include_uncommitted: bool = False) -> List[str]:
    """Files that differ between ``base`` and ``head``.

    Uses three-dot semantics, so the comparison is against the merge base.
    That is what a pull request actually changes: commits that landed on the
    base branch since you forked are not your changes and must not drag extra
    tests into the selection.

    Renames are reported as both the old and the new path. The new path will
    not be in the impact map, which correctly forces a full run.
    """
    out = _git(root, ["diff", "--name-only", "-M", "{}...{}".format(base, head)])
    files = {line.strip() for line in out.splitlines() if line.strip()}
    if include_uncommitted:
        files.update(
            line.strip() for line in
            _git(root, ["diff", "--name-only", "-M", "HEAD"]).splitlines() if line.strip()
        )
        files.update(
            line.strip() for line in
            _git(root, ["ls-files", "--others", "--exclude-standard"]).splitlines()
            if line.strip()
        )
    return sorted(f.replace("\\", "/") for f in files)
