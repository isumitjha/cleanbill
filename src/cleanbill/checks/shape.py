"""Size: how many files and lines the change touches, and in how many commits. Measured, not
judged: above the thresholds it is a warning that the change is hard to review."""

import os

from .. import git
from ..model import CheckResult, Context, Evidence, Status, Text
from . import plural

ID = "shape"
LARGEST = 3  # files listed when the change is large


def run(ctx: Context) -> CheckResult:
    settings = ctx.config.checks[ID]
    raw = git.git(
        ctx.repo,
        "diff",
        "--numstat",
        "-z",
        "--find-renames",
        "--no-ext-diff",
        "--no-textconv",
        ctx.merge_base,
        ctx.head,
    )
    # "added TAB deleted TAB path NUL", or with an empty path and then "old NUL new NUL" for a
    # rename; "-" for both counts of a binary file.
    fields = iter(os.fsdecode(raw).split("\0"))
    files: list[tuple[int, str]] = []
    additions = deletions = binary = 0
    for row in fields:
        if not row:
            continue
        added, deleted, path = row.split("\t", 2)
        if not path:
            next(fields)
            path = next(fields)
        if added == "-":
            binary += 1
            files.append((0, path))
            continue
        additions += int(added)
        deletions += int(deleted)
        files.append((int(added) + int(deleted), path))
    commits = int(
        git.text(ctx.repo, "rev-list", "--count", "--no-merges", f"{ctx.merge_base}..{ctx.head}")
    )
    metrics = {
        "files": len(files),
        "additions": additions,
        "deletions": deletions,
        "binary_files": binary,
        "commits": commits,
    }
    why = f"{plural(len(files), 'file')}, +{additions} -{deletions} lines, {plural(commits, 'commit')}"
    if binary:
        why += f", {plural(binary, 'binary file')}"
    over = []
    if len(files) > settings["max_files"]:
        over.append(f"more than {settings['max_files']} files")
    if additions + deletions > settings["max_lines"]:
        over.append(f"more than {settings['max_lines']} changed lines")
    if not over:
        return CheckResult(ID, Status.PASS, Text(f"{why}."), metrics=metrics)
    evidence = [
        Evidence(Text(f"{size} changed lines"), "note", path=path)
        for size, path in sorted(files, key=lambda item: (-item[0], item[1]))[:LARGEST]
    ]
    why = f"{why}: {' and '.join(over)}, which is hard to review in one go."
    return CheckResult(ID, Status.WARN, Text(why), evidence, metrics)
