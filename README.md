# cleanbill

[![CI](https://github.com/isumitjha/cleanbill/actions/workflows/ci.yml/badge.svg)](https://github.com/isumitjha/cleanbill/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Coding agents now open pull requests faster than people can review them, and a green CI run says little about them. An agent can add a test that passes without its fix, drop a teammate's code while merging main, get CI green by adding `continue-on-error`, bump a dependency to a release built outside CI, or plan the deletion of a database. GitHub's [guide to reviewing agent pull requests](https://github.blog/ai-and-ml/generative-ai/agent-pull-requests-are-everywhere-heres-how-to-review-them/) (May 2026) asks reviewers to look for exactly these, by hand: "Any change that weakens CI is a blocker. Full stop."

`cleanbill` is a command and a GitHub Action that checks these on every pull request and writes one report, with the evidence for each finding: a file and line, a commit, a test, a package or a resource. It runs the same way on people's pull requests and on agents', and its dashboard compares the two.

```console
$ cleanbill check --base origin/main
...
cleanbill: base 1a2b3c4d5e6f, head cc0b2e8fce97, merge base 1a2b3c4d5e6f; agent-x[bot] (agent: author agent-x[bot])
Config: .github/cleanbill.toml at base 1a2b3c4d5e6f
  pass     Tests fail first  1 of 1 changed test file fails on base and passes on the head.
      note  tests/test_upload.py  fails on base (exit 1), passes on the head
  fail     Clobbered code    Deletes 6 lines that landed after the branch point, from 1 commit.
      fail  src/upload.py:40  Deletes 6 lines (40-45) from feat: retry uploads (#123), landed 2026-12-09
  fail     Loosened checks   1 change loosens checks.
      fail  .github/workflows/ci.yml:21  A failing step no longer fails the run: continue-on-error: true
  warn     Provenance        1 lockfile changed: 1 provenance downgrade, 0 publisher changes, 0 not checked.
      warn  uv.lock:88  1.2.0 -> 1.3.0: provenance yes -> no
  skipped  Destructive plan  No plan given (--plan-json).
  pass     Size              4 files, +62 -9 lines, 2 commits.

Result: fail (2 fail, 1 warn, 2 pass, 1 skipped)
```

## Checks

| Check | Fails, or warns, when | Built on |
| ----- | --------------------- | -------- |
| Tests fail first | The test files the change adds or edits all pass on its base too, so they do not show that the change fixes or adds anything. Warns when code changed and no test did | [fails-first](https://github.com/isumitjha/fails-first) |
| Hidden tests | Acceptance tests sealed with holdout, which only CI can read, fail; or the change replaces the sealed tests themselves. Not run when the base has sealed tests and no result was given | [holdout](https://github.com/isumitjha/holdout) |
| Clobbered code | The change deletes lines that landed on the base branch after it branched off, usually while merging main. Warns when every such deletion is marked as allowed, for example by an `Allow-Clobber:` trailer, which the change itself can add | [clobbercheck](https://github.com/isumitjha/clobbercheck) |
| Loosened checks | The change makes CI, lint, type checking, coverage or tests easier to pass; see [the rules](#loosened-checks) | built in |
| Provenance | A package in a changed lockfile moves to a release with less build provenance than before, or one built by another repository or workflow (warnings only) | [trustgate](https://github.com/isumitjha/trustgate) |
| Destructive plan | A Terraform or OpenTofu plan deletes or replaces a protected resource | [planguard](https://github.com/isumitjha/planguard) |
| Size | The change touches more files or lines than the thresholds (warning only) | built in |

Each check ends as **pass**, **warn**, **fail**, **not run** or **skipped**, with a one-line reason:

- **not run** means the check should have run and could not: changed tests with no test command, a registry that did not answer, a shallow clone, an unreadable plan. It never counts as a pass. The overall result is `fail` if any check failed, else `incomplete` if any did not run, else `warn` or `pass`.
- **skipped** means it was turned off in the config, or had nothing to check: the plan check without a plan, the hidden tests check without sealed tests.

The report comes as text in the log, Markdown for the job summary and the pull request comment, JSON, and SARIF for code scanning.

## Usage

```yaml
name: cleanbill

on:
  pull_request:

permissions:
  contents: read

jobs:
  cleanbill:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: astral-sh/setup-uv@1db35dd8eee11c5894872e0b383ae6c406cf738d # v10.4.0
      - uses: isumitjha/cleanbill@<commit-sha> # v0.1.0
        id: cleanbill
```

with a `.github/cleanbill.toml` on the base branch that gives the test command:

```toml
[checks.tests]
command = "uv run --frozen pytest -q"
support = ["**/conftest.py"]
```

Replace `<commit-sha>` with the full commit SHA of the release you reviewed, as for any third-party action: a tag can be moved to other code, a commit cannot.

- On `pull_request`, it checks the merge commit that `actions/checkout` checks out against its first parent: exactly what merging would do to the base branch. On `merge_group` it checks the group against the group's base. For other events, set `base` and `head`.
- `fetch-depth: 0` gives it the history it needs to find the branch point. With a shallow clone it fetches the rest itself, which for a private repository needs the checkout's credentials.
- The action runs its script with Python 3.13 or later from `PATH` or the runner's tool cache, which has it on GitHub-hosted runners. It installs nothing and changes nothing in the job's environment. The setup-uv step is there for the test command only.
- By default the report never fails the job: the step fails only when cleanbill itself cannot run, such as with an invalid config. Mark checks as [required](#required-checks) to make it a gate.

### Inputs

| Input | Default | Meaning |
| ----- | ------- | ------- |
| `base` | see above | Commit the change is for |
| `head` | see above | The change |
| `config` | `.github/cleanbill.toml` | The config, read from the base commit |
| `plan-json` | none | A plan saved from `terraform show -json` or `tofu show -json`, for the destructive plan check |
| `holdout-result`, `holdout-passed`, `holdout-failed`, `holdout-skipped` | none | holdout's outputs, for the [hidden tests](#hidden-tests) check |
| `offline` | `false` | `true` asks no package registry; the provenance check then does not run when a lockfile changed |
| `comment` | `false` | `true` posts the report as a comment on the pull request, as [below](#pull-request-comment) |
| `token` | `github.token` | Token for the comment; only the comment step gets it |
| `upload` | `false` | `true` uploads the JSON report as an artifact, for the [dashboard](#dashboard) |
| `artifact-name` | `cleanbill-result` | Name of that artifact |
| `dashboard` | none | A folder of JSON reports: build the dashboard from them instead of checking a change |

### Outputs

| Output | Meaning |
| ------ | ------- |
| `result` | `pass`, `warn`, `fail` or `incomplete` |
| `blocked` | Number of required checks that stop the change |
| `json`, `markdown`, `sarif` | Paths of the report in each format |
| `dashboard` | Path of the dashboard, in dashboard mode |

The step also writes the Markdown report to the job summary, and annotates files with the failures and warnings in them, up to 10 of each, as many as GitHub shows for a step.

### Required checks

Each check has a severity in the config:

| Severity | The step fails when the check |
| -------- | ----------------------------- |
| `advisory` (default) | never: it is only reported |
| `required` | fails or does not run |
| `strict` | fails, does not run, or warns |

```toml
[checks.tests]
command = "uv run --frozen pytest -q"
severity = "required"

[checks.loosened]
severity = "strict"

[checks.clobber]
severity = "required"
```

A check that did not run blocks like a failure, so a required check cannot pass by not running. A skipped one does not block: a required plan check without a plan has nothing to stop. A required check cannot be turned off; the config is an error instead. The report is written, commented and uploaded before the step fails, and lists what blocked it. Make the job a required status check in the branch's protection rules, and the blocking checks hold the merge.

Lowering a check's severity in the config is itself a loosened check, and the severities in force are always the base branch's.

**The gate only holds when the workflow files are protected.** On `pull_request` the workflow comes from the pull request, so a pull request can give the cleanbill step a `config` that does not exist, which makes every check advisory, or delete the step, and the job passes. cleanbill reports a change to its own step as a failing loosened check, but it cannot stop a change to the workflow it runs in: [protect the workflow](#protecting-the-workflow) with code owners or a required workflow.

### Pull request comment

With `comment: true`, the report is posted as a comment on the pull request, and later runs edit that comment instead of adding new ones. The job needs permission to comment:

```yaml
permissions:
  contents: read
  pull-requests: write
...
      - uses: isumitjha/cleanbill@<commit-sha> # v0.1.0
        with:
          comment: true
```

A pull request from a fork gets a read-only token on `pull_request`, so no comment can be posted there. That, and any other failure to comment, is a warning and does not fail the step. The earlier comment is found by a marker at its start, and only among comments posted by an app such as GitHub Actions, so a comment that copies the marker is left alone.

### Protecting the workflow

On `pull_request`, GitHub runs the workflow from the pull request. So a pull request can point the cleanbill step at another config, change its other inputs or delete it, and nothing that runs inside that workflow can stop it. cleanbill reports such a change as a failing loosened check, `cleanbill-step-changed`, but the report only holds when the workflow files are protected:

- **Code owners.** Add `/.github/workflows/ @your-org/maintainers` and `/.github/cleanbill.toml @your-org/maintainers` to `.github/CODEOWNERS`, and turn on "Require review from Code Owners" in the default branch's protection rule or ruleset, so that a change to them needs a maintainer's approval.
- **A required workflow.** The "Require workflows to pass before merging" rule of an organization ruleset runs the workflow from a repository and ref you choose, not from the pull request.

### Hidden tests

[holdout](https://github.com/isumitjha/holdout) keeps acceptance tests in the repository encrypted to a key only CI holds, and its action reports how many passed. Run it in a job of its own and pass its outputs to the job that runs cleanbill:

```yaml
jobs:
  holdout:
    # holdout refuses to run code from forks, which could read the hidden tests.
    if: github.event.pull_request.head.repo.full_name == github.repository
    runs-on: ubuntu-latest
    outputs:
      result: ${{ steps.holdout.outputs.result }}
      passed: ${{ steps.holdout.outputs.passed }}
      failed: ${{ steps.holdout.outputs.failed }}
      skipped: ${{ steps.holdout.outputs.skipped }}
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: astral-sh/setup-uv@1db35dd8eee11c5894872e0b383ae6c406cf738d # v10.4.0
      - uses: isumitjha/holdout@<commit-sha> # v0.1.0
        id: holdout
        with:
          folder: tests/acceptance
          key: ${{ secrets.HOLDOUT_KEY }}

  cleanbill:
    needs: holdout
    # Also when holdout failed a test or was skipped, so that the report says so.
    if: ${{ !cancelled() }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          fetch-depth: 0
          persist-credentials: false
      - uses: isumitjha/cleanbill@<commit-sha> # v0.1.0
        with:
          holdout-result: ${{ needs.holdout.outputs.result }}
          holdout-passed: ${{ needs.holdout.outputs.passed }}
          holdout-failed: ${{ needs.holdout.outputs.failed }}
          holdout-skipped: ${{ needs.holdout.outputs.skipped }}
```

Keep holdout out of the job that runs cleanbill. holdout runs the pull request's code, such as its `conftest.py`, with the key in the job, and that code could change cleanbill's files before cleanbill runs; in a job of its own it can only change holdout's result, which cleanbill reports as it is given.

The check fails when holdout's result is `failed`, and does not run when it is `error`, or when the base has sealed tests (a `holdout.json`) and no result was given, as on a pull request from a fork. Whatever holdout says, it fails when the change adds or edits a `holdout.json` or `holdout.age`: anyone can encrypt tests of their own to the public key, so sealed tests may change only on the base branch. Like holdout, cleanbill shows only the counts, never which tests failed.

### Code scanning

The SARIF file lists each failure and warning in a file, with its rule, such as `loosened/continue-on-error`. Upload it to see them in the Security tab and on the pull request's diff:

```yaml
permissions:
  contents: read
  security-events: write
...
      - uses: github/codeql-action/upload-sarif@819595899d1cfe1cc8699600736abce75d59edb3 # v4.39.6
        with:
          sarif_file: ${{ steps.cleanbill.outputs.sarif }}
```

Findings without a file, such as a Terraform address, and checks that did not run are in the SARIF run's notifications instead.

### Dashboard

`upload: true` keeps each pull request's JSON report as an artifact. A scheduled workflow can collect them and build the dashboard: one HTML file that shows how often each check passes on pull requests by agents and by people, overall and week by week. It has no scripts and loads nothing from anywhere.

```yaml
name: cleanbill dashboard

on:
  schedule:
    - cron: "0 6 * * 1"
  workflow_dispatch:

permissions:
  contents: read
  actions: read

jobs:
  dashboard:
    runs-on: ubuntu-latest
    steps:
      - name: Download recent reports
        env:
          GH_TOKEN: ${{ github.token }}
          GH_REPO: ${{ github.repository }}
        run: |
          mkdir -p results
          for run in $(gh run list --workflow cleanbill.yml --event pull_request --limit 200 --json databaseId --jq '.[].databaseId'); do
            gh run download "$run" --name cleanbill-result --dir "results/$run" || echo "run $run has no report"
          done
      - uses: isumitjha/cleanbill@<commit-sha> # v0.1.0
        with:
          dashboard: results
```

The page is uploaded as the artifact `cleanbill-dashboard`. Only the newest report of each pull request counts, and a check that did not run is shown apart instead of counting for or against the pass rate.

### GitLab CI

In a merge request pipeline, `--gitlab` reads the base, the author (the user who started the pipeline), the source branch and the merge request from GitLab's predefined variables, and `--codequality` writes a [Code Quality report](https://docs.gitlab.com/ci/testing/code_quality/), which shows the failures and warnings in the merge request:

```yaml
cleanbill:
  image: python:3.13
  rules:
    - if: $CI_PIPELINE_SOURCE == "merge_request_event"
  variables:
    GIT_DEPTH: 0
  script:
    - pip install "git+https://github.com/isumitjha/cleanbill@<commit-sha>"
    - cleanbill check --gitlab --json cleanbill.json --markdown cleanbill.md --codequality gl-code-quality-report.json
  artifacts:
    when: always
    reports:
      codequality: gl-code-quality-report.json
    paths:
      - cleanbill.json
      - cleanbill.md
```

In a merged results pipeline the base is the target branch's commit, as on GitHub; otherwise it is where the source branch left the target. `GIT_DEPTH: 0` gives it the history it needs. The kept `cleanbill.json` files feed the same dashboard. It posts no note on the merge request.

As on GitHub, the pipeline comes from the merge request, so a merge request can change or remove this job. cleanbill reports that as `cleanbill-step-changed`, but only protecting `.gitlab-ci.yml` makes it hold: make it a code owner's file with approval required (a protected branch with "Require approval from code owners"), or run the job from a pipeline execution policy, which the merge request cannot change.

## Configuration

`.github/cleanbill.toml` is read from the base commit, never from the change, so a pull request cannot turn a check off or relax a threshold for itself; a change to the file shows up as a loosened check instead. Without the file on base, the defaults apply. Every key is optional, and an unknown key or a value of the wrong type is an error.

```toml
[checks.tests]
command = "uv run --frozen pytest -q"  # each changed test file's path is added at the end
tests = []                    # globs for test files, instead of pytest's, Jest's and Vitest's defaults
support = ["**/conftest.py"]  # other changed files the tests need on base
link = []                     # untracked folders, such as node_modules, to link into the checkouts
runner = "auto"               # auto, pytest or other: how exit codes are read
timeout = 300                 # seconds per run
max_files = 50                # with more changed test files, none run

[checks.clobber]
ignore = ["**/*.lock"]        # paths to leave out, besides .clobbercheckignore on base
max_lines = 100000

[checks.loosened]
ignore = ["vendor/**"]        # paths to leave out

[checks.provenance]
allow = ".trustgate-allow"    # packages whose downgrades are expected, read from base
timeout = 15
npm_registry = "https://registry.npmjs.org/"
pypi_url = "https://pypi.org/"

[checks.plan]
rules = "planguard.toml"      # read from base
allow_file = "planguard-allow.toml"  # reviewed exceptions, read from the change
workspace = ""

[checks.shape]
max_files = 50
max_lines = 1000

[agents]
logins = ["my-agent[bot]"]    # pull request authors, compared without case
trailers = ["Agent-Run", "Co-authored-by: *agent*"]  # a trailer key, or key and value; * matches anything
branches = ["agent/"]         # branch name prefixes
```

Each check also takes `enabled = false` and a [`severity`](#required-checks), and so does `[checks.hidden]`, which has no other settings. The tests check needs `command`; without it, changed tests are reported as not run.

### Agents and people

A pull request counts as an agent's when its author's login, its branch name or a trailer in one of its commits matches `[agents]`. In GitHub Actions the author and branch come from the event; locally, pass `--author` and `--branch`. Without any rules the author is `unknown`, since cleanbill cannot tell on its own. The report and the dashboard show which rule matched.

## Loosened checks

The settings files a change touches are read on both sides and compared, workflow files line by line, and test files with fails-first's rules. Each finding names its rule:

| Rule | What it finds |
| ---- | ------------- |
| `continue-on-error` | `continue-on-error: true` or an expression added to a workflow step or job, with or without quotes around the key; in GitLab CI, `allow_failure` set to `true` or to a block of `exit_codes` |
| `disabled-job` | `if: false` added to a job or step; in GitLab CI, `when: never`, or `when: manual` in a job that runs a check |
| `ignored-exit-code` | `\|\| true`, `\|\| :`, `\|\| exit 0` or `set +e` added to a workflow or `package.json`, and on a line that runs a check any other `\|\|` that does not fail itself, such as `\|\| echo failed` |
| `removed-check-command` | A workflow line that ran a test, lint, type or coverage tool removed, and not kept or moved to another workflow; a `test`, `lint`, `typecheck` or `check` script removed from `package.json` |
| `removed-pre-commit-hook` | A hook removed from `.pre-commit-config.yaml` |
| `test-strictness-removed` | pytest's `--strict-markers`, `--strict-config` or `-W error` removed, `error` removed from `filterwarnings`, or `--passWithNoTests` added |
| `tests-deselected` | pytest `--deselect`, `--ignore`, `--ignore-glob` or `-k` added |
| `lint-rule-disabled` | Ruff rules ignored, in general or per file, or no longer selected; ESLint and Biome rules turned off |
| `excluded-paths` | Paths excluded from Ruff or left out of coverage |
| `type-check-relaxed` | mypy strictness turned off, or `ignore_errors`, `ignore_missing_imports` and `allow_*` turned on; Pyright's `typeCheckingMode` lowered; ty rules set to `ignore` or `warn`; TypeScript's `strict` family turned off |
| `coverage-lowered` | coverage.py's `fail_under`, `--cov-fail-under`, Jest and Vitest thresholds or codecov's `target` lowered or removed; codecov's `threshold` raised or `informational: true` added |
| `policy-weakened` | In cleanbill's own config: a check turned off or made less strict, the test command removed, paths left out, a size threshold raised |
| `skip-added` | A skip or expected-failure marker added to a test file, also `@mark.skip` after `from pytest import mark` |
| `assertion-removed` | An assertion removed or edited in a test file (a warning: an edited expected value counts too) |
| `inline-suppression` | `# noqa`, `# type: ignore`, `eslint-disable`, `@ts-ignore`, `# pragma: no cover` and the like added to code (a warning) |
| `unreadable-settings` | A settings file the change leaves unreadable (a warning) |
| `cleanbill-step-changed` | A workflow step that uses the cleanbill action, or a GitLab CI job that runs cleanbill, added, removed or changed, its inputs included; moving it unchanged to another file is not a finding |

The files it reads: workflows in `.github/workflows` and `action.yml`, and `.gitlab-ci.yml` and files ending in it; `.pre-commit-config.yaml`; `pyproject.toml`, `ruff.toml`, `.ruff.toml`, `ty.toml`, `setup.cfg`, `tox.ini`, `pytest.ini`, `.coveragerc`, `mypy.ini` and `pyrightconfig.json`; `tsconfig*.json` and `jsconfig*.json`, comments and trailing commas included; `.eslintrc`, `.eslintrc.json`, `eslint.config.*` and the `eslintConfig` in `package.json`; `biome.json`; the scripts and `jest` settings in `package.json`, `jest.config.json`, and Jest, Vitest and Vite config files; `codecov.yml`. A line that only moved, apart from whitespace, is not a finding.

A settings file the change adds is compared with the file whose settings it takes over: a new `.coveragerc`, `pytest.ini` (which pytest reads even when it is empty), `ruff.toml` or `mypy.ini` with the `pyproject.toml`, `setup.cfg` or `tox.ini` in the same folder that held that tool's settings on base. A shared file such as `setup.cfg` takes over only the tools it has a section for.

## How it works

1. It resolves the base and head, and their merge base. The change is everything from the merge base to the head.
2. It reads the config from the base commit, and works out whether the author is an agent.
3. It runs the checks that only read the repository: size, loosened checks, clobbered code, provenance, the plan and hidden tests. Then the tests, which run the change's own code, in temporary git worktrees of the head and the merge base.
4. It writes the report in each format asked for; in GitHub mode also the job summary, the step's outputs and annotations. Then it exits with 1 if a required check stops the change.

A check that crashes is reported as not run, with its error in the log, and the other checks still run.

The four tools it builds on are published on their own, under the same licence. The source of their releases is vendored in [`src/cleanbill/_vendor`](src/cleanbill/_vendor/README.md), with the release, commit and licence of each, so that cleanbill and its action install nothing and fetch nothing at run time, and the action's commit pins every line it runs. clobbercheck, trustgate and planguard are called through their `--json` output; fails-first, which has none, through the functions its own command uses.

## Security

- **Code from the pull request.** The tests check runs the change's tests, as any test job does. Run cleanbill on `pull_request`, with `permissions: contents: read` and no secrets. On `pull_request_target`, where a fork's code would get the repository's secrets and a token that can write, it stops before doing anything. The tests run last, after every check that only reads the repository, and without `GITHUB_ENV`, `GITHUB_OUTPUT`, `GITHUB_PATH`, `GITHUB_STATE`, `GITHUB_STEP_SUMMARY`, the runner's `ACTIONS_*` variables, or any variable whose name looks like a credential (`TOKEN`, `SECRET`, `PASSWORD`, `KEY` and the like), so they cannot set the job's environment or outputs through them.
- **The comment's token.** Only the comment step gets it. With the tests check on, code from the pull request runs earlier in the same job and could change files that the comment step runs. A fork's token is read-only on `pull_request`, so this only matters for branches in your own repository, whose authors can usually change the workflow itself. Where they cannot, as with coding agents whose tokens lack the workflow permission, leave `comment` off and read the job summary.
- **The policy comes from base; the workflow does not.** The config, planguard's rules and the list of expected provenance downgrades are read from the base commit. planguard's reviewed exceptions come from the change, as planguard intends, and every change they allow is listed as a warning. But on `pull_request` GitHub runs the workflow as the pull request has it, so a pull request can change the cleanbill step's inputs or remove the step. Such a change fails the loosened checks (`cleanbill-step-changed`), which a reviewer sees in the report; to rely on it, [protect the workflow files](#protecting-the-workflow) themselves.
- **No script injection.** Inputs reach the action's scripts only as environment variables, and the base and head are passed as option values and resolved with `--end-of-options`. Every action it uses is pinned to a commit.
- **Output.** File names, commit subjects, package names and lines from the repository are shown as code in Markdown, so they cannot add links, mentions, issue references, HTML or table columns. They are printed with control characters escaped, and the report in the log is printed with workflow commands stopped, so a name such as `::error::…` cannot add annotations or masks. In SARIF, brackets are escaped so that a message cannot hold a link. The dashboard escapes every value and forbids scripts and outside resources with its Content Security Policy.
- **Secrets.** A Terraform plan holds values in clear text. planguard reads only addresses, actions and argument names, and the tests check that no value reaches any output. No token is printed, and the comment's token is sent only to `GITHUB_API_URL`, not on through a redirect.
- **Network.** The provenance check asks npm and PyPI, or the registries you configure, about changed packages, with a timeout, and only when a lockfile changed; `offline` turns that off. The comment uses the GitHub API. Nothing else goes over the network.
- **git** runs from absolute `PATH` entries only, with argument lists and timeouts, without external diff or textconv programs, and never fetches the missing objects of a partial clone.

## Limits

- It blocks a merge only through checks you mark as required, and only when its job is a required status check.
- Each check has the limits of the tool it builds on: see the Limits of [fails-first](https://github.com/isumitjha/fails-first#limits) and [clobbercheck](https://github.com/isumitjha/clobbercheck#limits), and what [trustgate](https://github.com/isumitjha/trustgate#what-is-checked) and [planguard](https://github.com/isumitjha/planguard#limits) check.
- Loosened checks read the settings in the files a change touches. A setting inherited through `extends` from another file, a tool configured in code, or a CI system other than GitHub Actions and GitLab CI is not seen. Workflow rules read lines, not YAML, so a step written across lines in an unusual way can be missed.
- Size is measured, not judged: a large generated change warns like a large hand-written one.
- The dashboard sees the reports you keep. Artifacts expire after the repository's retention period, 90 days by default.
- Whether an author is an agent depends on your rules; without them every pull request counts as `unknown`.

## Running locally

```sh
uv tool install git+https://github.com/isumitjha/cleanbill
git fetch origin
cleanbill check --base origin/main --json report.json --markdown report.md --sarif report.sarif
cleanbill report reports/ --out dashboard.html
```

It compares commits, so commit the change first. `--plan-json`, `--holdout-result`, `--offline`, `--author` and `--branch` match the action's inputs, and `--codequality` writes a GitLab Code Quality report; `cleanbill check --help` lists them all.

| Exit code | Meaning |
| --------- | ------- |
| 0 | The report was written, and no required check stops the change |
| 1 | The report was written, and a required check failed or did not run, or a strict one warned |
| 2 | It could not run: invalid options or config, not a git repository, a base or head that is not a commit, or no common history |

## Development

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run ty check
uv run pytest
```

Tests build throwaway repositories with the real `git`, isolated from your git config, run pytest inside them for the tests check, and answer registry requests from fixtures, so they run offline. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE). The vendored tools are MIT too; their licences are in [`src/cleanbill/_vendor`](src/cleanbill/_vendor/README.md).
