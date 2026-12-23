# Changelog

Notable changes to this project. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0]

### Added

- GitLab CI: `--gitlab` reads the base, author, branch and merge request from a merge request pipeline's variables, and `--codequality` writes a GitLab Code Quality report. Loosened checks read `.gitlab-ci.yml`: `allow_failure` set to `true` or to `exit_codes`, `when: never`, `when: manual` in a job that runs a check, ignored exit codes, removed check commands, and changes to the job that runs cleanbill.
- A `severity` for each check: `advisory` (the default) is only reported, `required` fails the step when the check fails or does not run, and `strict` also when it warns. The report, its JSON (`blocked`, and `severity` per check) and the action's `blocked` output say what blocked the change; the comment and the artifact are still posted. A required check cannot be turned off, and lowering a severity in the change is a loosened check.
- A hidden tests check for acceptance tests sealed with holdout: `--holdout-result` with `--holdout-passed`, `--holdout-failed` and `--holdout-skipped` (the action's `holdout-*` inputs) report holdout's result. It fails when the change adds or edits a `holdout.json` or `holdout.age`, and does not run when the base has sealed tests and no result was given.

## [0.1.0]

### Added

- `cleanbill check` runs six checks on a change and writes one report: tests that fail first (fails-first), clobbered code (clobbercheck), loosened checks, provenance downgrades in changed lockfiles (trustgate), destructive Terraform and OpenTofu plans (planguard) and size. The change's tests run without the workflow's environment and output files or variables that look like credentials. Each check ends as pass, warn, fail, not run or skipped, with a one-line reason and evidence: a file and line, a commit, a test, a package or a resource. A check that did not run never counts as a pass.
- Loosened checks: rules for GitHub Actions workflows, pre-commit, Ruff, coverage.py, pytest, mypy, Pyright, ty, TypeScript, ESLint, Biome, Jest, Vitest, codecov and `package.json` scripts, plus skip markers and removed assertions in tests, inline suppressions in code, and changes to the workflow step that runs cleanbill. A settings file the change adds is compared with the one whose settings it takes over.
- The report as text, Markdown, JSON and SARIF. Names from the repository are code in Markdown, escaped in text and SARIF.
- `.github/cleanbill.toml`, read from the base commit: which checks run, their settings, and which authors count as agents by login, commit trailer or branch prefix.
- `cleanbill comment` posts the Markdown report on the pull request and updates it on later runs; a failure to comment is a warning.
- `cleanbill report` builds a static HTML dashboard from stored JSON reports: pass rates per check for agents and people, overall and by week.
- A composite GitHub Action that runs the check on `pull_request` and `merge_group`, writes the job summary, outputs and annotations, and can comment, upload the JSON report and build the dashboard. It refuses `pull_request_target`.
- fails-first 0.2.0, clobbercheck 0.2.0, trustgate 0.2.0 and planguard 0.1.0 vendored with their licences.
