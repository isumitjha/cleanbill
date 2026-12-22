"""Size signals, and which pull requests count as coming from coding agents."""

import pytest
from conftest import check, run

from cleanbill import agents
from cleanbill.config import Agents


def test_a_small_change_passes_with_its_numbers(repo):
    repo.branch("pr")
    repo.commit({"a.py": "x = 1\ny = 2\n"}, "One")
    repo.commit({"a.py": "x = 1\n", "logo.png": b"\x89PNG\0\0"}, "Two")
    found = check(run(), "shape")
    assert found["status"] == "pass"
    assert found["metrics"] == {
        "files": 2,
        "additions": 1,
        "deletions": 0,
        "binary_files": 1,
        "commits": 2,
    }
    assert found["why"] == "2 files, +1 -0 lines, 2 commits, 1 binary file."


def test_a_large_change_is_a_warning_naming_the_largest_files(repo):
    repo.commit(
        {".github/cleanbill.toml": "[checks.shape]\nmax_files = 2\nmax_lines = 5\n"}, "Config"
    )
    repo.branch("pr")
    repo.commit({"a.py": "x\n" * 10, "b.py": "y\n", "c.py": "z\n" * 3, "d.py": "w\n"}, "Big")
    found = check(run(), "shape")
    assert found["status"] == "warn"
    assert "more than 2 files and more than 5 changed lines" in found["why"]
    assert [item["path"] for item in found["evidence"]] == ["a.py", "c.py", "b.py"]


RULES = Agents(
    logins=("Build-Agent[bot]",),
    trailers=("Agent-Run", "Co-authored-by: *agent*"),
    branches=("agent/",),
)


@pytest.mark.parametrize(
    ("login", "branch", "found", "kind", "reason"),
    [
        ("build-agent[bot]", "fix", [], "agent", "author build-agent[bot]"),
        ("build-agentb", "fix", [], "human", "no agent rule matched"),
        ("alice", "agent/fix-1", [], "agent", "branch agent/fix-1"),
        (
            "alice",
            "fix",
            [("a" * 40, "agent-run", "42")],
            "agent",
            "trailer agent-run in aaaaaaaaaaaa",
        ),
        (
            "alice",
            "fix",
            [("b" * 40, "Co-authored-by", "Helper Agent <x@example.com>")],
            "agent",
            "trailer Co-authored-by in bbbbbbbbbbbb",
        ),
        (
            "alice",
            "fix",
            [("c" * 40, "Co-authored-by", "Bob <bob@example.com>")],
            "human",
            "no agent rule matched",
        ),
    ],
)
def test_classify(login, branch, found, kind, reason):
    author = agents.classify(RULES, login, branch, found)
    assert (author.kind, author.reason.render()) == (kind, reason)


def test_without_rules_the_author_is_unknown():
    assert agents.classify(Agents(), "someone[bot]", "agent/x", []).kind == "unknown"


def test_a_commit_trailer_marks_the_pull_request_as_an_agents(repo):
    repo.commit({".github/cleanbill.toml": '[agents]\ntrailers = ["Agent-Run"]\n'}, "Config")
    repo.branch("pr")
    repo.commit({"a.py": "x = 1\n"}, "Change\n\nAgent-Run: 1234")
    author = run()["author"]
    assert (author["kind"], author["login"], author["branch"]) == ("agent", None, None)
    assert author["reason"].startswith("trailer Agent-Run in ")


def test_the_branch_and_login_options_are_used(repo):
    repo.commit({".github/cleanbill.toml": '[agents]\nbranches = ["agent/"]\n'}, "Config")
    repo.branch("pr")
    author = run("--author=alice", "--branch=agent/fix")["author"]
    assert author == {
        "login": "alice",
        "branch": "agent/fix",
        "kind": "agent",
        "reason": "branch agent/fix",
    }
