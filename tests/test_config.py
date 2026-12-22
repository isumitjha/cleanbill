"""The config: defaults, mistakes as errors, and read from base so a change cannot loosen it."""

import pytest
from conftest import check, run

from cleanbill import cli
from cleanbill.config import ConfigError, parse


def test_defaults():
    config = parse("", "test")
    assert config.checks["tests"]["command"] == ""
    assert config.checks["shape"] == {
        "enabled": True,
        "max_files": 50,
        "max_lines": 1000,
        "severity": "advisory",
    }
    assert config.checks["tests"]["runner"] == "auto"
    assert not config.agents.any


def test_values_are_read():
    config = parse(
        '[checks.tests]\ncommand = "pytest -q"\nrunner = "pytest"\n\n'
        '[agents]\nlogins = ["a[bot]"]\nbranches = ["agent/", " "]\n',
        "test",
    )
    assert config.checks["tests"]["command"] == "pytest -q"
    assert config.checks["tests"]["runner"] == "pytest"
    assert config.agents.logins == ("a[bot]",)
    assert config.agents.branches == ("agent/",)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[checks.tset]\n", "unknown key 'tset'"),
        ("[checks.tests]\ncomand = 'x'\n", "unknown key 'comand'"),
        (
            "[checks.tests]\ntimeout = '5'\n",
            "checks.tests.timeout: expected a whole number above 0",
        ),
        ("[checks.tests]\ntimeout = 0\n", "expected a whole number above 0"),
        ("[checks.shape]\nenabled = 'no'\n", "expected true or false"),
        ("[checks.tests]\nrunner = 'nose'\n", "expected one of auto, pytest, other"),
        ("[checks.loosened]\nignore = 'vendor'\n", "expected a list of strings"),
        ("[agents]\nbots = []\n", "unknown key 'bots'"),
        ("checks = 1\n", "checks must be a table"),
        ("[checks\n", "test:"),
    ],
)
def test_mistakes_are_errors(text, message):
    with pytest.raises(ConfigError, match=message.replace("[", r"\[")):
        parse(text, "test")


def test_the_config_is_read_from_base_not_from_the_change(repo):
    repo.commit({".github/cleanbill.toml": "[checks.shape]\nmax_files = 1\n"}, "Config")
    repo.branch("pr")
    repo.commit(
        {".github/cleanbill.toml": "[checks.shape]\nmax_files = 100\n", "a.py": "1\n"}, "Raise it"
    )
    report = run()
    assert check(report, "shape")["status"] == "warn"
    assert report["config"].startswith(".github/cleanbill.toml at base ")


def test_without_a_config_on_base_the_defaults_apply(repo):
    repo.branch("pr")
    repo.commit({".github/cleanbill.toml": "[checks.shape]\nenabled = false\n"}, "Add a config")
    report = run()
    assert check(report, "shape")["status"] == "pass"
    assert report["config"].startswith("defaults: .github/cleanbill.toml is not on base ")


def test_an_invalid_config_on_base_is_an_error(repo, capsys):
    repo.commit({".github/cleanbill.toml": "[checks.shape]\nmax_files = -1\n"}, "Bad config")
    assert cli.main(["check", "--base=main"]) == 2
    assert "checks.shape.max_files: expected a whole number above 0" in capsys.readouterr().err


def test_another_config_path(repo):
    repo.commit({"ci/cleanbill.toml": "[checks.shape]\nenabled = false\n"}, "Config")
    repo.branch("pr")
    assert check(run("--config=ci/cleanbill.toml"), "shape")["status"] == "skipped"
