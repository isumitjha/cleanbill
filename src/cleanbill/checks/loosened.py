"""Loosened checks: changes that make CI, lint, type checking, coverage or tests easier to pass
instead of making the code pass them. Settings files are parsed on both sides and compared;
workflow and JavaScript config files are read line by line; test files go through fails-first's
assertion and skip rules. Every finding names its rule, file and line."""

import configparser
import json
import re
import shlex
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import PurePosixPath
from typing import Any

from .. import config as cleanbill_config
from .. import git
from .._vendor.fails_first import cli as ff
from ..git import Change
from ..model import CheckResult, Context, Evidence, Status, Text
from . import CODE, plural

ID = "loosened"

# Added lines in workflows that let a failing step pass, or turn a job or step off.
CONTINUE_ON_ERROR = re.compile(
    r"""(?:^|[\s{,-])['"]?(?:continue-on-error|allow_failure)['"]?\s*:\s*(?!false\b|['"]false['"])(?:\S|$)"""
)
DISABLED = re.compile(
    r"^\s*-?\s*(?:if\s*:\s*(?:false|0|\$\{\{\s*false\s*\}\}|['\"]false['\"])|when\s*:\s*never)"
    r"\s*(?:#.*)?$"
)
IGNORED_EXIT = re.compile(r"\|\|\s*(?:true|:|exit\s+0)(?:\s|$|[;)'\"])|\bset\s+\+e\b")
# On a line that runs a check, any `||` fallback that does not fail itself, such as `|| echo`.
FALLBACK = re.compile(r"\|\|(?!\s*(?:exit\s+[1-9]|false\b|return\s+[1-9]|[({]|\\?\s*$))")
# Skip markers that fails-first's rules miss, such as `@mark.skip` after `from pytest import mark`.
MARK_SKIP = re.compile(r"\bmark\s*\.\s*(?:skip|skipif|xfail)\b")
# GitLab CI: a job that only runs when someone starts it, and a job that runs cleanbill.
WHEN_MANUAL = re.compile(r"^\s*-?\s*when\s*:\s*['\"]?manual\b")
RUNS_CLEANBILL = re.compile(r"\bcleanbill\b")
# A workflow step that runs the cleanbill action.
CLEANBILL_STEP = re.compile(
    r"""^\s*(?:-\s+)?['"]?uses['"]?\s*:\s*['"]?[\w.-]+/cleanbill(?:/[^@\s'"]*)?@""", re.IGNORECASE
)
PASS_WITH_NO_TESTS = re.compile(r"--passWithNoTests\b|--pass-with-no-tests\b")
# Removed lines in workflows that ran a check, unless the same line is added in a workflow.
CHECK_COMMAND = re.compile(
    r"\b(?:pytest|py\.test|tox|nox|ruff|mypy|pyright|flake8|pylint|bandit|eslint|tsc|jest|"
    r"vitest|mocha|biome|golangci-lint|codecov|codeql-action/analyze|ty\s+check|black\s+--check|"
    r"prettier\s+(?:--check|-c)|coverage\s+report|cargo\s+(?:test|clippy|fmt)|go\s+(?:test|vet)|"
    r"(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?(?:test|lint|typecheck|type-check|check)|"
    r"make\s+(?:test|lint|check))\b"
)
HOOK = re.compile(r"^\s*-\s*id\s*:\s*(\S+)")
# Inline suppressions in code: warnings, since many are deliberate.
SUPPRESSION = re.compile(
    r"#\s*noqa\b|#\s*type:\s*ignore\b|#\s*pyright:\s*ignore\b|#\s*pragma:\s*no\s*cover\b|"
    r"#\s*(?:ruff|flake8)\s*:\s*noqa\b|#\s*mypy:\s*ignore-errors\b|eslint-disable|"
    r"@ts-(?:ignore|nocheck|expect-error)\b|\b(?:istanbul|c8|v8)\s+ignore\b|biome-ignore\b|"
    r"//\s*nolint\b"
)
# JavaScript config files and codecov.yml, line by line.
ESLINT_OFF = re.compile(r"""['"]?([@\w/-]+)['"]?\s*:\s*(?:['"]off['"]|0)\s*(?:[,}\]]|$)""")
THRESHOLD = re.compile(r"\b(branches|functions|lines|statements)\s*:\s*(\d+(?:\.\d+)?)")
CODECOV = re.compile(r"^\s*(target|threshold)\s*:\s*['\"]?(\d+(?:\.\d+)?)%?")
INFORMATIONAL = re.compile(r"^\s*informational\s*:\s*true\b")

MYPY_STRICT = re.compile(
    r"strict|disallow_\w+|warn_\w+|strict_\w+|check_untyped_defs|no_implicit_optional|"
    r"no_implicit_reexport|extra_checks|local_partial_types"
)
MYPY_LOOSE = re.compile(r"ignore_errors|ignore_missing_imports|allow_\w+|implicit_\w+")
PYTEST_STRICT = ("--strict-markers", "--strict-config", "--strict", "-Werror")
PYTEST_DESELECT = ("--deselect", "--ignore", "--ignore-glob", "-k")
TS_STRICT = (
    "strict",
    "noImplicitAny",
    "strictNullChecks",
    "strictFunctionTypes",
    "strictBindCallApply",
    "strictPropertyInitialization",
    "noImplicitThis",
    "alwaysStrict",
    "useUnknownInCatchVariables",
    "noImplicitReturns",
    "noFallthroughCasesInSwitch",
    "noUncheckedIndexedAccess",
    "exactOptionalPropertyTypes",
    "noImplicitOverride",
    "noUnusedLocals",
    "noUnusedParameters",
    "noEmitOnError",
    "checkJs",
)
PYRIGHT_MODES = ("off", "basic", "standard", "strict")
CHECK_SCRIPT = re.compile(r"(?:test|lint|typecheck|type-check|check)(?::.*)?")

# How each setting may not change: a set that must not grow or shrink, or a number that must not
# go down or disappear. Then the rule, the message, and the word to find its line by.
GROW, SHRINK, LOWER = "grow", "shrink", "lower"
SETTINGS = {
    "ruff.ignore": (GROW, "lint-rule-disabled", "Ruff rules ignored: {}", "ignore"),
    "ruff.select": (SHRINK, "lint-rule-disabled", "Ruff rules no longer selected: {}", "select"),
    "ruff.per-file-ignores": (
        GROW,
        "lint-rule-disabled",
        "Ruff rules ignored per file: {}",
        "per-file-ignores",
    ),
    "ruff.exclude": (GROW, "excluded-paths", "Paths excluded from Ruff: {}", "exclude"),
    "coverage.fail_under": (LOWER, "coverage-lowered", "Coverage fail_under: {}", "fail_under"),
    "coverage.omit": (GROW, "excluded-paths", "Paths left out of coverage: {}", "omit"),
    "pytest.cov-fail-under": (
        LOWER,
        "coverage-lowered",
        "pytest --cov-fail-under: {}",
        "cov-fail-under",
    ),
    "pytest.strict": (SHRINK, "test-strictness-removed", "pytest options removed: {}", "addopts"),
    "pytest.deselect": (GROW, "tests-deselected", "Tests left out by pytest: {}", "addopts"),
    "pytest.filterwarnings": (
        SHRINK,
        "test-strictness-removed",
        "Warnings no longer fail tests: {}",
        "filterwarnings",
    ),
    "mypy.strict": (SHRINK, "type-check-relaxed", "mypy checks turned off: {}", "mypy"),
    "mypy.loose": (GROW, "type-check-relaxed", "mypy settings that relax checking: {}", "mypy"),
    "pyright.mode": (
        LOWER,
        "type-check-relaxed",
        "Pyright typeCheckingMode: {}",
        "typeCheckingMode",
    ),
    "ty.relaxed": (GROW, "type-check-relaxed", "ty rules relaxed: {}", "rules"),
    "ts.strict": (SHRINK, "type-check-relaxed", "TypeScript checks no longer on: {}", "strict"),
    "ts.off": (GROW, "type-check-relaxed", "TypeScript checks set to false: {}", "false"),
    "eslint.off": (GROW, "lint-rule-disabled", "ESLint rules turned off: {}", "off"),
    "biome.off": (GROW, "lint-rule-disabled", "Biome rules turned off: {}", "off"),
    "coverage.threshold": (LOWER, "coverage-lowered", "Coverage threshold: {}", "coverage"),
    "package.scripts": (
        SHRINK,
        "removed-check-command",
        "package.json scripts removed: {}",
        "scripts",
    ),
    "policy.enabled": (SHRINK, "policy-weakened", "Checks turned off: {}", "enabled"),
    "policy.command": (SHRINK, "policy-weakened", "Test command removed: {}", "command"),
    "policy.ignore": (GROW, "policy-weakened", "Paths left out of a check: {}", "ignore"),
    "policy.max": (LOWER, "policy-weakened", "Size threshold raised: {}", "max_"),
    "policy.severity": (LOWER, "policy-weakened", "Check made less strict: {}", "severity"),
}
PARSE_ERRORS = (ValueError, tomllib.TOMLDecodeError, configparser.Error)
# Where each Python tool looks for its settings, first match wins. A file added in front of the
# one that held them takes over, so it is compared with that one.
PRECEDENCE = {
    "coverage": (".coveragerc", "setup.cfg", "tox.ini", "pyproject.toml"),
    "pytest": ("pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg"),
    "ruff": (".ruff.toml", "ruff.toml", "pyproject.toml"),
    "mypy": ("mypy.ini", ".mypy.ini", "pyproject.toml", "setup.cfg"),
    "ty": ("ty.toml", "pyproject.toml"),
    "pyright": ("pyrightconfig.json", "pyproject.toml"),
}
# Files a tool reads whenever they exist, even empty: an empty pytest.ini still wins.
DEDICATED = {
    ".coveragerc",
    "pytest.ini",
    ".pytest.ini",
    ".ruff.toml",
    "ruff.toml",
    "mypy.ini",
    ".mypy.ini",
    "ty.toml",
    "pyrightconfig.json",
}

# A file's settings: for GROW and SHRINK a set of strings, for LOWER (number, as shown); a key
# with a space in it, such as "coverage.threshold jest global.lines", is one of several.
Settings = dict[str, Any]
Add = Callable[..., None]
Lines = tuple[list[tuple[int, str]], ...]  # (removed, added) lines of a file


def items(value: object) -> list[str]:
    """A setting that may be one string or a list of them, as a list of strings."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def table(data: object, *keys: str) -> dict[str, Any]:
    for key in keys:
        data = data.get(key, {}) if isinstance(data, dict) else {}
    return data if isinstance(data, dict) else {}


def number(value: object) -> tuple[float, str] | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value), f"{value:g}"
    if isinstance(value, str):
        try:
            return number(float(value.strip().rstrip("%")))
        except ValueError:
            return None
    return None


def truthy(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return value is True


def ruff(section: dict[str, Any]) -> Settings:
    """Ruff's settings from [tool.ruff] or ruff.toml, the old top-level keys included."""
    both = [section, table(section, "lint")]

    def joined(*keys: str) -> set[str]:
        return {code for part in both for key in keys for code in items(part.get(key))}

    return {
        "ruff.ignore": joined("ignore", "extend-ignore"),
        "ruff.select": joined("select", "extend-select"),
        "ruff.per-file-ignores": {
            f"{pattern}: {code}"
            for part in both
            for key in ("per-file-ignores", "extend-per-file-ignores")
            for pattern, codes in table(part, key).items()
            for code in items(codes)
        },
        "ruff.exclude": {
            p for key in ("exclude", "extend-exclude") for p in items(section.get(key))
        },
    }


def addopts(value: object) -> Settings:
    words: list[str] = []
    for part in items(value):
        try:
            words += shlex.split(part)
        except ValueError:
            words += part.split()
    found: Settings = {"pytest.strict": set(), "pytest.deselect": set()}
    for index, word in enumerate(words):
        following = words[index + 1] if index + 1 < len(words) else ""
        name, _, attached = word.partition("=")
        if name == "--cov-fail-under" and (value := number(attached or following)):
            found["pytest.cov-fail-under"] = value
        if word in PYTEST_STRICT or (word == "-W" and following == "error"):
            found["pytest.strict"].add("-W error" if word == "-W" else word)
        if name in PYTEST_DESELECT:
            found["pytest.deselect"].add(f"{name} {attached or following}")
    return found


def mypy(section: dict[str, Any], overrides: Iterable[dict[str, Any]] = ()) -> Settings:
    def matching(pattern: re.Pattern[str], values: dict[str, Any]) -> set[str]:
        return {key for key, value in values.items() if pattern.fullmatch(key) and truthy(value)}

    loose = matching(MYPY_LOOSE, section)
    if str(section.get("follow_imports", "")).strip() in ("skip", "silent"):
        loose.add(f"follow_imports = {section['follow_imports']}")
    for override in overrides:
        modules = ", ".join(items(override.get("module")))
        loose |= {f"{key} for {modules}" for key in matching(MYPY_LOOSE, override)}
    return {"mypy.strict": matching(MYPY_STRICT, section), "mypy.loose": loose}


def pyright_mode(mode: object) -> Settings:
    if mode in PYRIGHT_MODES:
        return {"pyright.mode": (float(PYRIGHT_MODES.index(mode)), str(mode))}
    return {}


def pyproject(text: str, name: str) -> Settings:
    data = tomllib.loads(text)
    tool = table(data, "tool")
    if name != "pyproject.toml":  # ruff.toml, .ruff.toml and ty.toml hold one tool's settings
        tool = {"ty": data} if name == "ty.toml" else {"ruff": data}
    found: Settings = ruff(table(tool, "ruff")) if "ruff" in tool else {}
    coverage = table(tool, "coverage")
    if fail_under := number(table(coverage, "report").get("fail_under")):
        found["coverage.fail_under"] = fail_under
    omit = items(table(coverage, "run").get("omit")) + items(table(coverage, "report").get("omit"))
    found["coverage.omit"] = set(omit)
    pytest = table(tool, "pytest", "ini_options") or table(tool, "pytest")
    found |= addopts(pytest.get("addopts"))
    warnings = {item.strip() for item in items(pytest.get("filterwarnings"))}
    found["pytest.filterwarnings"] = {"error"} & warnings
    section = table(tool, "mypy")
    overrides = [item for item in items_of(section.get("overrides")) if isinstance(item, dict)]
    found |= mypy(section, overrides)
    found |= pyright_mode(table(tool, "pyright").get("typeCheckingMode"))
    found["ty.relaxed"] = {
        f"{rule} = {level}"
        for rule, level in table(tool, "ty", "rules").items()
        if level in ("ignore", "warn")
    }
    return found


def items_of(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def ini(text: str, name: str) -> Settings:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(text)

    def get(section: str, key: str) -> str:
        return parser.get(section, key, fallback="") if parser.has_section(section) else ""

    prefix = "" if name == ".coveragerc" else "coverage:"
    found: Settings = {}
    if fail_under := number(get(f"{prefix}report", "fail_under")):
        found["coverage.fail_under"] = fail_under
    found["coverage.omit"] = {p.strip() for p in get(f"{prefix}run", "omit").split() if p.strip()}
    for section in ("pytest", "tool:pytest"):
        if parser.has_section(section):
            found |= addopts(get(section, "addopts"))
            warnings = {line.strip() for line in get(section, "filterwarnings").splitlines()}
            found["pytest.filterwarnings"] = {"error"} & warnings
    if parser.has_section("mypy"):
        overrides = [
            dict(parser[section]) | {"module": section.removeprefix("mypy-")}
            for section in parser.sections()
            if section.startswith("mypy-")
        ]
        found |= mypy(dict(parser["mypy"]), overrides)
    return found


def skip_comment(text: str, i: int) -> int:
    """Where the comment at `i` ends, or `i` if there is none."""
    if text.startswith("//", i):
        end = text.find("\n", i)
        return len(text) if end < 0 else end
    if text.startswith("/*", i):
        end = text.find("*/", i + 2)
        return len(text) if end < 0 else end + 2
    return i


def closes(text: str, i: int) -> bool:
    """Whether the next character at or after `i`, past spaces and comments, ends an object or
    array: then a comma before it is a trailing one."""
    while i < len(text):
        if text[i].isspace():
            i += 1
        elif (end := skip_comment(text, i)) != i:
            i = end
        else:
            return text[i] in "}]"
    return False


def jsonc(text: str) -> object:
    """JSON that may have // and /* */ comments and trailing commas, as tsconfig.json allows."""
    out: list[str] = []
    i, size = 0, len(text)
    while i < size:
        if text[i] == '"':
            end = i + 1
            while end < size and text[end] != '"':
                end += 2 if text[end] == "\\" else 1
            out.append(text[i : end + 1])
            i = end + 1
        elif (end := skip_comment(text, i)) != i:
            i = end
        elif text[i] == "," and closes(text, i + 1):
            i += 1
        else:
            out.append(text[i])
            i += 1
    return json.loads("".join(out))


def off(level: object) -> bool:
    if isinstance(level, list) and level:
        level = level[0]
    if isinstance(level, dict):
        level = level.get("level")
    return level in ("off", 0)


def tsconfig(text: str, name: str) -> Settings:
    options = table(jsonc(text), "compilerOptions")
    return {
        "ts.strict": {flag for flag in TS_STRICT if options.get(flag) is True},
        "ts.off": {flag for flag in TS_STRICT if options.get(flag) is False},
    }


def eslint_rules(data: object) -> Settings:
    return {"eslint.off": {rule for rule, level in table(data, "rules").items() if off(level)}}


def eslintrc(text: str, name: str) -> Settings:
    return eslint_rules(jsonc(text))


def biome(text: str, name: str) -> Settings:
    linter = table(jsonc(text), "linter")
    found = {
        f"{group}/{rule}"
        for group, rules in table(linter, "rules").items()
        for rule, level in table(rules).items()
        if off(level)
    }
    if linter.get("enabled") is False:
        found.add("the whole linter")
    return {"biome.off": found}


def thresholds(data: object, label: str) -> Settings:
    return {
        f"coverage.threshold {label}{scope}.{metric}": amount
        for scope, values in table(data, "coverageThreshold").items()
        for metric, value in table(values).items()
        if (amount := number(value))
    }


def package(text: str, name: str) -> Settings:
    data = json.loads(text)
    scripts = {script for script in table(data, "scripts") if CHECK_SCRIPT.fullmatch(script)}
    found: Settings = {"package.scripts": scripts}
    return (
        found | eslint_rules(table(data, "eslintConfig")) | thresholds(table(data, "jest"), "jest ")
    )


def jest_json(text: str, name: str) -> Settings:
    return thresholds(json.loads(text), "")


def pyright_json(text: str, name: str) -> Settings:
    return pyright_mode(table(jsonc(text)).get("typeCheckingMode"))


def policy(text: str, name: str) -> Settings:
    """The cleanbill config itself: a change must not turn checks off or widen what they skip."""
    checks = cleanbill_config.parse(text, name).checks
    found: Settings = {
        "policy.enabled": {check for check, settings in checks.items() if settings["enabled"]},
        "policy.command": {checks["tests"]["command"]} - {""},
        "policy.ignore": {
            f"{check}: {pattern}"
            for check in ("clobber", "loosened")
            for pattern in checks[check]["ignore"]
        },
    }
    for check, settings in checks.items():
        severity = settings["severity"]
        rank = float(cleanbill_config.SEVERITIES.index(severity))
        found[f"policy.severity {check}"] = (rank, severity)
    # A higher size threshold is looser: compare the negated number, which must not go down.
    for key in ("max_files", "max_lines"):
        found[f"policy.max shape.{key}"] = (-float(checks["shape"][key]), str(checks["shape"][key]))
    return found


Parser = Callable[[str, str], Settings]


def parser_for(path: str, policy_path: str) -> Parser | None:
    name = PurePosixPath(path).name
    if path == policy_path:
        return policy
    if name in ("pyproject.toml", "ruff.toml", ".ruff.toml", "ty.toml"):
        return pyproject
    if name in (
        "setup.cfg",
        "tox.ini",
        "pytest.ini",
        ".pytest.ini",
        ".coveragerc",
        "mypy.ini",
        ".mypy.ini",
    ):
        return ini
    if re.fullmatch(r"[tj]sconfig(?:\..+)?\.json", name):
        return tsconfig
    parsers: dict[str, Parser] = {
        ".eslintrc": eslintrc,
        ".eslintrc.json": eslintrc,
        "biome.json": biome,
        "biome.jsonc": biome,
        "package.json": package,
        "jest.config.json": jest_json,
        "pyrightconfig.json": pyright_json,
    }
    return parsers.get(name)


def kind(path: str) -> str:
    """Which line rules apply to a file."""
    name = PurePosixPath(path).name
    if re.fullmatch(r"\.github/workflows/[^/]+\.ya?ml", path) or name in (
        "action.yml",
        "action.yaml",
    ):
        return "workflow"
    if name == ".gitlab-ci.yml" or name.endswith(".gitlab-ci.yml"):
        return "workflow"
    if name == ".pre-commit-config.yaml":
        return "pre-commit"
    if re.fullmatch(r"\.?codecov\.ya?ml", name):
        return "codecov"
    if re.fullmatch(r"(?:eslint\.config|\.eslintrc)\.(?:js|mjs|cjs|ts|mts|cts)", name):
        return "eslint-js"
    if re.fullmatch(r"(?:jest|vitest|vite)\.config\.(?:js|mjs|cjs|ts|mts|cts)", name):
        return "coverage-js"
    if name == "package.json":
        return "package"
    return ""


def compare(before: Settings, after: Settings) -> list[tuple[str, str, str, list[str]]]:
    """(rule, message template, what changed, words to find its line by) for each setting that
    got looser."""
    found = []
    for key in sorted(set(before) | set(after)):
        setting, _, label = key.partition(" ")
        if setting not in SETTINGS:
            continue
        how, rule, template, hint = SETTINGS[setting]
        old, new = before.get(key), after.get(key)
        if how == LOWER:
            if old is not None and (new is None or new[0] < old[0]):
                changed = (
                    f"{label + ' ' if label else ''}{old[1]} -> {new[1] if new else 'removed'}"
                )
                found.append((rule, template, changed, [label.rpartition(".")[2], hint]))
            continue
        old_set, new_set = set(old or ()), set(new or ())
        changed_set = new_set - old_set if how == GROW else old_set - new_set
        if changed_set:
            words: list[str] = []
            if how == GROW:
                words = [item.rpartition(": ")[2] for item in sorted(changed_set)]
            found.append((rule, template, ", ".join(sorted(changed_set)), [*words, hint]))
    return found


def line_of(lines: list[str], needles: Iterable[str]) -> int:
    for needle in needles:
        for number, line in enumerate(lines, 1):
            if needle and needle in line:
                return number
    return 0


def normal(text: str) -> str:
    return "".join(text.split())


def unmatched(
    lines: list[tuple[int, str]], others: Iterable[tuple[int, str]]
) -> list[tuple[int, str]]:
    """The `lines` that do not appear among `others` too, apart from whitespace: a line that only
    moved is not a finding."""
    left = Counter(normal(text) for _, text in others)
    found = []
    for number, text in lines:
        if left[normal(text)]:
            left[normal(text)] -= 1
        else:
            found.append((number, text))
    return found


def removed_commands(removed: list[tuple[int, str]], added: list[tuple[int, str]]) -> list[str]:
    """Removed lines that no added line still contains, apart from whitespace: a command that
    moved to another workflow, or got `|| true` added, is still there."""
    kept = [normal(text) for _, text in added]
    return [text for _, text in removed if not any(normal(text) in line for line in kept)]


def is_comment(text: str) -> bool:
    return text.strip().startswith(("#", "//", "/*", "*"))


def short(text: str) -> str:
    text = text.strip()
    return text[:200] + ("…" if text[200:] else "")


def run(ctx: Context) -> CheckResult:
    ignore = ctx.config.checks[ID]["ignore"]
    evidence: list[Evidence] = []

    def add(rule: str, level: str, path: str, line: int, template: str, *names: str) -> None:
        evidence.append(Evidence(Text(template, names), level, path=path, line=line, rule=rule))

    changes = [
        change
        for change in ctx.changes
        if not any(PurePosixPath(change.path).full_match(pattern) for pattern in ignore)
    ]
    diffs = {
        change.path: git.lines(ctx.repo, ctx.merge_base, ctx.head, change) for change in changes
    }
    # A check command can move to another workflow file: only one added nowhere is removed.
    workflow_added = [
        line
        for change in changes
        if kind(change.path) == "workflow"
        for line in diffs[change.path][1]
    ]
    for change in changes:
        removed, added = diffs[change.path]
        line_rules(change, kind(change.path), removed, added, workflow_added, add)
        if is_gitlab(change.path):
            manual_checks(ctx, change, unmatched(added, removed), add)
        if parse := parser_for(change.path, ctx.config.path):
            compare_settings(ctx, change, parse, add)
        if CODE.search(change.path):
            for number, text in unmatched(added, removed):
                if SUPPRESSION.search(text):
                    add(
                        "inline-suppression",
                        "warn",
                        change.path,
                        number,
                        "Check suppressed in code: {}",
                        short(text),
                    )
    test_findings(ctx, changes, diffs, add)
    wiring(ctx, [change for change in changes if kind(change.path) == "workflow"], add)
    failing = sum(item.level == "fail" for item in evidence)
    warning = sum(item.level == "warn" for item in evidence)
    to_look_at = f"{plural(warning, 'suppression or edited assertion')} to look at"
    if failing:
        why = (
            f"{plural(failing, 'change')} loosen checks"
            if failing > 1
            else "1 change loosens checks"
        )
        why += f", and {to_look_at}." if warning else "."
        return CheckResult(ID, Status.FAIL, Text(why), evidence)
    if warning:
        return CheckResult(
            ID, Status.WARN, Text(f"{to_look_at[0].upper()}{to_look_at[1:]}."), evidence
        )
    why = "No change loosens CI, lint, type checking, coverage or tests."
    return CheckResult(ID, Status.PASS, Text(why))


def line_rules(
    change: Change,
    what: str,
    removed: list[tuple[int, str]],
    added: list[tuple[int, str]],
    workflow_added: list[tuple[int, str]],
    add: Add,
) -> None:
    path = change.path
    if what == "workflow":
        for number, text in added:
            if is_comment(text):
                continue
            if CONTINUE_ON_ERROR.search(text):
                add(
                    "continue-on-error",
                    "fail",
                    path,
                    number,
                    "A failing step no longer fails the run: {}",
                    short(text),
                )
            if DISABLED.search(text):
                add("disabled-job", "fail", path, number, "Job or step turned off: {}", short(text))
        for text in removed_commands(removed, workflow_added):
            if not is_comment(text) and CHECK_COMMAND.search(text):
                if change.status == "D":
                    add(
                        "removed-check-command",
                        "fail",
                        change.old,
                        0,
                        "Check removed with the workflow: {}",
                        short(text),
                    )
                else:
                    add(
                        "removed-check-command",
                        "fail",
                        path,
                        0,
                        "Check command removed from CI: {}",
                        short(text),
                    )
    if what in ("workflow", "package"):
        for number, text in unmatched(added, removed):
            if IGNORED_EXIT.search(text) or (CHECK_COMMAND.search(text) and FALLBACK.search(text)):
                add("ignored-exit-code", "fail", path, number, "Exit code ignored: {}", short(text))
            if PASS_WITH_NO_TESTS.search(text):
                add(
                    "test-strictness-removed",
                    "fail",
                    path,
                    number,
                    "Passes when no test runs: {}",
                    short(text),
                )
    if what == "pre-commit":
        kept = {match[1] for _, text in added if (match := HOOK.match(text))}
        for _, text in removed:
            if (match := HOOK.match(text)) and match[1] not in kept:
                add(
                    "removed-pre-commit-hook",
                    "fail",
                    path,
                    0,
                    "pre-commit hook removed: {}",
                    match[1],
                )
    if what == "eslint-js":
        for number, text in unmatched(added, removed):
            if not is_comment(text) and (match := ESLINT_OFF.search(text)):
                add(
                    "lint-rule-disabled",
                    "fail",
                    path,
                    number,
                    "ESLint rule turned off: {}",
                    match[1],
                )
    if what in ("coverage-js", "codecov"):
        thresholds_lowered(
            path, THRESHOLD if what == "coverage-js" else CODECOV, removed, added, add
        )
    if what == "codecov":
        for number, text in added:
            if INFORMATIONAL.search(text):
                add(
                    "coverage-lowered",
                    "fail",
                    path,
                    number,
                    "Coverage status no longer fails: {}",
                    short(text),
                )


def thresholds_lowered(
    path: str,
    pattern: re.Pattern[str],
    removed: list[tuple[int, str]],
    added: list[tuple[int, str]],
    add: Add,
) -> None:
    """Pairs each removed threshold with the next added one of the same name."""
    old_values = [(m[1], float(m[2])) for _, text in removed if (m := pattern.search(text))]
    for number, text in added:
        if not (match := pattern.search(text)):
            continue
        key, new = match[1], float(match[2])
        old = next((value for name, value in old_values if name == key), None)
        if old is None:
            continue
        old_values.remove((key, old))
        # codecov's threshold is how far coverage may drop, so raising it is looser.
        if new > old if key == "threshold" else new < old:
            add(
                "coverage-lowered",
                "fail",
                path,
                number,
                f"Coverage {key} {old:g} -> {new:g}: {{}}",
                short(text),
            )
    for key, old in old_values:
        add("coverage-lowered", "fail", path, 0, f"Coverage {key} {old:g} removed")


def compare_settings(ctx: Context, change: Change, parse: Parser, add: Add) -> None:
    name = PurePosixPath(change.path).name
    old_data = None if change.status == "A" else git.read(ctx.repo, ctx.merge_base, change.old)
    new_data = git.read(ctx.repo, ctx.head, change.path)
    before = old_data.decode(errors="replace") if old_data is not None else None
    after = new_data.decode(errors="replace") if new_data is not None else None
    try:
        old = parse(before, name) if before is not None else effective(ctx, change.path, after)
    except (*PARSE_ERRORS, cleanbill_config.ConfigError):
        old = {}  # nothing to loosen when base cannot be read
    try:
        new = parse(after, name) if after is not None else {}
    except (*PARSE_ERRORS, cleanbill_config.ConfigError) as exc:
        add(
            "unreadable-settings",
            "warn",
            change.path,
            0,
            "Settings not compared, since they cannot be read: {}",
            str(exc),
        )
        return
    lines = after.splitlines() if after is not None else []
    for rule, template, changed, words in compare(old, new):
        where = change.path if after is not None else change.old
        add(rule, "fail", where, line_of(lines, words), template, changed)


def holds(text: str, name: str, tool: str) -> bool:
    """Whether a settings file has `tool`'s settings, so that the tool reads them from it."""
    if name in DEDICATED:
        return True
    if name == "pyproject.toml":
        return tool in table(tomllib.loads(text), "tool")
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.read_string(text)
    section = {"coverage": "coverage:", "mypy": "mypy"}.get(tool, "")
    if tool == "pytest":
        section = "tool:pytest" if name == "setup.cfg" else "pytest"
    return (
        any(
            s == section or (section.endswith(":") and s.startswith(section))
            for s in parser.sections()
        )
        if section
        else False
    )


def effective(ctx: Context, path: str, text: str | None) -> Settings:
    """For a settings file the change adds: the settings it takes over, from the file that held
    them on base, such as pyproject.toml's coverage settings for a new .coveragerc, or pytest's for
    a new pytest.ini, which pytest reads even when it is empty."""
    folder, name = PurePosixPath(path).parent, PurePosixPath(path).name
    found: Settings = {}
    for tool, order in PRECEDENCE.items():
        if text is None or name not in order or not holds(text, name, tool):
            continue
        for other in order[order.index(name) + 1 :]:
            data = git.read(ctx.repo, ctx.merge_base, str(folder / other))
            parse = parser_for(other, "")
            if data is None or parse is None:
                continue
            content = data.decode(errors="replace")
            try:
                if not holds(content, other, tool):
                    continue
                settings = parse(content, other)
            except PARSE_ERRORS:
                continue
            found |= {key: value for key, value in settings.items() if key.split(".")[0] == tool}
            break
    return found


def indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def steps(text: str | None) -> list[tuple[int, str]]:
    """(line, text) of each workflow step that uses the cleanbill action, with its inputs, without
    comments, blank lines or indentation."""
    lines = (text or "").splitlines()
    found = []
    for number, line in enumerate(lines):
        if not CLEANBILL_STEP.match(line):
            continue
        start = number  # the step's "- " line: `uses:` itself, or the first line above it that
        # is indented less, if that is a list item
        if not line.lstrip().startswith("- "):
            for above in range(number - 1, -1, -1):
                row = lines[above]
                if not row.strip() or is_comment(row) or indent(row) >= indent(line):
                    continue
                if row.lstrip().startswith("- "):
                    start = above
                break
        end = start + 1
        while end < len(lines) and (
            not lines[end].strip()
            or lines[end].lstrip().startswith("#")
            or indent(lines[end]) > indent(lines[start])
        ):
            end += 1
        kept = [row.strip() for row in lines[start:end] if row.strip() and not is_comment(row)]
        found.append((start + 1, "\n".join(kept)))
    return found


def is_gitlab(path: str) -> bool:
    name = PurePosixPath(path).name
    return name == ".gitlab-ci.yml" or name.endswith(".gitlab-ci.yml")


def jobs(text: str | None) -> list[tuple[int, list[str]]]:
    """(line, lines) of each top-level entry of a GitLab CI file, such as a job."""
    found: list[tuple[int, list[str]]] = []
    for number, line in enumerate((text or "").splitlines(), 1):
        if line.strip() and not line.startswith((" ", "\t", "#")):
            found.append((number, [line]))
        elif found:
            found[-1][1].append(line)
    return found


def gitlab_jobs(text: str | None) -> list[tuple[int, str]]:
    """(line, text) of each GitLab CI job that runs cleanbill, without comments, blank lines or
    indentation."""
    found = []
    for number, lines in jobs(text):
        kept = [row.strip() for row in lines if row.strip() and not is_comment(row)]
        if any(RUNS_CLEANBILL.search(row) for row in kept):
            found.append((number, "\n".join(kept)))
    return found


def manual_checks(ctx: Context, change: Change, added: list[tuple[int, str]], add: Add) -> None:
    """`when: manual` added to a GitLab CI job that runs a check: it no longer runs by itself."""
    data = git.read(ctx.repo, ctx.head, change.path)
    if data is None:
        return
    for start, lines in jobs(data.decode(errors="replace")):
        end = start + len(lines)
        if not any(CHECK_COMMAND.search(row) for row in lines if not is_comment(row)):
            continue
        for number, text in added:
            if start <= number < end and WHEN_MANUAL.search(text):
                message = "Job that runs a check only runs when started by hand: {}"
                add("disabled-job", "fail", change.path, number, message, short(lines[0]))


def noun(path: str) -> str:
    return "Job" if is_gitlab(path) else "Step"


def wiring(ctx: Context, workflows: list[Change], add: Add) -> None:
    """A change to the steps that run cleanbill itself, or GitLab CI jobs: the pipeline comes from
    the change, so changing those steps or their inputs, or removing them, changes what checks
    the change. Steps that only moved between workflow files are left out."""
    before: Counter[str] = Counter()
    after: Counter[str] = Counter()
    where: dict[str, tuple[str, int]] = {}
    for change in workflows:
        old = None if change.status == "A" else git.read(ctx.repo, ctx.merge_base, change.old)
        new = git.read(ctx.repo, ctx.head, change.path)
        find = gitlab_jobs if is_gitlab(change.path) else steps
        for _, block in find(old.decode(errors="replace") if old is not None else None):
            before[block] += 1
            where.setdefault(block, (change.old, 0))
        for number, block in find(new.decode(errors="replace") if new is not None else None):
            after[block] += 1
            where[block] = (change.path, number)
    for block in after - before:
        path, number = where[block]
        message = f"{noun(path)} that runs cleanbill added or changed: {{}}"
        add(
            "cleanbill-step-changed",
            "fail",
            path,
            number,
            message,
            short(block.replace("\n", "; ")),
        )
    for block in before - after:
        path, _ = where[block]
        message = f"{noun(path)} that runs cleanbill removed or changed: {{}}"
        add("cleanbill-step-changed", "fail", path, 0, message, short(block.replace("\n", "; ")))


def test_findings(ctx: Context, changes: list[Change], diffs: dict[str, Lines], add: Add) -> None:
    """Skip or expected-failure markers added (failures) and assertions removed or edited
    (warnings, since an edited expected value counts too), by fails-first's rules, and skip
    markers its rules miss, such as `@mark.skip` after `from pytest import mark`."""
    globs = ctx.config.checks["tests"]["tests"] or list(ff.DEFAULT_TESTS)
    paths = {change.path for change in changes}
    tests = [
        c for c in ff.changed_files(ctx.repo, ctx.merge_base, ctx.head, globs) if c.path in paths
    ]
    found = ff.findings(ctx.repo, ctx.merge_base, ctx.head, tests)
    seen = {(finding.path, finding.line) for finding in found}
    for test in tests:
        removed, added = diffs.get(test.path, ([], []))
        for number, text in unmatched(added, removed):
            if (test.path, number) not in seen and not is_comment(text) and MARK_SKIP.search(text):
                add(
                    "skip-added",
                    "fail",
                    test.path,
                    number,
                    "Skip or expected-failure marker added: {}",
                    short(text),
                )
    for finding in found:
        if finding.title.startswith("Skip"):
            add(
                "skip-added",
                "fail",
                finding.path,
                finding.line,
                "Skip or expected-failure marker added: {}",
                finding.text,
            )
        else:
            add(
                "assertion-removed",
                "warn",
                finding.path,
                finding.line,
                "Assertion removed or changed: {}",
                finding.text,
            )
