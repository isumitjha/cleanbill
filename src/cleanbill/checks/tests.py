"""Tests that fail first: the test files a change adds or edits must fail on its merge base, with
only those files copied in, and pass on its head. Runs fails-first's own functions, since it has
no JSON output."""

import contextlib
import os
import re
import shlex
from argparse import Namespace
from collections.abc import Generator

from .._vendor.fails_first import cli as ff
from ..model import CheckResult, Context, Evidence, Status, Text
from . import CODE, not_run, plural

ID = "tests"
# What the change's tests must not get: files through which a step sets the job's environment,
# outputs and PATH, and anything that looks like a credential.
WORKFLOW_FILES = (
    "GITHUB_ENV",
    "GITHUB_OUTPUT",
    "GITHUB_PATH",
    "GITHUB_STATE",
    "GITHUB_STEP_SUMMARY",
)
SECRET = re.compile(
    r"TOKEN|SECRET|PASSW|PRIVATE|CREDENTIAL|API_?KEY|ACCESS_?KEY|_KEY$|AUTH", re.IGNORECASE
)


@contextlib.contextmanager
def scrubbed() -> Generator[None]:
    """The process environment without those variables while the tests run, since fails-first
    starts them with ours; put back afterwards."""
    removed = {
        name: os.environ.pop(name)
        for name in list(os.environ)
        if name in WORKFLOW_FILES or name.startswith("ACTIONS_") or SECRET.search(name)
    }
    try:
        yield
    finally:
        os.environ.update(removed)


def run(ctx: Context) -> CheckResult:
    settings = ctx.config.checks[ID]
    globs = settings["tests"] or list(ff.DEFAULT_TESTS)
    try:
        changed = ff.changed_files(ctx.repo, ctx.merge_base, ctx.head, globs)
        support_changes = ff.changed_files(ctx.repo, ctx.merge_base, ctx.head, settings["support"])
    except ff.Failure as exc:
        return not_run(ID, "{}", str(exc))
    tests = [change for change in changed if change.status != "D"]
    if not changed:
        code = [c for c in ctx.changes if c.status != "D" and CODE.search(c.path)]
        if code:
            were = "was" if len(code) == 1 else "were"
            why = f"No test file was added or changed, but {plural(len(code), 'code file')} {were}."
            return CheckResult(ID, Status.WARN, Text(why))
        return CheckResult(ID, Status.PASS, Text("No code or test file changed."))
    if not tests:
        why = "The change only deletes test files, so no test shows what it does."
        return CheckResult(ID, Status.WARN, Text(why))
    total = plural(len(tests), "changed test file")
    if not settings["command"]:
        return not_run(ID, f"{total}, but no test command is set ([checks.tests] command).")
    if len(tests) > settings["max_files"]:
        limit = settings["max_files"]
        return not_run(ID, f"{total}, more than max_files {limit}: none were run.")
    try:
        command = shlex.split(settings["command"])
        links = [ff.relative("", path, "link") for path in settings["link"]]
    except (ValueError, ff.Failure) as exc:
        return not_run(ID, "{}", f"[checks.tests]: {exc}")
    paths = {change.path for change in tests}
    support = [
        change
        for change in support_changes
        if change.status != "D" and change.mode in ff.REGULAR_FILE and change.path not in paths
    ]
    pytest = settings["runner"] == "pytest" or (
        settings["runner"] == "auto" and ff.runs_pytest(command)
    )
    args = Namespace(timeout=settings["timeout"], github=ctx.github)
    try:
        with scrubbed():
            results = ff.run_tests(
                ctx.repo, ctx.merge_base, ctx.head, tests, support, "", command, links, pytest, args
            )
    except ff.Failure as exc:
        return not_run(ID, "{}", str(exc))
    return verdict(results, total)


def verdict(results: list[ff.Result], total: str) -> CheckResult:
    caught = [result for result in results if result.state == "caught"]
    unchecked = [result for result in results if result.state == "unchecked"]
    if caught:
        status = Status.PASS
        verb = "fails on base and passes" if len(caught) == 1 else "fail on base and pass"
        why = f"{len(caught)} of {total} {verb} on the head."
    elif unchecked:
        status = Status.NOT_RUN
        why = f"No changed test file fails on base, and {len(unchecked)} could not be checked."
    else:
        status = Status.FAIL
        why = "No changed test file fails on base: the tests pass without the rest of the change."
    levels = {"caught": "note", "passes": "fail" if status == Status.FAIL else "note"}
    evidence = [
        Evidence(
            Text.plain(result.note),
            levels.get(result.state, "warn"),
            path=result.path,
            test=result.path,
        )
        for result in results
    ]
    return CheckResult(ID, status, Text(why), evidence)
