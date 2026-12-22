"""Read-only git commands: git from an absolute PATH entry, an argument list, a timeout, and no
external diff or textconv programs."""

import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

TIMEOUT = 300
HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
REGULAR_FILE = ("100644", "100755")


class GitError(Exception):
    pass


@dataclass(frozen=True)
class Change:
    """A file in `git diff --raw`."""

    status: str  # A, C, D, M, R or T
    old: str  # the path on the old side
    path: str  # the path on the new side
    mode: str  # on the new side; 000000 when deleted


def git(repo: Path, *args: str, ok: tuple[int, ...] = (0,)) -> bytes:
    # Only absolute PATH entries: a relative one such as "." would run a `git` from the
    # repository being checked.
    entries = os.environ.get("PATH", os.defpath).split(os.pathsep)
    executable = shutil.which("git", path=os.pathsep.join(filter(os.path.isabs, entries)))
    if not executable:
        raise GitError("git was not found on PATH")
    # A partial clone must not fetch missing objects, and nothing may ask for a password.
    env = os.environ | {"GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"}
    try:
        result = subprocess.run(
            [executable, "-C", str(repo), "--no-pager", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"could not run git: {exc}") from exc
    if result.returncode not in ok:
        message = result.stderr.decode(errors="replace").strip().splitlines()
        raise GitError(message[-1] if message else f"git exited with {result.returncode}")
    return result.stdout


def text(repo: Path, *args: str) -> str:
    return os.fsdecode(git(repo, *args)).strip()


def top(folder: Path) -> Path:
    return Path(text(folder, "rev-parse", "--show-toplevel"))


def commit(repo: Path, ref: str) -> str:
    found = git(
        repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}", ok=(0, 1)
    )
    if not found.strip():
        raise GitError(f"{ref} is not a commit here (in a shallow clone, fetch it first)")
    return found.decode().strip()


def merge_base(repo: Path, base: str, head: str) -> str:
    found = git(repo, "merge-base", base, head, ok=(0, 1)).decode().strip()
    if not found:
        raise GitError("the base and head have no common history (in a shallow clone, fetch more)")
    return found


def read(repo: Path, rev: str, path: str) -> bytes | None:
    """The content of a regular file at `rev`, or None if there is none at `path`."""
    listed = git(repo, "--literal-pathspecs", "ls-tree", "-z", rev, "--", path)
    meta, _, name = listed.partition(b"\t")
    if not meta or os.fsdecode(name.rstrip(b"\0")) != path:
        return None
    mode, kind, sha = meta.decode().split()
    if kind != "blob" or mode not in REGULAR_FILE:
        return None
    return git(repo, "cat-file", "blob", sha)


def changes(repo: Path, old: str, new: str) -> list[Change]:
    raw = git(
        repo, "diff", "--raw", "-z", "--no-abbrev", "--find-renames", "--no-ext-diff", old, new
    )
    # Records are ":oldmode newmode oldblob newblob status", then one path, or two for a rename
    # or copy, each ending with NUL. fsdecode keeps names exact.
    fields = iter(os.fsdecode(raw).split("\0"))
    found = []
    for meta in fields:
        if meta:
            _, mode, _, _, status = meta.removeprefix(":").split()
            before = next(fields)
            after = next(fields) if status[0] in "RC" else before
            found.append(Change(status[0], before, after, mode))
    return found


def lines(repo: Path, old: str, new: str, change: Change) -> tuple[list[tuple[int, str]], ...]:
    """(removed, added) lines of a changed file, each as (line number, text): removed ones
    numbered in the old file, added ones in the new file."""
    paths = [f":(literal){path}" for path in dict.fromkeys((change.old, change.path))]
    diff = ["diff", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames"]
    patch = git(repo, *diff, old, new, "--", *paths).decode(errors="replace")
    removed: list[tuple[int, str]] = []
    added: list[tuple[int, str]] = []
    for sign, number, line in hunk_lines(patch):
        (removed if sign == "-" else added).append((number, line))
    return removed, added


def hunk_lines(patch: str) -> Iterator[tuple[str, int, str]]:
    """("-" or "+", line number, text) for each line a patch made with -U0 removes or adds."""
    old_left = new_left = old_line = new_line = 0
    for row in patch.split("\n"):
        if old_left or new_left:
            # Counting a hunk's lines, so that a removed "-- a/x" is never read as a header.
            if row.startswith("-") and old_left:
                old_left -= 1
                yield "-", old_line, row[1:]
                old_line += 1
            elif row.startswith("+") and new_left:
                new_left -= 1
                yield "+", new_line, row[1:]
                new_line += 1
        elif hunk := HUNK.match(row):
            old_line, old_left = int(hunk[1]), int(hunk[2] or "1")
            new_line, new_left = int(hunk[3]), int(hunk[4] or "1")
