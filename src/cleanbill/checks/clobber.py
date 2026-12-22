"""Clobbered code: lines the change deletes that landed on the base branch after it branched off,
from clobbercheck's JSON output."""

import json

from .._vendor.clobbercheck import cli as clobbercheck
from ..model import CheckResult, Context, Evidence, Status, Text
from . import call, last_line, not_run, plural

ID = "clobber"


def run(ctx: Context) -> CheckResult:
    settings = ctx.config.checks[ID]
    argv = ["--json", f"--max-lines={settings['max_lines']}"]
    argv += [f"--ignore={pattern}" for pattern in settings["ignore"]]
    status, out, err = call(clobbercheck.main, [*argv, "--", ctx.base, ctx.head])
    if status not in (0, 1):
        return not_run(ID, "{}", last_line(err, f"clobbercheck exited with {status}"))
    report = json.loads(out)
    evidence = []
    flagged = allowed = 0
    for check in report["checks"]:
        for origin in check["clobbers"]:
            level = "warn" if origin["allowed"] else "fail"
            number = origin["pull_request"]
            pr = f" (#{number})" if number and f"#{number}" not in origin["subject"] else ""
            landed = origin["landed_at"][:10]
            suffix = "; {}" if origin["allowed"] else ""  # such as "reverted in abc123"
            names = (
                (origin["subject"], origin["allowed"])
                if origin["allowed"]
                else (origin["subject"],)
            )
            for item in origin["files"]:
                spans = ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in item["ranges"])
                lines = sum(b - a + 1 for a, b in item["ranges"])
                template = (
                    f"Deletes {plural(lines, 'line')} ({spans}) from {{}}{pr}, landed {landed}"
                )
                evidence.append(
                    Evidence(
                        Text(template + suffix, names),
                        level,
                        path=item["path"],
                        line=item["ranges"][0][0],
                        commit=origin["commit"],
                    )
                )
            for path in origin["binary"]:
                template = f"Overwrites a binary file changed by {{}}{pr}, landed {landed}"
                evidence.append(
                    Evidence(
                        Text(template + suffix, names), level, path=path, commit=origin["commit"]
                    )
                )
            if origin["allowed"]:
                allowed += 1
            else:
                flagged += 1
    if flagged:
        lines = report["lines"]
        why = (
            f"Deletes {plural(lines, 'line')} that landed after the branch point, "
            f"from {plural(flagged, 'commit')}."
        )
        if report["binary_files"]:
            why = why[:-1] + f", and overwrites {plural(report['binary_files'], 'binary file')}."
        return CheckResult(ID, Status.FAIL, Text(why), evidence)
    if allowed:
        why = f"Deletes code from {plural(allowed, 'later commit')}, each marked as allowed."
        return CheckResult(ID, Status.WARN, Text(why), evidence)
    return CheckResult(ID, Status.PASS, Text("Deletes nothing that landed after the branch point."))
