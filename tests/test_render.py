"""The renderers: names from the repository cannot add links, mentions, HTML, table columns,
workflow commands or SARIF links, and a check that did not run is never a pass."""

import json
import re

import pytest

from cleanbill import render
from cleanbill.model import Author, CheckResult, Evidence, Report, Status, Text

HOSTILE = "evil`|@octocat #12 <script>x</script> [link](https://example.com)\n::error::boom"


def make(*checks: CheckResult, login: str = "agent[bot]") -> Report:
    return Report(
        version="9.9.9",
        created="2026-12-01T10:00:00+00:00",
        base="a" * 40,
        head="b" * 40,
        merge_base="a" * 40,
        config="defaults",
        author=Author(login, "agent/x", "agent", Text("author {}", (login,))),
        checks=list(checks),
        repository="owner/repo",
        pull_request=7,
    )


def finding(path: str = "src/app.py", level: str = "fail") -> CheckResult:
    item = Evidence(
        Text("Exit code ignored: {}", (HOSTILE,)),
        level,
        path=path,
        line=3,
        rule="ignored-exit-code",
    )
    return CheckResult("loosened", Status.FAIL, Text("1 change loosens checks."), [item])


def outside_code(markdown: str) -> str:
    """The Markdown with every code span removed: what GitHub renders as text."""
    return re.sub(r"(`+) .*? \1", "", markdown)


def test_markdown_shows_names_only_as_code():
    text = render.markdown(make(finding(), login=HOSTILE))
    rest = outside_code(text)
    for unsafe in ("@octocat", "#12", "<script", "](", "::error"):
        assert unsafe not in rest
    assert "``" in text  # the backtick in the name lengthens the fence


def test_markdown_table_rows_keep_their_columns():
    why = Text("Deleted {}", ("a|b|c",))
    text = render.markdown(make(CheckResult("clobber", Status.FAIL, why)))
    row = next(line for line in text.splitlines() if line.startswith("| Clobbered code"))
    assert len(re.findall(r"(?<!\\)\|", row)) == 4


def test_markdown_escapes_its_own_prose():
    why = Text("[checks.tests] command <b> *x*")
    text = render.markdown(make(CheckResult("tests", Status.NOT_RUN, why)))
    assert r"\[checks.tests\] command \<b\> \*x\*" in text
    assert "| Tests fail first | **not run** |" in text


def test_text_escapes_control_characters():
    out = render.text(make(finding()))
    assert "\\n::error::boom" in out
    assert "\n::error" not in out


def test_json_report():
    data = render.as_json(
        make(finding(), CheckResult("shape", Status.PASS, Text("1 file."), metrics={"files": 1}))
    )
    assert data["cleanbill"] == 1
    assert data["result"] == "fail"
    assert data["counts"] == {"pass": 1, "warn": 0, "fail": 1, "not run": 0, "skipped": 0}
    assert data["author"] == {
        "login": "agent[bot]",
        "branch": "agent/x",
        "kind": "agent",
        "reason": "author agent[bot]",
    }
    loosened = data["checks"][0]
    assert loosened["evidence"][0] == {
        "level": "fail",
        "message": "Exit code ignored: " + HOSTILE.replace("\n", "\\n"),
        "path": "src/app.py",
        "line": 3,
        "rule": "ignored-exit-code",
    }
    assert data["checks"][1]["metrics"] == {"files": 1}
    json.dumps(data)


@pytest.mark.parametrize(
    ("statuses", "result"),
    [
        ([Status.PASS, Status.SKIPPED], "pass"),
        ([Status.PASS, Status.WARN], "warn"),
        ([Status.PASS, Status.NOT_RUN, Status.WARN], "incomplete"),
        ([Status.NOT_RUN, Status.FAIL], "fail"),
        ([Status.SKIPPED], "incomplete"),
    ],
)
def test_a_check_that_did_not_run_never_counts_as_a_pass(statuses, result):
    checks = [CheckResult("shape", status, Text("x")) for status in statuses]
    assert make(*checks).result == result


def test_sarif():
    not_run = CheckResult("tests", Status.NOT_RUN, Text("No [command]."))
    plan = CheckResult(
        "plan",
        Status.FAIL,
        Text("x"),
        [Evidence(Text("delete {}", ("aws_db_instance.main",)), resource="aws_db_instance.main")],
    )
    note = CheckResult(
        "shape", Status.WARN, Text("big"), [Evidence(Text("10 changed lines"), "note", path="a.py")]
    )
    data = render.sarif(make(finding("dir with space/app [1].py"), not_run, plan, note))
    run = data["runs"][0]
    [result] = run["results"]
    assert result["ruleId"] == "loosened/ignored-exit-code"
    assert result["level"] == "error"
    assert result["locations"][0]["physicalLocation"] == {
        "artifactLocation": {"uri": "dir%20with%20space/app%20%5B1%5D.py"},
        "region": {"startLine": 3},
    }
    assert "\\[link\\](https://example.com)" in result["message"]["text"]
    assert [rule["id"] for rule in run["tool"]["driver"]["rules"]] == ["loosened/ignored-exit-code"]
    assert run["tool"]["driver"]["version"] == "9.9.9"
    notes = [n["message"]["text"] for n in run["invocations"][0]["toolExecutionNotifications"]]
    assert notes == [
        "Tests fail first: not run: No \\[command\\].",
        "Destructive plan: delete aws_db_instance.main",
    ]
