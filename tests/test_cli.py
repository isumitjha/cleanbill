"""The command line: outputs, GitHub mode, the pull request comment and exit codes."""

import json
import urllib.error
from email.message import Message
from importlib.metadata import version

import pytest
from conftest import check, run

from cleanbill import cli

CONTINUE = "on: push\njobs:\n  t:\n    runs-on: x\n    steps:\n      - run: pytest\n"


def test_version_comes_from_the_package_metadata(capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out.strip() == version("isumitjha-cleanbill")


def test_check_writes_every_format_and_exits_0_even_when_a_check_fails(repo, tmp_path, capsys):
    repo.commit({".github/workflows/ci.yml": CONTINUE}, "CI")
    repo.branch("pr")
    after = CONTINUE.replace("- run: pytest\n", "- run: pytest\n        continue-on-error: true\n")
    repo.commit({".github/workflows/ci.yml": after}, "Loosen")
    paths = {kind: tmp_path / f"out/report.{kind}" for kind in ("json", "md", "sarif")}
    status = cli.main(
        [
            "check",
            "--base=main",
            "--offline",
            f"--json={paths['json']}",
            f"--markdown={paths['md']}",
            f"--sarif={paths['sarif']}",
        ]
    )
    assert status == 0
    report = json.loads(paths["json"].read_text())
    assert report["result"] == "fail"
    assert report["version"] == version("isumitjha-cleanbill")
    assert check(report, "loosened")["status"] == "fail"
    assert paths["md"].read_text().startswith("## cleanbill: fail\n")
    assert (
        json.loads(paths["sarif"].read_text())["runs"][0]["results"][0]["ruleId"]
        == "loosened/continue-on-error"
    )
    out = capsys.readouterr().out
    assert "  fail     Loosened checks" in out
    assert out.rstrip().endswith("Result: fail (1 fail, 4 pass, 2 skipped)")


def test_a_base_that_is_not_a_commit_is_an_error(repo, capsys):
    assert cli.main(["check", "--base=no-such-branch"]) == 2
    assert "no-such-branch is not a commit here" in capsys.readouterr().err


def test_outside_a_repository_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert cli.main(["check", "--base=main"]) == 2
    assert capsys.readouterr().err.startswith("cleanbill: ")


@pytest.fixture
def github(tmp_path, monkeypatch):
    """A pull_request event, as GitHub Actions sets it up."""
    files = {name: tmp_path / name for name in ("event.json", "output", "summary")}
    files["event.json"].write_text(
        json.dumps({"pull_request": {"number": 42, "user": {"login": "helper[bot]"}}})
    )
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(files["event.json"]))
    monkeypatch.setenv("GITHUB_OUTPUT", str(files["output"]))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(files["summary"]))
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("GITHUB_HEAD_REF", "agent/fix")
    return files


def test_github_mode(repo, github, tmp_path, capsys):
    repo.commit(
        {
            ".github/cleanbill.toml": '[agents]\nlogins = ["helper[bot]"]\n',
            ".github/workflows/ci.yml": CONTINUE,
        },
        "CI",
    )
    repo.branch("pr")
    after = CONTINUE.replace(
        "- run: pytest\n", "- run: pytest\n        continue-on-error: true  # ::warning::x,y\n"
    )
    repo.commit({".github/workflows/ci.yml": after}, "Loosen")
    out_json = tmp_path / "r.json"
    assert cli.main(["check", "--github", "--base=main", "--offline", f"--json={out_json}"]) == 0
    report = json.loads(out_json.read_text())
    assert (report["repository"], report["pull_request"]) == ("owner/repo", 42)
    assert report["author"]["kind"] == "agent"
    assert report["author"]["branch"] == "agent/fix"
    outputs = github["output"].read_text().splitlines()
    assert outputs == [
        "result=fail",
        "blocked=0",
        "pass=4",
        "warn=0",
        "fail=1",
        "not-run=0",
        "skipped=2",
    ]
    assert github["summary"].read_text().startswith("## cleanbill: fail")
    out = capsys.readouterr().out
    annotation = next(line for line in out.splitlines() if line.startswith("::error "))
    assert annotation.startswith(
        "::error file=.github/workflows/ci.yml,line=7,title=cleanbill%3A Loosened checks::"
    )
    assert "::warning::x,y" in annotation  # in the message, after the command's own "::"
    stop = next(line for line in out.splitlines() if line.startswith("::stop-commands::"))
    token = stop.split("::")[2]
    assert out.index(stop) < out.index("Result: fail") < out.index(f"::{token}::")


def test_pull_request_target_is_refused(repo, github, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request_target")
    assert cli.main(["check", "--github", "--base=main"]) == 2
    assert "refusing to run on pull_request_target" in capsys.readouterr().err


class API:
    """Stands in for GitHub's REST API."""

    def __init__(self, comments=(), error=None):
        self.comments = list(comments)
        self.error = error
        self.calls = []

    def __call__(self, method, url, token, body=None):
        self.calls.append((method, url, token, body))
        if self.error:
            raise self.error
        return self.comments if method == "GET" else {}


@pytest.fixture
def report_md(tmp_path, github, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    path = tmp_path / "report.md"
    path.write_text("## cleanbill: pass\n")
    return path


def test_comment_posts_a_new_report(report_md, monkeypatch):
    api = API()
    monkeypatch.setattr(cli, "api", api)
    assert cli.main(["comment", str(report_md)]) == 0
    method, url, token, body = api.calls[-1]
    assert (method, url, token) == (
        "POST",
        "https://api.github.com/repos/owner/repo/issues/42/comments",
        "test-token",
    )
    assert body == {"body": "<!-- cleanbill -->\n## cleanbill: pass\n"}


def test_comment_updates_its_own_report_and_ignores_a_copied_marker(report_md, monkeypatch):
    api = API(
        [
            {"id": 1, "body": "<!-- cleanbill -->\nfake", "user": {"type": "User"}},
            {"id": 2, "body": "<!-- cleanbill -->\nold", "user": {"type": "Bot"}},
        ]
    )
    monkeypatch.setattr(cli, "api", api)
    assert cli.main(["comment", str(report_md)]) == 0
    assert api.calls[-1][:2] == (
        "PATCH",
        "https://api.github.com/repos/owner/repo/issues/comments/2",
    )


def test_a_failed_comment_is_a_warning(report_md, monkeypatch, capsys):
    error = urllib.error.HTTPError("https://api.github.com", 403, "Forbidden", Message(), None)
    monkeypatch.setattr(cli, "api", API(error=error))
    assert cli.main(["comment", "--github", str(report_md)]) == 0
    assert (
        capsys.readouterr().err.strip()
        == "::warning title=cleanbill::could not post the comment: HTTP 403 Forbidden"
    )


def test_comment_outside_a_pull_request_posts_nothing(report_md, monkeypatch, github, capsys):
    github["event.json"].write_text("{}")
    api = API()
    monkeypatch.setattr(cli, "api", api)
    assert cli.main(["comment", str(report_md)]) == 0
    assert api.calls == []
    assert "not a pull request event" in capsys.readouterr().err


def test_a_long_comment_is_cut(report_md, monkeypatch):
    report_md.write_text("x" * 70_000)
    api = API()
    monkeypatch.setattr(cli, "api", api)
    cli.main(["comment", str(report_md)])
    body = api.calls[-1][3]["body"]
    assert len(body) < 65_536
    assert body.endswith("The rest of the report is in the job summary.\n")


def test_the_tests_run_last_after_every_read_only_check():
    assert [name for name, _ in cli.RUNNERS][-1] == "tests"
    assert sorted(name for name, _ in cli.RUNNERS) == sorted(cli.render.ORDER)


def test_a_crashing_check_did_not_run_and_the_others_still_do(repo, monkeypatch, capsys):
    def crash(ctx):
        raise RuntimeError("secret detail")

    runners = [(name, crash if name == "shape" else runner) for name, runner in cli.RUNNERS]
    monkeypatch.setattr(cli, "RUNNERS", runners)
    repo.branch("pr")
    report = run("--offline")
    shape = check(report, "shape")
    assert (shape["status"], shape["why"]) == (
        "not run",
        "Unexpected error (RuntimeError); the log has the details.",
    )
    assert check(report, "loosened")["status"] == "pass"
    assert "secret detail" not in json.dumps(report)
    assert "RuntimeError: secret detail" in capsys.readouterr().err


def test_the_token_is_not_sent_on_through_a_redirect(monkeypatch):
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"[]"

    def urlopen(request, timeout):
        sent.append(request)
        return Response()

    monkeypatch.setattr(cli.urllib.request, "urlopen", urlopen)
    assert cli.api("GET", "https://api.github.com/x", "test-token") == []
    [request] = sent
    assert request.unredirected_hdrs == {"Authorization": "Bearer test-token"}
    assert "Authorization" not in request.headers
