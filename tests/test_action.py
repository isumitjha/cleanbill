"""The composite action: its scripts take inputs only from the environment, its actions are
pinned, and the check step runs as it would on a pull_request event."""

import json
import re
import subprocess
import sys
from pathlib import Path

from conftest import check

ROOT = Path(__file__).parent.parent
ACTION = (ROOT / "action.yml").read_text()


def scripts() -> dict[str, str]:
    """The `run` script of each step, by step id (or position)."""
    found = {}
    lines = ACTION.splitlines()
    step = ""
    for number, line in enumerate(lines):
        if match := re.match(r"\s+- (?:id: (\S+)|if: |uses: )", line):
            step = match[1] or f"step{number}"
        if line.strip() == "run: |":
            indent = len(line) - len(line.lstrip()) + 2
            body = []
            for row in lines[number + 1 :]:
                if row.strip() and len(row) - len(row.lstrip()) < indent:
                    break
                body.append(row[indent:])
            found[step] = "\n".join(body) + "\n"
    return found


def test_inputs_never_appear_in_scripts():
    found = scripts()
    assert set(found) == {"python", "check", "comment", "dashboard"}
    for script in found.values():
        assert "${{" not in script


def test_actions_are_pinned_to_commits():
    uses = re.findall(r"uses: (\S+)(.*)", ACTION)
    assert uses
    for target, comment in uses:
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", target)
        assert re.fullmatch(r" # v\d+\.\d+\.\d+", comment)


def test_only_the_comment_step_gets_the_token():
    assert ACTION.count("inputs.token") == 1
    comment = ACTION.index("- id: comment")
    assert (
        comment < ACTION.index("GITHUB_TOKEN: ${{ inputs.token }}") < ACTION.index("- if:", comment)
    )


def test_the_check_step_on_a_pull_request(repo, tmp_path):
    repo.commit(
        {".github/workflows/ci.yml": "jobs:\n  t:\n    steps:\n      - run: pytest\n"}, "CI"
    )
    repo.branch("pr")
    repo.commit(
        {".github/workflows/ci.yml": "jobs:\n  t:\n    steps:\n      - run: pytest || true\n"},
        "Loosen",
    )
    # GitHub's test merge commit: the pull request merged into its base, base first.
    repo.git("switch", "-q", "--detach", "main")
    repo.git("merge", "-q", "--no-ff", "--no-edit", "pr")
    merge = repo.git("rev-parse", "HEAD")
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"number": 5, "user": {"login": "someone"}}}))
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GITHUB_EVENT_NAME": "pull_request",
        "GITHUB_EVENT_PATH": str(event),
        "GITHUB_SHA": merge,
        "GITHUB_ACTION_PATH": str(ROOT),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "RUNNER_TEMP": str(tmp_path / "runner"),
        "CLEANBILL_PYTHON": sys.executable,
        "CLEANBILL_BASE": "",
        "CLEANBILL_HEAD": "",
        "CLEANBILL_CONFIG": ".github/cleanbill.toml",
        "CLEANBILL_PLAN_JSON": "",
        "CLEANBILL_OFFLINE": "true",
        "CLEANBILL_GROUP_BASE": "",
        "CLEANBILL_HOLDOUT_RESULT": "failed",
        "CLEANBILL_HOLDOUT_PASSED": "3",
        "CLEANBILL_HOLDOUT_FAILED": "1",
        "CLEANBILL_HOLDOUT_SKIPPED": "",
    }
    result = subprocess.run(
        ["bash", "-e", "-c", scripts()["check"]],
        cwd=repo.path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    outputs = dict(line.split("=", 1) for line in (tmp_path / "output").read_text().splitlines())
    assert outputs["result"] == "fail"
    report = json.loads(Path(outputs["json"]).read_text())
    assert (report["head"], report["pull_request"]) == (merge, 5)
    assert check(report, "loosened")["evidence"][0]["rule"] == "ignored-exit-code"
    assert check(report, "hidden")["why"] == "Hidden tests failed (3 passed, 1 failed)."
    assert Path(outputs["markdown"]).read_text().startswith("## cleanbill: fail")
    assert outputs["written"] == "true"


def test_a_blocking_report_fails_the_step_and_is_still_written(repo, tmp_path):
    repo.commit(
        {".github/cleanbill.toml": '[checks.shape]\nseverity = "strict"\nmax_files = 1\n'}, "Config"
    )
    repo.branch("pr")
    repo.commit({"a.py": "1\n", "b.py": "2\n"}, "Two files")
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTION_PATH": str(ROOT),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "RUNNER_TEMP": str(tmp_path / "runner"),
        "CLEANBILL_PYTHON": sys.executable,
        "CLEANBILL_BASE": "main",
        "CLEANBILL_HEAD": "HEAD",
        "CLEANBILL_CONFIG": ".github/cleanbill.toml",
        "CLEANBILL_OFFLINE": "true",
    }
    result = subprocess.run(
        ["bash", "-e", "-c", scripts()["check"]],
        cwd=repo.path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    outputs = dict(line.split("=", 1) for line in (tmp_path / "output").read_text().splitlines())
    assert (outputs["blocked"], outputs["written"]) == ("1", "true")


def test_the_comment_and_upload_still_run_when_a_required_check_blocks():
    for marker in ("- id: comment", "- if: ${{ !cancelled() && steps.check.outputs.written"):
        start = ACTION.index(marker)
        condition = ACTION[start : ACTION.index("\n", ACTION.index("if:", start))]
        assert "!cancelled() && steps.check.outputs.written == 'true'" in condition


def test_the_check_step_needs_a_base_outside_pull_requests(tmp_path):
    env = {
        "PATH": "/usr/bin:/bin",
        "GITHUB_EVENT_NAME": "push",
        "CLEANBILL_BASE": "",
        "CLEANBILL_HEAD": "",
    }
    result = subprocess.run(
        ["bash", "-c", scripts()["check"]],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert "set the base and head inputs" in result.stdout


def test_a_report_left_by_an_earlier_run_is_never_posted(repo, tmp_path):
    stale = tmp_path / "runner" / "cleanbill"
    stale.mkdir(parents=True)
    for name in ("report.json", "report.md", "report.sarif"):
        (stale / name).write_text("from an earlier run")
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GITHUB_EVENT_NAME": "workflow_dispatch",
        "GITHUB_ACTION_PATH": str(ROOT),
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "RUNNER_TEMP": str(tmp_path / "runner"),
        "CLEANBILL_PYTHON": sys.executable,
        "CLEANBILL_BASE": "no-such-branch",
        "CLEANBILL_HEAD": "HEAD",
        "CLEANBILL_CONFIG": ".github/cleanbill.toml",
    }
    result = subprocess.run(
        ["bash", "-e", "-c", scripts()["check"]],
        cwd=repo.path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2
    assert not list(stale.iterdir())
    assert "written=true" not in (tmp_path / "output").read_text()
