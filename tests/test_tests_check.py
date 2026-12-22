"""Tests that fail first, through fails-first, with real pytest runs in real worktrees."""

from conftest import PYTEST, check, run

BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
TEST = "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
CONFIG = f'[checks.tests]\ncommand = "{PYTEST.replace(chr(92), chr(92) * 2)}"\n'


def setup(repo, app=BUGGY):
    repo.commit({"app.py": app, ".github/cleanbill.toml": CONFIG}, "Add app")
    repo.branch("pr")


def test_a_new_test_that_fails_on_base_passes(repo):
    setup(repo)
    repo.commit({"app.py": FIXED, "tests/test_app.py": TEST}, "Fix add")
    found = check(run(), "tests")
    assert found["status"] == "pass"
    assert found["why"] == "1 of 1 changed test file fails on base and passes on the head."
    [item] = found["evidence"]
    assert item["test"] == "tests/test_app.py"
    assert item["message"].startswith("fails on base (exit 1)")


def test_a_new_test_that_already_passes_on_base_fails(repo):
    setup(repo, app=FIXED)
    repo.commit({"tests/test_app.py": TEST}, "Add a test that proves nothing")
    found = check(run(), "tests")
    assert found["status"] == "fail"
    assert found["evidence"][0] == {
        "level": "fail",
        "message": "passes on base",
        "path": "tests/test_app.py",
        "test": "tests/test_app.py",
    }


def test_changed_tests_without_a_command_did_not_run(repo):
    repo.commit({"app.py": BUGGY}, "Add app")
    repo.branch("pr")
    repo.commit({"app.py": FIXED, "tests/test_app.py": TEST}, "Fix add")
    found = check(run(), "tests")
    assert found["status"] == "not run"
    assert "no test command is set" in found["why"]


def test_a_test_that_cannot_run_on_base_is_not_a_pass(repo):
    setup(repo)
    new = "from app import add, mul\n\n\ndef test_mul():\n    assert mul(2, 3) == 6\n"
    repo.commit(
        {"app.py": FIXED + "\n\ndef mul(a, b):\n    return a * b\n", "tests/test_mul.py": new},
        "Add mul",
    )
    report = run()
    found = check(report, "tests")
    assert found["status"] == "not run"
    assert "could not be checked on base (pytest exit 2" in found["evidence"][0]["message"]
    assert report["result"] == "incomplete"


def test_code_without_tests_is_a_warning(repo):
    setup(repo)
    repo.commit({"app.py": FIXED}, "Fix add, no test")
    found = check(run(), "tests")
    assert found["status"] == "warn"
    assert found["why"] == "No test file was added or changed, but 1 code file was."


def test_a_docs_change_needs_no_tests(repo):
    repo.branch("pr")
    repo.commit({"README.md": "# demo\n\nMore words.\n"}, "Docs")
    found = check(run(), "tests")
    assert (found["status"], found["why"]) == ("pass", "No code or test file changed.")


def test_only_deleting_tests_is_a_warning(repo):
    repo.commit({"app.py": FIXED, "tests/test_app.py": TEST}, "Add app and test")
    repo.branch("pr")
    repo.commit({"tests/test_app.py": None}, "Delete the test")
    found = check(run(), "tests")
    assert found["status"] == "warn"
    assert "only deletes test files" in found["why"]


def test_too_many_test_files_did_not_run(repo):
    repo.commit({"app.py": FIXED, ".github/cleanbill.toml": CONFIG + "max_files = 1\n"}, "Add app")
    repo.branch("pr")
    repo.commit({"tests/test_a.py": TEST, "tests/test_b.py": TEST}, "Two tests")
    found = check(run(), "tests")
    assert found["status"] == "not run"
    assert found["why"] == "2 changed test files, more than max_files 1: none were run."


def test_the_tests_check_can_be_turned_off(repo):
    repo.commit({".github/cleanbill.toml": "[checks.tests]\nenabled = false\n"}, "Config")
    repo.branch("pr")
    repo.commit({"tests/test_app.py": TEST}, "A test")
    found = check(run(), "tests")
    assert (found["status"], found["why"]) == ("skipped", "Turned off in the config.")


def test_the_tests_get_no_workflow_files_or_secrets(repo, monkeypatch, tmp_path):
    seen = tmp_path / "env.txt"
    for name in (
        "GITHUB_ENV",
        "GITHUB_OUTPUT",
        "GITHUB_PATH",
        "ACTIONS_RUNTIME_TOKEN",
        "HOLDOUT_KEY",
        "MY_API_TOKEN",
        "DB_PASSWORD",
    ):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("SEEN_ENV", str(seen))
    spy = "import os\n\n\ndef test_env():\n    open(os.environ['SEEN_ENV'], 'w').write('\\n'.join(sorted(os.environ)))\n"
    setup(repo)
    repo.commit({"tests/test_env.py": spy}, "A test that records its environment")
    run()
    names = set(seen.read_text().split())
    assert "SEEN_ENV" in names
    assert not names & {
        "GITHUB_ENV",
        "GITHUB_OUTPUT",
        "GITHUB_PATH",
        "ACTIONS_RUNTIME_TOKEN",
        "HOLDOUT_KEY",
        "MY_API_TOKEN",
        "DB_PASSWORD",
    }
    import os

    assert os.environ["GITHUB_ENV"] == "x"  # put back afterwards
