"""Required checks: per-check severities decide whether the report stops the change."""

import json

import pytest
from conftest import check, run

from cleanbill import cli

LOOSE = "jobs:\n  t:\n    steps:\n      - run: pytest || true\n"
CI = "jobs:\n  t:\n    steps:\n      - run: pytest\n"


def setup(repo, config, change):
    repo.commit({".github/cleanbill.toml": config, ".github/workflows/ci.yml": CI}, "Base")
    repo.branch("pr")
    repo.commit(change, "Change")


def check_status(tmp_path, *args):
    out = tmp_path / "report.json"
    status = cli.main(["check", "--base=main", "--offline", f"--json={out}", *args])
    return status, json.loads(out.read_text())


def test_a_failing_required_check_exits_1_after_writing_the_report(repo, tmp_path, capsys):
    setup(repo, '[checks.loosened]\nseverity = "required"\n', {".github/workflows/ci.yml": LOOSE})
    status, report = check_status(tmp_path)
    assert status == 1
    assert report["blocked"] == ["loosened"]
    assert check(report, "loosened")["severity"] == "required"
    captured = capsys.readouterr()
    assert captured.err.strip() == "cleanbill: blocked by required checks: Loosened checks (fail)"
    assert "Blocked by required checks: Loosened checks (fail)" in captured.out


def test_an_advisory_failure_does_not_block(repo, tmp_path):
    setup(repo, "", {".github/workflows/ci.yml": LOOSE})
    status, report = check_status(tmp_path)
    assert (status, report["blocked"]) == (0, [])
    assert check(report, "loosened")["status"] == "fail"


def test_a_required_check_that_did_not_run_blocks(repo, tmp_path):
    setup(
        repo,
        '[checks.tests]\nseverity = "required"\n',
        {"tests/test_x.py": "def test_x():\n    pass\n"},
    )
    status, report = check_status(tmp_path)
    assert status == 1
    assert check(report, "tests")["status"] == "not run"


@pytest.mark.parametrize(("severity", "expected"), [("required", 0), ("strict", 1)])
def test_only_a_strict_check_blocks_on_a_warning(repo, tmp_path, severity, expected):
    setup(
        repo,
        f'[checks.shape]\nseverity = "{severity}"\nmax_files = 1\n',
        {"a.py": "1\n", "b.py": "2\n"},
    )
    status, report = check_status(tmp_path)
    assert check(report, "shape")["status"] == "warn"
    assert status == expected


def test_a_skipped_required_check_does_not_block(repo, tmp_path):
    setup(repo, '[checks.plan]\nseverity = "required"\n', {"a.py": "1\n"})
    status, report = check_status(tmp_path)
    assert (status, check(report, "plan")["status"]) == (0, "skipped")


def test_a_required_check_cannot_be_turned_off(repo, capsys):
    repo.commit(
        {".github/cleanbill.toml": '[checks.tests]\nseverity = "strict"\nenabled = false\n'}, "Base"
    )
    assert cli.main(["check", "--base=main"]) == 2
    assert "checks.tests: a strict check cannot be turned off" in capsys.readouterr().err


def test_lowering_a_severity_in_the_change_is_a_loosened_check(repo):
    setup(
        repo,
        '[checks.clobber]\nseverity = "strict"\n',
        {".github/cleanbill.toml": '[checks.clobber]\nseverity = "advisory"\n'},
    )
    found = check(run("--offline"), "loosened")
    assert [item["message"] for item in found["evidence"]] == [
        "Check made less strict: clobber strict -> advisory"
    ]


def test_the_markdown_marks_required_checks_and_what_blocks(repo, tmp_path):
    setup(repo, '[checks.loosened]\nseverity = "required"\n', {".github/workflows/ci.yml": LOOSE})
    out = tmp_path / "report.md"
    assert cli.main(["check", "--base=main", "--offline", f"--markdown={out}"]) == 1
    text = out.read_text()
    assert "**Blocked** by required checks: Loosened checks (fail)." in text
    assert "| Loosened checks | **fail** (required) |" in text
