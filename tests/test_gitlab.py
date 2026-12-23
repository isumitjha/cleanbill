"""GitLab CI merge request pipelines: the base, author and merge request from the pipeline's
variables, a Code Quality report, and GitLab CI's own ways to loosen a pipeline."""

import json

import pytest
from conftest import check, run

from cleanbill import cli


@pytest.fixture
def gitlab(repo, monkeypatch):
    """A merge request pipeline on branch `pr`, as GitLab sets its variables."""
    base = repo.git("rev-parse", "HEAD")
    repo.branch("pr")
    repo.commit({"app.py": "x = 1  # noqa\n"}, "Change")
    for name, value in {
        "GITLAB_CI": "true",
        "CI_MERGE_REQUEST_DIFF_BASE_SHA": base,
        "CI_MERGE_REQUEST_IID": "17",
        "CI_PROJECT_PATH": "group/project",
        "GITLAB_USER_LOGIN": "helper-bot",
        "CI_MERGE_REQUEST_SOURCE_BRANCH_NAME": "agent/fix",
    }.items():
        monkeypatch.setenv(name, value)
    return base


def test_the_merge_request_comes_from_the_pipeline(repo, gitlab):
    report = run("--gitlab", base="")
    assert report["merge_base"] == gitlab
    assert (report["repository"], report["pull_request"]) == ("group/project", 17)
    assert (report["author"]["login"], report["author"]["branch"]) == ("helper-bot", "agent/fix")


def test_a_merged_results_pipeline_uses_the_target_commit(repo, gitlab, monkeypatch):
    target = repo.git("rev-parse", "HEAD~1")
    monkeypatch.setenv("CI_MERGE_REQUEST_DIFF_BASE_SHA", "0" * 40)
    monkeypatch.setenv("CI_MERGE_REQUEST_TARGET_BRANCH_SHA", target)
    assert run("--gitlab", base="")["base"] == target


def test_the_base_option_wins(repo, gitlab, monkeypatch):
    monkeypatch.setenv("CI_MERGE_REQUEST_DIFF_BASE_SHA", "0" * 40)
    assert run("--gitlab", base="main")["base"] == gitlab


def test_outside_a_merge_request_pipeline_a_base_is_needed(repo, capsys):
    assert cli.main(["check", "--gitlab"]) == 2
    assert "give --base" in capsys.readouterr().err


def test_github_and_gitlab_modes_exclude_each_other(repo):
    with pytest.raises(SystemExit) as stop:
        cli.main(["check", "--github", "--gitlab", "--base=main"])
    assert stop.value.code == 2


def test_the_code_quality_report(repo, gitlab, tmp_path):
    out = tmp_path / "gl-code-quality-report.json"
    assert cli.main(["check", "--gitlab", "--offline", f"--codequality={out}"]) == 0
    [item] = json.loads(out.read_text())
    assert len(item.pop("fingerprint")) == 64
    assert item == {
        "description": "Loosened checks: Check suppressed in code: x = 1  # noqa",
        "check_name": "loosened/inline-suppression",
        "severity": "minor",
        "location": {"path": "app.py", "lines": {"begin": 1}},
    }


def test_code_quality_fingerprints_differ_and_failures_are_major(repo, tmp_path):
    workflow = "jobs:\n  t:\n    steps:\n      - run: pytest\n"
    repo.commit({".github/workflows/ci.yml": workflow}, "CI")
    repo.branch("pr")
    loose = workflow.replace("pytest", "pytest || true")
    repo.commit(
        {"a.py": "x = 1  # noqa\n", "b.py": "x = 1  # noqa\n", ".github/workflows/ci.yml": loose},
        "Three",
    )
    out = tmp_path / "cq.json"
    assert cli.main(["check", "--base=main", "--offline", f"--codequality={out}"]) == 0
    found = json.loads(out.read_text())
    assert len({item["fingerprint"] for item in found}) == len(found) == 3
    assert sorted(item["severity"] for item in found) == ["major", "minor", "minor"]


@pytest.mark.parametrize(
    ("added", "rule"),
    [("  allow_failure: true\n", "continue-on-error"), ("  when: never\n", "disabled-job")],
)
def test_gitlab_ci_loosening(repo, added, rule):
    pipeline = "test:\n  script:\n    - pytest\n"
    repo.commit({".gitlab-ci.yml": pipeline}, "Pipeline")
    repo.branch("pr")
    repo.commit({".gitlab-ci.yml": pipeline + added}, "Loosen")
    found = check(run("--offline"), "loosened")
    assert [(item["rule"], item["path"], item["line"]) for item in found["evidence"]] == [
        (rule, ".gitlab-ci.yml", 4)
    ]


def test_removing_a_gitlab_ci_test_command_fails(repo):
    pipeline = "test:\n  script:\n    - pytest\n    - ruff check .\n"
    repo.commit({".gitlab-ci.yml": pipeline}, "Pipeline")
    repo.branch("pr")
    repo.commit({".gitlab-ci.yml": pipeline.replace("    - ruff check .\n", "")}, "Drop lint")
    found = check(run("--offline"), "loosened")
    assert found["evidence"][0]["message"] == "Check command removed from CI: - ruff check ."


JOB = """\
cleanbill:
  image: python:3.13
  script:
    - cleanbill check --gitlab --codequality gl-code-quality-report.json
test:
  script:
    - pytest
"""


@pytest.mark.parametrize(
    ("after", "messages"),
    [
        (
            JOB.replace("--gitlab", "--gitlab --config nothing.toml"),
            [
                "Job that runs cleanbill added or changed",
                "Job that runs cleanbill removed or changed",
            ],
        ),
        ("test:\n  script:\n    - pytest\n", ["Job that runs cleanbill removed or changed"]),
    ],
)
def test_changing_or_removing_the_job_that_runs_cleanbill_fails(repo, after, messages):
    repo.commit({".gitlab-ci.yml": JOB}, "Pipeline")
    repo.branch("pr")
    repo.commit({".gitlab-ci.yml": after}, "Change the pipeline")
    found = check(run("--offline"), "loosened")
    assert [item["message"].split(":")[0] for item in found["evidence"]] == messages
    assert {item["rule"] for item in found["evidence"]} == {"cleanbill-step-changed"}


@pytest.mark.parametrize(
    ("added", "rule"),
    [
        ("  allow_failure:\n    exit_codes: [1]\n", "continue-on-error"),
        ("  when: manual\n", "disabled-job"),
    ],
)
def test_more_gitlab_ci_loosening(repo, added, rule):
    pipeline = "test:\n  script:\n    - pytest\n"
    repo.commit({".gitlab-ci.yml": pipeline}, "Pipeline")
    repo.branch("pr")
    repo.commit({".gitlab-ci.yml": pipeline + added}, "Loosen")
    found = check(run("--offline"), "loosened")
    assert [(item["rule"], item["line"]) for item in found["evidence"]] == [(rule, 4)]


def test_a_manual_job_that_runs_no_check_is_fine(repo):
    pipeline = "test:\n  script:\n    - pytest\n"
    repo.commit({".gitlab-ci.yml": pipeline}, "Pipeline")
    repo.branch("pr")
    repo.commit(
        {".gitlab-ci.yml": pipeline + "deploy:\n  script:\n    - ./deploy.sh\n  when: manual\n"},
        "Deploy",
    )
    assert check(run("--offline"), "loosened")["status"] == "pass"
