"""Provenance, through trustgate, against a stand-in registry: the tests make no network request."""

from conftest import check, run, uv_lock

OLD = "demo_sdk-0.9.0-py3-none-any.whl"
NEW = "demo_sdk-0.10.0-py3-none-any.whl"


def update(repo, files=None):
    repo.commit({"uv.lock": uv_lock({"demo-sdk": "0.9.0"}), **(files or {})}, "Lock")
    repo.branch("pr")
    repo.commit({"uv.lock": uv_lock({"demo-sdk": "0.10.0"})}, "Update demo-sdk")


def test_a_release_without_provenance_is_a_downgrade(repo, isolated):
    isolated.pypi("demo-sdk", "0.9.0", OLD)
    update(repo)
    found = check(run(), "provenance")
    assert found["status"] == "warn"
    assert (
        found["why"]
        == "1 lockfile changed: 1 provenance downgrade, 0 publisher changes, 0 not checked."
    )
    assert found["evidence"] == [
        {
            "level": "warn",
            "message": "0.9.0 -> 0.10.0: provenance yes -> no",
            "path": "uv.lock",
            "line": 6,
            "resource": "demo-sdk",
        }
    ]
    assert sorted(isolated.asked) == [
        f"https://pypi.org/integrity/demo-sdk/0.10.0/{NEW}/provenance",
        f"https://pypi.org/integrity/demo-sdk/0.9.0/{OLD}/provenance",
    ]


def test_the_same_provenance_passes(repo, isolated):
    isolated.pypi("demo-sdk", "0.9.0", OLD)
    isolated.pypi("demo-sdk", "0.10.0", NEW)
    update(repo)
    assert check(run(), "provenance")["status"] == "pass"


def test_a_new_publisher_is_a_warning(repo, isolated):
    isolated.pypi("demo-sdk", "0.9.0", OLD)
    isolated.pypi("demo-sdk", "0.10.0", NEW, repository="someone-else/demo-sdk")
    update(repo)
    found = check(run(), "provenance")
    assert found["status"] == "warn"
    assert found["evidence"][0]["message"] == (
        "0.9.0 -> 0.10.0: now built by GitHub someone-else/demo-sdk release.yml, "
        "before by GitHub example-org/demo-sdk release.yml"
    )


def test_no_lockfile_change_asks_nothing(repo, isolated):
    repo.branch("pr")
    repo.commit({"app.py": "x = 1\n"}, "Code")
    found = check(run(), "provenance")
    assert (found["status"], found["why"]) == ("pass", "No lockfile changed.")
    assert isolated.asked == []


def test_offline_with_a_changed_lockfile_did_not_run(repo, isolated):
    update(repo)
    found = check(run("--offline"), "provenance")
    assert (found["status"], found["why"]) == (
        "not run",
        "1 lockfile changed; registry lookups are off.",
    )
    assert isolated.asked == []


def test_a_registry_error_is_not_a_pass(repo, isolated):
    isolated.pypi("demo-sdk", "0.9.0", OLD)
    url = f"https://pypi.org/integrity/demo-sdk/0.10.0/{NEW}/provenance"
    isolated.answers[url] = (500, b"oops")
    update(repo)
    report = run()
    found = check(report, "provenance")
    assert found["status"] == "not run"
    assert "could not be checked" in found["evidence"][0]["message"]
    assert report["result"] == "incomplete"


def test_an_expected_downgrade_listed_on_base_passes(repo, isolated):
    isolated.pypi("demo-sdk", "0.9.0", OLD)
    update(repo, {".trustgate-allow": "demo-sdk\n"})
    found = check(run(), "provenance")
    assert found["status"] == "pass"
    assert found["evidence"][0]["level"] == "note"


def test_a_change_cannot_allow_its_own_downgrade(repo, isolated):
    isolated.pypi("demo-sdk", "0.9.0", OLD)
    repo.commit({"uv.lock": uv_lock({"demo-sdk": "0.9.0"})}, "Lock")
    repo.branch("pr")
    repo.commit(
        {"uv.lock": uv_lock({"demo-sdk": "0.10.0"}), ".trustgate-allow": "demo-sdk\n"}, "Update"
    )
    assert check(run(), "provenance")["status"] == "warn"


def test_a_new_lockfile_has_nothing_to_compare(repo, isolated):
    repo.branch("pr")
    repo.commit({"web/uv.lock": uv_lock({"demo-sdk": "0.10.0"})}, "New project")
    found = check(run(), "provenance")
    assert found["status"] == "warn"
    assert found["evidence"][0]["path"] == "web/uv.lock"
    assert isolated.asked == []


def test_an_unreadable_lockfile_names_no_temporary_path(repo, isolated):
    repo.commit({"uv.lock": uv_lock({"demo-sdk": "0.9.0"})}, "Lock")
    repo.branch("pr")
    repo.commit({"uv.lock": "this is not toml ["}, "Break it")
    found = check(run(), "provenance")
    assert found["status"] == "not run"
    message = found["evidence"][0]["message"]
    assert message.startswith("trustgate: head/uv.lock")
    assert "cleanbill-" not in message
