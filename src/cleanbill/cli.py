"""`cleanbill check` runs the checks on a change and writes one report; `cleanbill comment` posts
it on the pull request; `cleanbill report` turns stored reports into a dashboard."""

import argparse
import contextlib
import json
import os
import secrets
import signal
import sys
import tomllib
import traceback
import urllib.error
import urllib.request
from collections.abc import Callable, Generator
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from types import FrameType
from typing import TextIO

from . import agents, dashboard, git, render
from .checks import clobber, hidden, loosened, plan, provenance, shape, tests
from .config import PATH, Config, ConfigError, defaults, parse
from .model import CheckResult, Context, Report, Status, Text, display

# Run in this order: the tests run the change's own code, so they go last, after every check
# that only reads the repository.
RUNNERS: list[tuple[str, Callable[[Context], CheckResult]]] = [
    ("shape", shape.run),
    ("loosened", loosened.run),
    ("clobber", clobber.run),
    ("provenance", provenance.run),
    ("plan", plan.run),
    ("hidden", hidden.run),
    ("tests", tests.run),
]
MARKER = "<!-- cleanbill -->"  # starts the comment, so that later runs find and update it
API_TIMEOUT = 30
COMMENT_LIMIT = 60_000  # GitHub takes up to 65,536 characters
MAX_ANNOTATIONS = 10  # GitHub shows no more per level and step


class Failure(Exception):
    """Stops the command with exit status 2."""


def package_version() -> str:
    try:
        return version("isumitjha-cleanbill")
    except PackageNotFoundError:  # run straight from a checkout, as the action does
        pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
        try:
            return tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
        except (OSError, KeyError, tomllib.TOMLDecodeError):
            return "unknown"


def escape(text: str, prop: bool = False) -> str:
    """Escape a value for a GitHub workflow command (a property, if `prop`)."""
    text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    return text.replace(":", "%3A").replace(",", "%2C") if prop else text


@contextlib.contextmanager
def verbatim(github: bool, file: TextIO) -> Generator[None]:
    """In GitHub mode, stop the runner from reading lines printed in the block as workflow
    commands: a file name or a line from the repository could hold `::cmd::` or `##[cmd]`."""
    if not github:
        yield
        return
    token = secrets.token_hex(16)
    print(f"::stop-commands::{token}", file=file, flush=True)
    try:
        yield
    finally:
        print(f"::{token}::", file=file, flush=True)


def event() -> dict:
    try:
        data = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    except (KeyError, OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_config(repo: Path, base: str, path: str) -> Config:
    data = git.read(repo, base, path)
    if data is None:
        return defaults(f"defaults: {path} is not on base {base[:12]}", path)
    try:
        return parse(data.decode(), f"{path} at base {base[:12]}", path)
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path} at {base[:12]} is not UTF-8") from exc


def run_check(name: str, runner: Callable[[Context], CheckResult], ctx: Context) -> CheckResult:
    result = run_one(name, runner, ctx)
    result.severity = ctx.config.checks[name]["severity"]
    return result


def run_one(name: str, runner: Callable[[Context], CheckResult], ctx: Context) -> CheckResult:
    if not ctx.config.checks[name]["enabled"]:
        return CheckResult(name, Status.SKIPPED, Text("Turned off in the config."))
    try:
        return runner(ctx)
    except (git.GitError, OSError) as exc:
        return CheckResult(name, Status.NOT_RUN, Text("{}", (str(exc),)))
    except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
        traceback.print_exc()
        why = Text("Unexpected error ({}); the log has the details.", (type(exc).__name__,))
        return CheckResult(name, Status.NOT_RUN, why)


def origin(args: argparse.Namespace) -> tuple[str, str, str, str | None, int | None]:
    """(base, author, branch, repository, pull request number): the options, filled in from the
    GitHub event or from GitLab's merge request variables."""
    if args.github:
        pull = event().get("pull_request")
        pull = pull if isinstance(pull, dict) else {}
        login = str((pull.get("user") or {}).get("login") or "")
        number = pull.get("number")
        return (
            args.base,
            args.author or login,
            args.branch or os.environ.get("GITHUB_HEAD_REF", ""),
            os.environ.get("GITHUB_REPOSITORY"),
            number if isinstance(number, int) else args.pull_request,
        )
    if args.gitlab:
        env = os.environ
        # In a merged results pipeline the head is the merge, and the target's commit is its
        # first parent; otherwise the head is the source branch and the base its merge base.
        base = env.get("CI_MERGE_REQUEST_TARGET_BRANCH_SHA") or env.get(
            "CI_MERGE_REQUEST_DIFF_BASE_SHA", ""
        )
        iid = env.get("CI_MERGE_REQUEST_IID", "")
        return (
            args.base or base,
            args.author or env.get("GITLAB_USER_LOGIN", ""),
            args.branch or env.get("CI_MERGE_REQUEST_SOURCE_BRANCH_NAME", ""),
            env.get("CI_PROJECT_PATH"),
            int(iid) if iid.isdigit() else args.pull_request,
        )
    return args.base, args.author, args.branch, None, args.pull_request


def check(args: argparse.Namespace) -> int:
    if args.github and os.environ.get("GITHUB_EVENT_NAME") == "pull_request_target":
        raise Failure(
            "refusing to run on pull_request_target, where the pull request's code would run "
            "with the repository's secrets and a token that can write; use pull_request"
        )
    base_ref, login, branch, repository, number = origin(args)
    if not base_ref:
        raise Failure(
            "give --base; with --gitlab it comes from the merge request pipeline's variables"
        )
    repo = git.top(Path.cwd())
    os.chdir(repo)  # the vendored tools work in the current folder
    base = git.commit(repo, base_ref)
    head = git.commit(repo, args.head)
    merge_base = git.merge_base(repo, base, head)
    config = load_config(repo, base, args.config)
    found = agents.trailers(repo, merge_base, head) if config.agents.trailers else []
    author = agents.classify(config.agents, login, branch, found)
    plan_json = Path(args.plan_json).resolve() if args.plan_json else None
    holdout = {"result": args.holdout_result} if args.holdout_result else {}
    for kind in ("passed", "failed", "skipped"):
        if (count := getattr(args, f"holdout_{kind}")) is not None:
            holdout[kind] = str(count)
    ctx = Context(
        repo,
        base,
        head,
        merge_base,
        config,
        git.changes(repo, merge_base, head),
        plan_json,
        args.offline,
        args.github,
        holdout,
    )
    print(
        display(f"cleanbill: base {base[:12]}, head {head[:12]}, merge base {merge_base[:12]}"),
        flush=True,
    )
    results = [run_check(name, runner, ctx) for name, runner in RUNNERS]
    report = Report(
        version=package_version(),
        created=datetime.now(UTC).isoformat(timespec="seconds"),
        base=base,
        head=head,
        merge_base=merge_base,
        config=config.source,
        author=author,
        checks=results,
        repository=repository,
        pull_request=number,
    )
    write(args.json, json.dumps(render.as_json(report), indent=2) + "\n")
    write(args.markdown, render.markdown(report))
    write(args.sarif, json.dumps(render.sarif(report), indent=2) + "\n")
    write(args.codequality, json.dumps(render.codequality(report), indent=2) + "\n")
    if args.github:
        github(report)
    print()
    with verbatim(args.github, sys.stdout):
        print(render.text(report), end="", flush=True)
    if report.blocked:
        checks = ", ".join(f"{check.title} ({check.status.value})" for check in report.blocked)
        print(f"cleanbill: blocked by required checks: {checks}", file=sys.stderr)
        return 1
    return 0


def write(path: str | None, content: str) -> None:
    if path:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(content, encoding="utf-8")


def github(report: Report) -> None:
    """Annotations for findings in files, the step's outputs and the job summary."""
    shown = {"fail": 0, "warn": 0}
    for check in render.ordered(report.checks):
        for item in check.evidence:
            if not item.path or item.level not in shown or shown[item.level] >= MAX_ANNOTATIONS:
                continue
            shown[item.level] += 1
            level = "error" if item.level == "fail" else "warning"
            place = f"file={escape(display(item.path), True)}" + (
                f",line={item.line}" if item.line else ""
            )
            title = escape(f"cleanbill: {check.title}", True)
            print(
                f"::{level} {place},title={title}::{escape(display(item.text.render()))}",
                flush=True,
            )
    if output := os.environ.get("GITHUB_OUTPUT"):
        counts = report.counts
        with open(output, "a", encoding="utf-8") as file:
            file.write(f"result={report.result}\nblocked={len(report.blocked)}\n")
            file.writelines(f"{s.value.replace(' ', '-')}={counts[s.value]}\n" for s in Status)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write(render.markdown(report))


def api(method: str, url: str, token: str, body: dict[str, str] | None = None) -> object:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("Content-Type", "application/json")
    # Not sent on if GitHub redirects to another host.
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=API_TIMEOUT) as response:
        return json.loads(response.read() or b"null")


def post(body: str) -> str:
    """Post `body` on the pull request, or update the comment an earlier run posted. Returns
    what went wrong, if anything."""
    token, repository = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
    pull = event().get("pull_request")
    if not isinstance(pull, dict) or not isinstance(pull.get("number"), int):
        return "no comment posted: this is not a pull request event"
    if not token or not repository:
        return "no comment posted: GITHUB_TOKEN or GITHUB_REPOSITORY is not set"
    api_url = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
    root = f"{api_url}/repos/{repository}"
    body = f"{MARKER}\n{body}"
    if len(body) > COMMENT_LIMIT:
        body = body[:COMMENT_LIMIT] + "\n\nThe rest of the report is in the job summary.\n"
    try:
        earlier = None
        for page in range(1, 11):
            found = api(
                "GET", f"{root}/issues/{pull['number']}/comments?per_page=100&page={page}", token
            )
            if not isinstance(found, list):
                raise TypeError("unexpected response from GitHub")
            # Only one posted by an app such as GitHub Actions: anyone can write the marker.
            earlier = next(
                (
                    int(item["id"])
                    for item in found
                    if str(item.get("body", "")).startswith(MARKER)
                    and (item.get("user") or {}).get("type") == "Bot"
                ),
                None,
            )
            if earlier is not None or len(found) < 100:
                break
        if earlier is None:
            api("POST", f"{root}/issues/{pull['number']}/comments", token, {"body": body})
        else:
            api("PATCH", f"{root}/issues/comments/{earlier}", token, {"body": body})
    except urllib.error.HTTPError as exc:
        return f"could not post the comment: HTTP {exc.code} {exc.reason}"
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
        return f"could not post the comment: {exc}"
    return ""


def comment(args: argparse.Namespace) -> int:
    try:
        body = Path(args.markdown).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Failure(f"cannot read {args.markdown}: {exc}") from exc
    if problem := post(body):
        # A fork's read-only token cannot comment: a warning, not a failed job.
        print(
            f"::warning title=cleanbill::{escape(display(problem))}"
            if args.github
            else f"cleanbill: {display(problem)}",
            file=sys.stderr,
        )
    return 0


def report_command(args: argparse.Namespace) -> int:
    try:
        entries, skipped = dashboard.load([Path(p) for p in args.paths])
    except dashboard.DashboardError as exc:
        raise Failure(str(exc)) from exc
    write(args.out, dashboard.render(entries, skipped, datetime.now(UTC)))
    print(f"cleanbill: {len(entries)} pull requests in {args.out}")
    return 0


def count(text: str) -> int:
    if not text.isdigit():
        raise argparse.ArgumentTypeError(f"expected a whole number, got {text!r}")
    return int(text)


def stop(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)  # so that the tests' worktrees are removed on a cancelled job


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="cleanbill",
        description="One trust report on a pull request: tests that fail first, clobbered code, "
        "loosened checks, provenance, destructive plans and size.",
        epilog="Exit status: 0 when the report was written and no required check stops the change; "
        "1 when one does, after writing the report; 2 on errors.",
    )
    parser.add_argument("--version", action="version", version=package_version())
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    checker = commands.add_parser("check", help="check a change and write the report")
    checker.add_argument(
        "--base",
        default="",
        help="the branch or commit the change is for (with --gitlab: from the pipeline)",
    )
    checker.add_argument(
        "--head", default="HEAD", help="the commit with the change (default: HEAD)"
    )
    checker.add_argument(
        "--config",
        default=PATH,
        metavar="PATH",
        help=f"the config, read from base (default: {PATH})",
    )
    checker.add_argument(
        "--plan-json",
        metavar="FILE",
        help="a plan from `terraform show -json` or `tofu show -json`",
    )
    checker.add_argument(
        "--offline",
        action="store_true",
        help="ask no registry; the provenance check does not run when a lockfile changed",
    )
    checker.add_argument(
        "--holdout-result",
        choices=("passed", "failed", "error"),
        help="the result output of holdout's action, for the hidden tests check",
    )
    for kind in ("passed", "failed", "skipped"):
        checker.add_argument(
            f"--holdout-{kind}",
            type=count,
            metavar="N",
            help=f"holdout's {kind} output: how many hidden tests {kind}",
        )
    checker.add_argument(
        "--author",
        default="",
        metavar="LOGIN",
        help="who opened the pull request (default in GitHub Actions: from the event)",
    )
    checker.add_argument(
        "--branch",
        default="",
        metavar="NAME",
        help="the pull request's branch (default in GitHub Actions: GITHUB_HEAD_REF)",
    )
    checker.add_argument(
        "--pull-request",
        type=int,
        metavar="NUMBER",
        help="the pull request's number, for the report",
    )
    checker.add_argument("--json", metavar="FILE", help="write the report as JSON")
    checker.add_argument("--markdown", metavar="FILE", help="write the report as Markdown")
    checker.add_argument("--sarif", metavar="FILE", help="write the findings as SARIF")
    checker.add_argument(
        "--codequality",
        metavar="FILE",
        help="write the findings as a GitLab Code Quality report",
    )
    ci = checker.add_mutually_exclusive_group()
    ci.add_argument(
        "--github",
        action="store_true",
        help="read the event, and write annotations, step outputs and the job summary",
    )
    ci.add_argument(
        "--gitlab",
        action="store_true",
        help="in a GitLab merge request pipeline: read the base, author, branch and merge "
        "request from its variables",
    )
    commenter = commands.add_parser(
        "comment",
        help="post a Markdown report on the pull request, or update the one posted before",
    )
    commenter.add_argument("markdown", metavar="FILE")
    commenter.add_argument(
        "--github", action="store_true", help="report problems as workflow warnings"
    )
    reporter = commands.add_parser("report", help="make an HTML dashboard from JSON reports")
    reporter.add_argument(
        "paths", nargs="+", metavar="PATH", help="JSON reports, or folders with them"
    )
    reporter.add_argument(
        "--out",
        default="cleanbill-dashboard.html",
        metavar="FILE",
        help="where to write it (default: cleanbill-dashboard.html)",
    )
    args = parser.parse_args(argv)
    command = {"check": check, "comment": comment, "report": report_command}[args.command]
    previous = signal.signal(signal.SIGTERM, stop)
    try:
        return command(args)
    except (Failure, ConfigError, git.GitError, OSError) as exc:
        with verbatim(getattr(args, "github", False), sys.stderr):
            print(f"cleanbill: {display(str(exc))}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("cleanbill: interrupted", file=sys.stderr)
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous or signal.SIG_DFL)


if __name__ == "__main__":
    raise SystemExit(main())
