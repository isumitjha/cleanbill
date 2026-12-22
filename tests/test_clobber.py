"""Clobbered code, through clobbercheck: lines deleted that landed after the branch point."""

from conftest import check, run

APP = 'def greet(name):\n    return f"Hello, {name}"\n'
SHOUT = "\n\ndef shout(name):\n    return greet(name).upper()\n"


def diverge(repo):
    """Branch `pr` off main, then land Bob's `shout` on main as pull request #12, and merge main
    into `pr`. Leaves `pr` checked out; returns Bob's commit."""
    repo.commit({"app.py": APP}, "Add app")
    repo.branch("pr")
    repo.commit({"util.py": "def double(x):\n    return 2 * x\n"}, "Add util")
    repo.switch("main")
    landed = repo.commit({"app.py": APP + SHOUT}, "feat: shout (#12)", author="Bob")
    repo.switch("pr")
    repo.git("merge", "-q", "--no-edit", "main")
    return landed


def test_deleting_code_that_landed_after_the_branch_point_fails(repo):
    landed = diverge(repo)
    repo.commit({"app.py": APP}, "Tidy up")
    found = check(run(), "clobber")
    assert found["status"] == "fail"
    assert found["why"] == "Deletes 2 lines that landed after the branch point, from 1 commit."
    [item] = found["evidence"]
    assert item["path"] == "app.py"
    assert item["line"] == 5
    assert item["commit"] == landed
    assert item["message"].startswith("Deletes 2 lines (5-6) from feat: shout (#12), landed 20")


def test_keeping_later_code_passes(repo):
    diverge(repo)
    repo.commit({"util.py": "def double(x):\n    return x + x\n"}, "Rewrite util")
    found = check(run(), "clobber")
    assert (found["status"], found["evidence"]) == ("pass", [])


def test_a_deletion_the_change_allows_itself_is_a_warning(repo):
    diverge(repo)
    repo.commit({"app.py": APP}, "Drop shout\n\nAllow-Clobber: #12 (replaced by the new greeting)")
    found = check(run(), "clobber")
    assert found["status"] == "warn"
    assert found["evidence"][0]["level"] == "warn"
    message = found["evidence"][0]["message"]
    assert message.endswith(f"; allowed in {repo.git('rev-parse', 'HEAD')[:12]}")


def test_a_change_clobbercheck_refuses_did_not_run(repo):
    repo.commit({".github/cleanbill.toml": "[checks.clobber]\nmax_lines = 1\n"}, "Config")
    diverge(repo)
    repo.commit({"app.py": APP}, "Tidy up")
    found = check(run(), "clobber")
    assert found["status"] == "not run"
    assert "max-lines" in found["why"]
