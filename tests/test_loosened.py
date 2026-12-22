"""Loosened checks: each rule family on a real change, and the settings parsers on their own."""

import pytest
from conftest import check, run

from cleanbill.checks import loosened

WORKFLOW = """\
name: CI
on: pull_request
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - run: uv run pytest -q
      - run: uv run ruff check .
"""


def change(repo, before, after):
    """Commit `before` on main and `after` on a branch, and return the loosened check."""
    repo.commit(before, "Base")
    repo.branch("pr")
    repo.commit(after, "Change")
    return check(run("--offline"), "loosened")


def findings(found):
    return [
        (item["rule"], item["level"], item.get("path"), item.get("line"))
        for item in found["evidence"]
    ]


def test_continue_on_error_fails_with_its_line(repo):
    after = WORKFLOW.replace(
        "      - run: uv run pytest -q\n",
        "      - run: uv run pytest -q\n        continue-on-error: true\n",
    )
    found = change(
        repo, {".github/workflows/ci.yml": WORKFLOW}, {".github/workflows/ci.yml": after}
    )
    assert found["status"] == "fail"
    assert findings(found) == [("continue-on-error", "fail", ".github/workflows/ci.yml", 9)]
    assert (
        found["evidence"][0]["message"]
        == "A failing step no longer fails the run: continue-on-error: true"
    )


def test_an_ignored_exit_code_and_a_disabled_job_fail(repo):
    after = WORKFLOW.replace("    runs-on:", "    if: false\n    runs-on:").replace(
        "pytest -q", "pytest -q || true"
    )
    found = change(
        repo, {".github/workflows/ci.yml": WORKFLOW}, {".github/workflows/ci.yml": after}
    )
    assert sorted(f[0] for f in findings(found)) == ["disabled-job", "ignored-exit-code"]


def test_removing_a_check_command_fails_but_moving_it_passes(repo):
    without = WORKFLOW.replace("      - run: uv run ruff check .\n", "")
    found = change(
        repo, {".github/workflows/ci.yml": WORKFLOW}, {".github/workflows/ci.yml": without}
    )
    assert findings(found) == [("removed-check-command", "fail", ".github/workflows/ci.yml", None)]
    assert (
        found["evidence"][0]["message"]
        == "Check command removed from CI: - run: uv run ruff check ."
    )


def test_a_check_moved_to_another_workflow_is_not_removed(repo):
    without = WORKFLOW.replace("      - run: uv run ruff check .\n", "")
    lint = "name: Lint\non: pull_request\njobs:\n  lint:\n    runs-on: ubuntu-latest\n    steps:\n      - run: uv run ruff check .\n"
    found = change(
        repo,
        {".github/workflows/ci.yml": WORKFLOW},
        {".github/workflows/ci.yml": without, ".github/workflows/lint.yml": lint},
    )
    assert found["status"] == "pass"


def test_a_deleted_workflow_takes_its_checks_with_it(repo):
    found = change(repo, {".github/workflows/ci.yml": WORKFLOW}, {".github/workflows/ci.yml": None})
    assert {f[0] for f in findings(found)} == {"removed-check-command"}
    assert found["evidence"][0]["message"].startswith("Check removed with the workflow: ")


def test_lowering_fail_under_fails_with_both_values(repo):
    before = '[project]\nname = "demo"\n\n[tool.coverage.report]\nfail_under = 90\n'
    found = change(repo, {"pyproject.toml": before}, {"pyproject.toml": before.replace("90", "80")})
    assert findings(found) == [("coverage-lowered", "fail", "pyproject.toml", 5)]
    assert found["evidence"][0]["message"] == "Coverage fail_under: 90 -> 80"


def test_removing_fail_under_fails(repo):
    before = "[tool.coverage.report]\nfail_under = 90\nshow_missing = true\n"
    after = "[tool.coverage.report]\nshow_missing = true\n"
    found = change(repo, {"pyproject.toml": before}, {"pyproject.toml": after})
    assert [item["message"] for item in found["evidence"]] == ["Coverage fail_under: 90 -> removed"]


def test_raising_fail_under_passes(repo):
    before = "[tool.coverage.report]\nfail_under = 90\n"
    found = change(repo, {"pyproject.toml": before}, {"pyproject.toml": before.replace("90", "95")})
    assert found["status"] == "pass"


def test_ruff_rules_ignored_or_no_longer_selected_fail(repo):
    before = '[tool.ruff.lint]\nselect = ["E", "F", "B"]\nignore = []\n'
    after = '[tool.ruff.lint]\nselect = ["E", "F"]\nignore = ["E501"]\n'
    found = change(repo, {"pyproject.toml": before}, {"pyproject.toml": after})
    messages = sorted(item["message"] for item in found["evidence"])
    assert messages == ["Ruff rules ignored: E501", "Ruff rules no longer selected: B"]
    assert {item["line"] for item in found["evidence"]} == {2, 3}


def test_pytest_and_mypy_loosening_fail(repo):
    before = (
        '[tool.pytest.ini_options]\naddopts = "--strict-markers --cov-fail-under=85"\n'
        'filterwarnings = ["error"]\n\n[tool.mypy]\nstrict = true\n'
    )
    after = (
        '[tool.pytest.ini_options]\naddopts = "--cov-fail-under=70 --deselect tests/test_x.py::test_y"\n\n'
        "[tool.mypy]\nstrict = false\nignore_missing_imports = true\n"
    )
    found = change(repo, {"pyproject.toml": before}, {"pyproject.toml": after})
    assert sorted(item["message"] for item in found["evidence"]) == [
        "Tests left out by pytest: --deselect tests/test_x.py::test_y",
        "Warnings no longer fail tests: error",
        "mypy checks turned off: strict",
        "mypy settings that relax checking: ignore_missing_imports",
        "pytest --cov-fail-under: 85 -> 70",
        "pytest options removed: --strict-markers",
    ]


def test_ini_files_are_read_too(repo):
    before = "[coverage:report]\nfail_under = 95\n\n[mypy]\ndisallow_untyped_defs = True\n"
    after = "[coverage:report]\nfail_under = 60\n\n[mypy]\ndisallow_untyped_defs = False\n"
    found = change(repo, {"setup.cfg": before}, {"setup.cfg": after})
    assert sorted(item["message"] for item in found["evidence"]) == [
        "Coverage fail_under: 95 -> 60",
        "mypy checks turned off: disallow_untyped_defs",
    ]


def test_tsconfig_with_comments_and_trailing_commas(repo):
    before = '{\n  // strict mode\n  "compilerOptions": {\n    "strict": true,\n    "noImplicitAny": true,\n  },\n}\n'
    after = before.replace('"noImplicitAny": true', '"noImplicitAny": false')
    found = change(repo, {"tsconfig.json": before}, {"tsconfig.json": after})
    assert sorted(item["message"] for item in found["evidence"]) == [
        "TypeScript checks no longer on: noImplicitAny",
        "TypeScript checks set to false: noImplicitAny",
    ]
    assert found["evidence"][0]["line"] == 5


def test_eslint_rules_turned_off_in_json_and_js(repo):
    rc = '{"rules": {"no-unused-vars": "error", "eqeqeq": ["error", "always"]}}\n'
    flat = "export default [\n  {\n    rules: {\n      eqeqeq: 'error',\n    },\n  },\n];\n"
    found = change(
        repo,
        {".eslintrc.json": rc, "eslint.config.js": flat},
        {
            ".eslintrc.json": rc.replace('["error", "always"]', '"off"'),
            "eslint.config.js": flat.replace("eqeqeq: 'error'", "eqeqeq: 'off'"),
        },
    )
    assert sorted(item["message"] for item in found["evidence"]) == [
        "ESLint rule turned off: eqeqeq",
        "ESLint rules turned off: eqeqeq",
    ]


def test_coverage_thresholds_in_package_json_vitest_and_codecov(repo):
    package = '{"scripts": {"test": "jest", "lint": "eslint ."}, "jest": {"coverageThreshold": {"global": {"lines": 90}}}}\n'
    vitest = "export default {\n  test: { coverage: { thresholds: { lines: 80 } } },\n};\n"
    codecov = "coverage:\n  status:\n    project:\n      default:\n        target: 85%\n        threshold: 1%\n"
    found = change(
        repo,
        {"package.json": package, "vitest.config.ts": vitest, "codecov.yml": codecov},
        {
            "package.json": package.replace('"lines": 90', '"lines": 70').replace(
                ', "lint": "eslint ."', ""
            ),
            "vitest.config.ts": vitest.replace("lines: 80", "lines: 50"),
            "codecov.yml": codecov.replace("85%", "60%").replace("1%", "5%"),
        },
    )
    assert sorted(item["message"] for item in found["evidence"]) == [
        "Coverage lines 80 -> 50: test: { coverage: { thresholds: { lines: 50 } } },",
        "Coverage target 85 -> 60: target: 60%",
        "Coverage threshold 1 -> 5: threshold: 5%",
        "Coverage threshold: jest global.lines 90 -> 70",
        "package.json scripts removed: lint",
    ]
    rules = sorted(item["rule"] for item in found["evidence"])
    assert rules == ["coverage-lowered"] * 4 + ["removed-check-command"]


def test_a_removed_pre_commit_hook_fails(repo):
    config = "repos:\n  - repo: local\n    hooks:\n      - id: ruff\n      - id: mypy\n"
    found = change(
        repo,
        {".pre-commit-config.yaml": config},
        {".pre-commit-config.yaml": config.replace("      - id: mypy\n", "")},
    )
    assert [item["message"] for item in found["evidence"]] == ["pre-commit hook removed: mypy"]


def test_skip_markers_fail_and_removed_assertions_warn(repo):
    test = "def test_add():\n    assert 1 + 1 == 2\n    assert 2 + 2 == 4\n"
    marker = "@pytest.mark." + "skip"  # test data for the rule, built so no tool reads it as one
    after = f"import pytest\n\n\n{marker}\ndef test_add():\n    assert 1 + 1 == 2\n"
    found = change(repo, {"tests/test_math.py": test}, {"tests/test_math.py": after})
    assert found["status"] == "fail"
    assert findings(found) == [
        ("skip-added", "fail", "tests/test_math.py", 4),
        ("assertion-removed", "warn", "tests/test_math.py", 6),
    ]


def test_inline_suppressions_in_code_are_warnings(repo):
    found = change(
        repo,
        {"app.py": "import os\n", "notes.md": "x\n"},
        {"app.py": "import os  # noqa: F401\n", "notes.md": "Use # noqa sparingly\n"},
    )
    assert found["status"] == "warn"
    assert findings(found) == [("inline-suppression", "warn", "app.py", 1)]


def test_ignored_paths_are_left_out(repo):
    config = '[checks.loosened]\nignore = ["vendor/**"]\n'
    before = "[tool.coverage.report]\nfail_under = 90\n"
    found = change(
        repo,
        {".github/cleanbill.toml": config, "vendor/lib/pyproject.toml": before},
        {"vendor/lib/pyproject.toml": before.replace("90", "10")},
    )
    assert found["status"] == "pass"


def test_turning_checks_off_in_the_config_fails(repo):
    before = '[checks.tests]\ncommand = "pytest"\n\n[checks.shape]\nmax_files = 20\n'
    after = "[checks.tests]\nenabled = false\n\n[checks.shape]\nmax_files = 200\n"
    found = change(repo, {".github/cleanbill.toml": before}, {".github/cleanbill.toml": after})
    assert sorted(item["message"] for item in found["evidence"]) == [
        "Checks turned off: tests",
        "Size threshold raised: shape.max_files 20 -> 200",
        "Test command removed: pytest",
    ]
    assert {item["rule"] for item in found["evidence"]} == {"policy-weakened"}


def test_unreadable_settings_are_a_warning_not_a_pass(repo):
    found = change(repo, {"pyproject.toml": "[tool.ruff]\n"}, {"pyproject.toml": "[tool.ruff\n"})
    assert found["status"] == "warn"
    assert findings(found)[0][:2] == ("unreadable-settings", "warn")


def test_jsonc_keeps_strings_with_comment_and_comma_characters():
    text = '{"a": "x // y, }", /* note */ "b": [1, 2,], // end\n}'
    assert loosened.jsonc(text) == {"a": "x // y, }", "b": [1, 2]}


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("        continue-on-error: true", True),
        ("        continue-on-error: ${{ matrix.experimental }}", True),
        ("        continue-on-error: false", False),
    ],
)
def test_continue_on_error_pattern(line, found):
    assert bool(loosened.CONTINUE_ON_ERROR.search(line)) is found


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("run: pytest || true", True),
        ("run: pytest || exit 0", True),
        ("run: set +e", True),
        ("run: test -f x || echo missing", False),
        ("run: pytest", False),
    ],
)
def test_ignored_exit_pattern(line, found):
    assert bool(loosened.IGNORED_EXIT.search(line)) is found


PYPROJECT = (
    '[tool.coverage.report]\nfail_under = 90\n\n[tool.pytest.ini_options]\naddopts = "--strict-markers"\n\n'
    '[tool.ruff.lint]\nselect = ["E", "F", "B"]\n\n[tool.mypy]\nstrict = true\n'
)


@pytest.mark.parametrize(
    ("added", "message"),
    [
        ({".coveragerc": "[report]\nfail_under = 0\n"}, "Coverage fail_under: 90 -> 0"),
        ({"pytest.ini": ""}, "pytest options removed: --strict-markers"),
        ({"ruff.toml": '[lint]\nselect = ["E"]\n'}, "Ruff rules no longer selected: B, F"),
        ({"mypy.ini": "[mypy]\nwarn_unused_ignores = True\n"}, "mypy checks turned off: strict"),
    ],
)
def test_an_added_settings_file_is_compared_with_the_one_it_overrides(repo, added, message):
    found = change(repo, {"pyproject.toml": PYPROJECT}, added)
    assert [item["message"] for item in found["evidence"]] == [message]


def test_an_added_file_that_does_not_take_over_is_not_compared(repo):
    found = change(repo, {"pyproject.toml": PYPROJECT}, {"setup.cfg": "[metadata]\nname = demo\n"})
    assert found["status"] == "pass"


def test_an_added_settings_file_in_another_folder_is_compared_with_that_folder(repo):
    found = change(
        repo,
        {
            "pyproject.toml": PYPROJECT,
            "lib/pyproject.toml": "[tool.coverage.report]\nfail_under = 50\n",
        },
        {"lib/.coveragerc": "[report]\nfail_under = 40\n"},
    )
    assert [item["message"] for item in found["evidence"]] == ["Coverage fail_under: 50 -> 40"]


def test_a_skip_marker_imported_from_pytest_fails(repo):
    test = "from pytest import mark\n\n\ndef test_add():\n    assert 1 + 1 == 2\n"
    marker = "@mark." + "skip"  # test data, built so no tool reads it as a marker
    after = test.replace("def test_add", f"{marker}(reason='later')\ndef test_add")
    found = change(repo, {"tests/test_math.py": test}, {"tests/test_math.py": after})
    assert findings(found) == [("skip-added", "fail", "tests/test_math.py", 4)]


@pytest.mark.parametrize(
    ("before", "after", "rule"),
    [
        (
            "      - run: pytest\n",
            '      - run: pytest\n        "continue-on-error": true\n',
            "continue-on-error",
        ),
        ("      - run: pytest\n", "      - run: pytest || echo failed\n", "ignored-exit-code"),
        (
            "      - run: pytest\n",
            "      - run: pytest\n      - run: test -f x || echo missing\n",
            None,
        ),
        ("      - run: pytest\n", "      - run: pytest || exit 1\n", None),
    ],
)
def test_more_ways_to_ignore_a_failure(repo, before, after, rule):
    head = "jobs:\n  t:\n    steps:\n"
    found = change(
        repo,
        {".github/workflows/ci.yml": head + before},
        {".github/workflows/ci.yml": head + after},
    )
    assert [item["rule"] for item in found["evidence"]] == ([rule] if rule else [])


STEP = """\
jobs:
  report:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - name: Trust report
        uses: isumitjha/cleanbill@0123456789abcdef0123456789abcdef01234567 # v0.1.0
        with:
          config: .github/cleanbill.toml
      - run: echo done
"""


def test_changing_the_cleanbill_steps_inputs_fails(repo):
    after = STEP.replace("config: .github/cleanbill.toml", "config: nothing-here.toml")
    found = change(
        repo, {".github/workflows/cleanbill.yml": STEP}, {".github/workflows/cleanbill.yml": after}
    )
    assert [(item["rule"], item.get("line")) for item in found["evidence"]] == [
        ("cleanbill-step-changed", 6),
        ("cleanbill-step-changed", None),
    ]
    assert found["evidence"][0]["message"].endswith("with:; config: nothing-here.toml")


def test_removing_the_cleanbill_step_fails(repo):
    after = "".join(
        line
        for line in STEP.splitlines(keepends=True)
        if "cleanbill" not in line
        and "Trust" not in line
        and "with:" not in line
        and "config:" not in line
    )
    found = change(
        repo, {".github/workflows/cleanbill.yml": STEP}, {".github/workflows/cleanbill.yml": after}
    )
    assert [item["message"].split(":")[0] for item in found["evidence"]] == [
        "Step that runs cleanbill removed or changed"
    ]


def test_moving_the_cleanbill_step_to_another_workflow_passes(repo):
    found = change(
        repo,
        {".github/workflows/cleanbill.yml": STEP},
        {
            ".github/workflows/cleanbill.yml": None,
            ".github/workflows/review.yml": STEP.replace("report:", "review:"),
        },
    )
    assert found["status"] == "pass"
