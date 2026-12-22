"""Destructive plan: a Terraform or OpenTofu plan, as JSON, that deletes or replaces a protected
resource, from planguard's JSON output. The rules come from base; the reviewed exceptions in
planguard-allow.toml come from the change, as planguard intends, and are listed."""

import contextlib
import json
import tempfile
from pathlib import Path, PurePosixPath

from .. import git
from .._vendor.planguard import cli as planguard
from ..model import CheckResult, Context, Evidence, Status, Text
from . import call, last_line, not_run, plural

ID = "plan"


def finding(item: dict, level: str) -> Evidence:
    """A blocked or allowed change: the action and address, why the plan makes it, and the rule
    that protects it or the exception that allows it."""
    rule = item["rule"]
    patterns = [f"{key} {' or '.join(rule[key])}" for key in ("address", "type") if rule[key]]
    if item["allowed_by"]:
        source = f"allowed by {item['allowed_by']}: {item['allow_reason']}"
    else:
        source = f"protected by {' and '.join(patterns)}" + (
            f": {rule['reason']}" if rule["reason"] else ""
        )
    reasons = "; ".join(part for part in (item["why"], source) if part)
    return Evidence(
        Text("{} {}: {}", (item["action"], item["address"], reasons)),
        level,
        resource=item["address"],
    )


def run(ctx: Context) -> CheckResult:
    settings = ctx.config.checks[ID]
    if ctx.plan_json is None:
        return CheckResult(ID, Status.SKIPPED, Text("No plan given (--plan-json)."))
    rules = git.read(ctx.repo, ctx.base, settings["rules"])
    if rules is None:
        return not_run(ID, "No {} on base, so no resource is protected.", settings["rules"])
    # Relative names, so that planguard's messages name the files, not a temp folder.
    rules_name = PurePosixPath(settings["rules"]).name
    allow_name = PurePosixPath(settings["allow_file"]).name
    if allow_name == rules_name:
        allow_name = f"allow/{allow_name}"
    with tempfile.TemporaryDirectory(prefix="cleanbill-") as tmp, contextlib.chdir(tmp):
        Path(rules_name).write_bytes(rules)
        argv = ["check", str(ctx.plan_json), f"--config={rules_name}", "--json"]
        allow = git.read(ctx.repo, ctx.head, settings["allow_file"])
        if allow is not None:
            Path(allow_name).parent.mkdir(exist_ok=True)
            Path(allow_name).write_bytes(allow)
            argv.append(f"--allow-file={allow_name}")
        if settings["workspace"]:
            argv.append(f"--workspace={settings['workspace']}")
        status, out, err = call(planguard.main, argv)
    if status not in (0, 1):
        return not_run(ID, "{}", last_line(err, f"planguard exited with {status}"))
    report = json.loads(out)
    evidence = [finding(item, "fail") for item in report["blocked"]]
    evidence += [finding(item, "warn") for item in report["allowed"]]
    evidence += [Evidence(Text("{}", (warning,)), "warn") for warning in report["warnings"]]
    changes = ", ".join(f"{number} {action}" for action, number in report["changes"].items())
    summary = (
        f"{changes or 'No resource changes'}; {plural(report['protected'], 'protected resource')}"
    )
    if report["blocked"]:
        blocked = plural(len(report["blocked"]), "change")
        return CheckResult(
            ID,
            Status.FAIL,
            Text(f"{blocked} to protected resources blocked ({summary})."),
            evidence,
        )
    if report["allowed"] or report["warnings"]:
        allowed = plural(len(report["allowed"]), "allowed change")
        return CheckResult(
            ID,
            Status.WARN,
            Text(
                f"Nothing blocked; {allowed} and {plural(len(report['warnings']), 'warning')} ({summary})."
            ),
            evidence,
        )
    return CheckResult(
        ID,
        Status.PASS,
        Text(f"No protected resource is deleted or replaced ({summary})."),
        evidence,
    )
