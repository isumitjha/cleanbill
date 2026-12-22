"""Whether a pull request comes from a coding agent, by the rules in the config's [agents]."""

import re
from functools import cache
from pathlib import Path

from . import git
from .config import Agents
from .model import Author, Text


@cache
def glob(pattern: str) -> re.Pattern[str]:
    """`pattern` with `*` matching any characters and everything else matching itself, without
    case. Brackets are not special, so a login such as `name[bot]` matches itself."""
    return re.compile(".*".join(map(re.escape, pattern.split("*"))), re.IGNORECASE | re.DOTALL)


def trailers(repo: Path, old: str, new: str) -> list[tuple[str, str, str]]:
    """(commit, key, value) for each trailer of the commits in `old..new`."""
    out = git.text(repo, "log", "--format=%H%x00%(trailers:only,unfold)%x1e", f"{old}..{new}")
    found = []
    for record in out.split("\x1e"):
        sha, _, block = record.strip().partition("\0")
        for line in block.splitlines():
            key, sep, value = line.partition(":")
            if sep and key.strip():
                found.append((sha, key.strip(), value.strip()))
    return found


def matches(rule: str, key: str, value: str) -> bool:
    want_key, sep, want_value = rule.partition(":")
    if want_key.strip().lower() != key.lower():
        return False
    return not sep or bool(glob(want_value.strip()).fullmatch(value))


def classify(rules: Agents, login: str, branch: str, found: list[tuple[str, str, str]]) -> Author:
    if not rules.any:
        return Author(login, branch, "unknown", Text("no agent rules in the config"))
    for wanted in rules.logins:
        if login and login.lower() == wanted.lower():
            return Author(login, branch, "agent", Text("author {}", (login,)))
    for prefix in rules.branches:
        if branch.startswith(prefix):
            return Author(login, branch, "agent", Text("branch {}", (branch,)))
    for rule in rules.trailers:
        for sha, key, value in found:
            if matches(rule, key, value):
                return Author(login, branch, "agent", Text("trailer {} in {}", (key, sha[:12])))
    return Author(login, branch, "human", Text("no agent rule matched"))
