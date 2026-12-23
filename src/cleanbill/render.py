"""The report as text for the log, Markdown for the pull request and job summary, JSON, and SARIF
for code scanning."""

import hashlib
import re
from typing import Any
from urllib.parse import quote

from .model import FORMAT, CheckResult, Evidence, Report, Status, Text, display

ORDER = ("tests", "hidden", "clobber", "loosened", "provenance", "plan", "shape")
MAX_NAME = 200  # characters of a name in Markdown
MAX_ROWS = 20  # evidence per check in Markdown
LEVELS = {"fail": "error", "warn": "warning", "note": "note"}
HELP = "https://github.com/isumitjha/cleanbill#checks"


def ordered(checks: list[CheckResult]) -> list[CheckResult]:
    rank = {name: number for number, name in enumerate(ORDER)}
    return sorted(checks, key=lambda check: rank.get(check.id, len(ORDER)))


def tally(report: Report) -> str:
    counts = report.counts
    worst_first = ("fail", "not run", "warn", "pass", "skipped")
    parts = [f"{counts[status]} {status}" for status in worst_first if counts[status]]
    return ", ".join(parts)


def where(item: Evidence) -> str:
    if not item.path:
        return ""
    return f"{item.path}:{item.line}" if item.line else item.path


def text(report: Report) -> str:
    author = report.author
    who = f"{author.login or 'unknown author'} ({author.kind}: {author.reason.render()})"
    lines = [
        display(
            f"cleanbill: base {report.base[:12]}, head {report.head[:12]}, merge base "
            f"{report.merge_base[:12]}; {who}"
        ),
        display(f"Config: {report.config}"),
    ]
    width = max(len(check.title) for check in report.checks)
    for check in ordered(report.checks):
        lines.append(f"  {check.status.value:<8} {check.title:<{width}}  {check.why.render()}")
        for item in check.evidence:
            place = where(item) or item.resource or item.commit[:12]
            lines.append(display(f"      {item.level:<4}  {place}  {item.text.render()}".rstrip()))
    lines += ["", f"Result: {report.result} ({tally(report)})"]
    if report.blocked:
        lines.append(f"Blocked by required checks: {blockers(report)}")
    return "\n".join(lines) + "\n"


def code(name: str) -> str:
    """`name` as a Markdown code span, also in a table cell: it cannot add HTML, links or table
    columns, and GitHub turns no @name or #number in it into a mention or an issue link."""
    name = display(name)
    if len(name) > MAX_NAME:
        name = name[:MAX_NAME] + "…"
    if not name:
        return "(empty)"
    fence = "`" * (max(map(len, re.findall("`+", name)), default=0) + 1)
    return f"{fence} {name.replace('|', '\\|')} {fence}"  # even in code, "|" ends a table cell


def prose(text: Text) -> str:
    """The message in Markdown: the template's own punctuation escaped, the names as code."""
    template = re.sub(r"([\\`*_\[\]<>|#~])", r"\\\1", text.template)
    return template.format(*map(code, text.names))


def blockers(report: Report) -> str:
    return ", ".join(f"{check.title} ({check.status.value})" for check in report.blocked)


def markdown(report: Report) -> str:
    author = report.author
    who = f"Author {code(author.login)}" if author.login else "Author"
    who += f": {author.kind} ({prose(author.reason)})"
    lines = [
        f"## cleanbill: {report.result}",
        "",
        f"{tally(report).capitalize()}. {who}. Base {code(report.base[:12])}, "
        + f"head {code(report.head[:12])}.",
        "",
    ]
    if report.blocked:
        lines += [f"**Blocked** by required checks: {blockers(report)}.", ""]
    lines += ["| Check | Result | Why |", "| --- | --- | --- |"]
    for check in ordered(report.checks):
        status = (
            f"**{check.status.value}**"
            if check.status in (Status.FAIL, Status.NOT_RUN)
            else check.status.value
        )
        if check.severity != "advisory":
            status += f" ({check.severity})"
        lines.append(f"| {check.title} | {status} | {prose(check.why)} |")
    for check in ordered(report.checks):
        if not check.evidence:
            continue
        lines += ["", f"### {check.title}: {check.status.value}", ""]
        for item in check.evidence[:MAX_ROWS]:
            parts = [code(where(item))] if item.path else []
            if item.resource:
                parts.append(code(item.resource))
            if item.commit:
                parts.append(f"commit {code(item.commit[:12])}")
            level = "" if item.level == "note" else f"{item.level}: "
            lines.append(f"- {' '.join(parts)}{' ' if parts else ''}{level}{prose(item.text)}")
        if len(check.evidence) > MAX_ROWS:
            lines += [
                "",
                f"And {len(check.evidence) - MAX_ROWS} more in the JSON report and the log.",
            ]
    lines += ["", f"Config: {prose(Text('{}', (report.config,)))}"]
    return "\n".join(lines) + "\n"


def evidence_json(item: Evidence) -> dict[str, object]:
    found: dict[str, object] = {"level": item.level, "message": item.text.render()}
    for key in ("path", "line", "commit", "test", "resource", "rule"):
        if value := getattr(item, key):
            found[key] = value
    return found


def as_json(report: Report) -> dict[str, Any]:
    author = report.author
    return {
        "cleanbill": FORMAT,
        "version": report.version,
        "created": report.created,
        "repository": report.repository,
        "pull_request": report.pull_request,
        "base": report.base,
        "head": report.head,
        "merge_base": report.merge_base,
        "config": report.config,
        "author": {
            "login": author.login or None,
            "branch": author.branch or None,
            "kind": author.kind,
            "reason": author.reason.render(),
        },
        "result": report.result,
        "blocked": [check.id for check in report.blocked],
        "counts": report.counts,
        "checks": [
            {
                "id": check.id,
                "title": check.title,
                "status": check.status.value,
                "severity": check.severity,
                "why": check.why.render(),
                "evidence": [evidence_json(item) for item in check.evidence],
                **({"metrics": check.metrics} if check.metrics else {}),
            }
            for check in ordered(report.checks)
        ],
    }


def sarif_text(text: str) -> str:
    """Plain text for a SARIF message, where "[text](target)" would be a link: brackets and
    backslashes are escaped, as the format asks."""
    return re.sub(r"([\\\[\]])", r"\\\1", display(text))


def sarif(report: Report) -> dict[str, Any]:
    """SARIF 2.1.0 with a result for each finding in a file. Findings without a file, such as a
    Terraform address, and checks that did not run are in the run's notifications instead."""
    rules: dict[str, dict[str, object]] = {}
    results = []
    notes = []
    for check in ordered(report.checks):
        if check.status == Status.NOT_RUN:
            notes.append(
                {
                    "level": "error",
                    "message": {
                        "text": sarif_text(f"{check.title}: not run: {check.why.render()}")
                    },
                }
            )
        for item in check.evidence:
            if item.level == "note":
                continue
            if not item.path:
                notes.append(
                    {
                        "level": LEVELS[item.level],
                        "message": {"text": sarif_text(f"{check.title}: {item.text.render()}")},
                    }
                )
                continue
            rule = f"{check.id}/{item.rule}" if item.rule else check.id
            rules.setdefault(
                rule,
                {
                    "id": rule,
                    "name": re.sub(r"[^A-Za-z0-9]+", "-", rule),
                    "shortDescription": {"text": check.title},
                    "helpUri": f"{HELP}",
                },
            )
            location: dict[str, object] = {"artifactLocation": {"uri": quote(item.path, safe="/")}}
            if item.line:
                location["region"] = {"startLine": item.line}
            results.append(
                {
                    "ruleId": rule,
                    "level": LEVELS[item.level],
                    "message": {"text": sarif_text(item.text.render())},
                    "locations": [{"physicalLocation": location}],
                }
            )
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "cleanbill",
                        "version": report.version,
                        "informationUri": "https://github.com/isumitjha/cleanbill",
                        "rules": list(rules.values()),
                    }
                },
                "invocations": [{"executionSuccessful": True, "toolExecutionNotifications": notes}],
                "results": results,
            }
        ],
    }


def codequality(report: Report) -> list[dict[str, Any]]:
    """GitLab's Code Quality report: each failure and warning in a file, which the merge request
    shows next to the diff."""
    found = []
    for check in ordered(report.checks):
        for item in check.evidence:
            if item.level == "note" or not item.path:
                continue
            rule = f"{check.id}/{item.rule}" if item.rule else check.id
            message = item.text.render()
            key = "\0".join((rule, item.path, str(item.line), message))
            found.append(
                {
                    "description": f"{check.title}: {message}",
                    "check_name": rule,
                    "fingerprint": hashlib.sha256(key.encode()).hexdigest(),
                    "severity": "major" if item.level == "fail" else "minor",
                    "location": {"path": item.path, "lines": {"begin": max(item.line, 1)}},
                }
            )
    return found
