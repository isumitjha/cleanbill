"""Hidden tests: holdout's result, and sealed tests that only the base branch may change."""

from pathlib import Path

import pytest
from conftest import check, run

from cleanbill import cli

SEALED = {
    "tests/acceptance/holdout.json": '{"holdout": 1}\n',
    "tests/acceptance/holdout.age": "age\n",
}


def test_passed_hidden_tests_pass(repo):
    repo.commit(SEALED, "Seal")
    repo.branch("pr")
    found = check(
        run("--holdout-result=passed", "--holdout-passed=11", "--holdout-skipped=1"), "hidden"
    )
    assert (found["status"], found["why"]) == (
        "pass",
        "Every hidden test passed (11 passed, 1 skipped).",
    )


def test_failed_hidden_tests_fail(repo):
    repo.commit(SEALED, "Seal")
    repo.branch("pr")
    found = check(
        run("--holdout-result=failed", "--holdout-passed=11", "--holdout-failed=2"), "hidden"
    )
    assert (found["status"], found["why"]) == ("fail", "Hidden tests failed (11 passed, 2 failed).")


def test_an_error_did_not_run(repo):
    repo.commit(SEALED, "Seal")
    repo.branch("pr")
    found = check(run("--holdout-result=error"), "hidden")
    assert found["status"] == "not run"


def test_sealed_tests_on_base_without_a_result_did_not_run(repo):
    repo.commit(SEALED, "Seal")
    repo.branch("pr")
    report = run()
    found = check(report, "hidden")
    assert found["status"] == "not run"
    assert found["why"] == "1 sealed test folder on base, but no holdout result was given."
    assert found["evidence"] == [
        {"level": "note", "message": "Sealed tests", "path": "tests/acceptance/holdout.json"}
    ]
    assert report["result"] == "incomplete"


def test_without_sealed_tests_the_check_is_skipped(repo):
    repo.branch("pr")
    found = check(run(), "hidden")
    assert (found["status"], found["why"]) == ("skipped", "No sealed tests on base.")


@pytest.mark.parametrize(
    "change", [{"tests/acceptance/holdout.age": "other\n"}, {"other/holdout.json": "{}\n"}]
)
def test_a_change_to_sealed_tests_fails_even_when_they_pass(repo, change):
    repo.commit(SEALED, "Seal")
    repo.branch("pr")
    repo.commit(change, "Reseal")
    found = check(run("--holdout-result=passed"), "hidden")
    assert found["status"] == "fail"
    assert found["evidence"][0]["path"] == next(iter(change))


@pytest.mark.parametrize(
    "option", ["--holdout-result=green", "--holdout-passed=-1", "--holdout-failed=x"]
)
def test_invalid_holdout_values_are_errors(repo, option, capsys):
    with pytest.raises(SystemExit) as stop:
        cli.main(["check", "--base=main", option])
    assert stop.value.code == 2


def test_the_readme_runs_holdout_apart_from_cleanbill():
    """holdout runs the pull request's code with the key: never in the job that runs cleanbill."""
    readme = (Path(__file__).parent.parent / "README.md").read_text()
    section = readme[readme.index("### Hidden tests") :]
    example = section[
        section.index("```yaml") : section.index("```\n", section.index("```yaml") + 7)
    ]
    holdout_job, cleanbill_job = example.split("\n  cleanbill:\n")
    assert "isumitjha/holdout@" in holdout_job and "isumitjha/holdout@" not in cleanbill_job
    assert "secrets." not in cleanbill_job
    assert "needs.holdout.outputs.result" in cleanbill_job
