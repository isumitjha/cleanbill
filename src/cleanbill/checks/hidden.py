"""Hidden tests: the result of acceptance tests sealed with holdout, which only CI can decrypt and
run, and whether the change replaces the sealed tests themselves, which anyone holding the
public key could do."""

import os
from pathlib import PurePosixPath

from .. import git
from ..model import CheckResult, Context, Evidence, Status, Text
from . import plural

ID = "hidden"
BUNDLE = ("holdout.json", "holdout.age")


def sealed(ctx: Context) -> list[str]:
    """The holdout.json files on base: one for each sealed folder."""
    names = os.fsdecode(git.git(ctx.repo, "ls-tree", "-r", "-z", "--name-only", ctx.base))
    return sorted(name for name in names.split("\0") if PurePosixPath(name).name == "holdout.json")


def run(ctx: Context) -> CheckResult:
    result = ctx.holdout.get("result", "")
    tally = ", ".join(
        f"{ctx.holdout[kind]} {kind}"
        for kind in ("passed", "failed", "skipped")
        if kind in ctx.holdout
    )
    counts = f" ({tally})" if tally else ""
    evidence = [
        Evidence(Text("Sealed tests changed by the change itself"), "fail", path=change.path)
        for change in ctx.changes
        if PurePosixPath(change.path).name in BUNDLE or PurePosixPath(change.old).name in BUNDLE
    ]
    if evidence:
        why = "The change replaces sealed tests, which only the base branch may change."
        return CheckResult(ID, Status.FAIL, Text(why), evidence)
    if result == "passed":
        return CheckResult(ID, Status.PASS, Text(f"Every hidden test passed{counts}."))
    if result == "failed":
        return CheckResult(ID, Status.FAIL, Text(f"Hidden tests failed{counts}."))
    if result == "error":
        return CheckResult(ID, Status.NOT_RUN, Text("holdout could not run the hidden tests."))
    folders = sealed(ctx)
    if not folders:
        return CheckResult(ID, Status.SKIPPED, Text("No sealed tests on base."))
    found = [Evidence(Text("Sealed tests"), "note", path=path) for path in folders]
    why = f"{plural(len(folders), 'sealed test folder')} on base, but no holdout result was given."
    return CheckResult(ID, Status.NOT_RUN, Text(why), found)
