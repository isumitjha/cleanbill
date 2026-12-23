"""`.github/cleanbill.toml`: which checks run, their settings, and which authors are agents."""

import tomllib
from dataclasses import dataclass, field
from typing import Any

PATH = ".github/cleanbill.toml"

# For each check, its settings and their defaults. The type of the default is the type a value
# must have; a tuple of strings is a choice.
SETTINGS: dict[str, dict[str, Any]] = {
    "tests": {
        "enabled": True,
        "command": "",
        "tests": [],
        "support": [],
        "link": [],
        "runner": ("auto", "pytest", "other"),
        "timeout": 300,
        "max_files": 50,
    },
    "hidden": {"enabled": True},
    "clobber": {"enabled": True, "ignore": [], "max_lines": 100_000},
    "loosened": {"enabled": True, "ignore": []},
    "provenance": {
        "enabled": True,
        "allow": ".trustgate-allow",
        "timeout": 15,
        "npm_registry": "https://registry.npmjs.org/",
        "pypi_url": "https://pypi.org/",
    },
    "plan": {
        "enabled": True,
        "rules": "planguard.toml",
        "allow_file": "planguard-allow.toml",
        "workspace": "",
    },
    "shape": {"enabled": True, "max_files": 50, "max_lines": 1000},
}
AGENT_RULES = ("logins", "trailers", "branches")
# advisory: only reported; required: blocks when the check fails or does not run; strict: also
# when it warns.
SEVERITIES = ("advisory", "required", "strict")
for settings in SETTINGS.values():
    settings["severity"] = SEVERITIES


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Agents:
    logins: tuple[str, ...] = ()  # pull request authors, compared without case
    trailers: tuple[str, ...] = ()  # "Key", or "Key: value" where * matches anything
    branches: tuple[str, ...] = ()  # branch name prefixes

    @property
    def any(self) -> bool:
        return bool(self.logins or self.trailers or self.branches)


@dataclass(frozen=True)
class Config:
    path: str  # in the repository
    source: str  # where it was read from, for the report
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    agents: Agents = Agents()


def default_value(default: Any) -> Any:
    return default[0] if isinstance(default, tuple) else default


def value(name: str, given: Any, default: Any) -> Any:
    if isinstance(default, tuple):
        if given not in default:
            raise ConfigError(f"{name}: expected one of {', '.join(default)}, got {given!r}")
        return given
    if isinstance(default, bool):
        if not isinstance(given, bool):
            raise ConfigError(f"{name}: expected true or false")
        return given
    if isinstance(default, int):
        if isinstance(given, bool) or not isinstance(given, int) or given < 1:
            raise ConfigError(f"{name}: expected a whole number above 0")
        return given
    if isinstance(default, list):
        if not isinstance(given, list) or not all(isinstance(item, str) for item in given):
            raise ConfigError(f"{name}: expected a list of strings")
        return [item for item in given if item.strip()]
    if not isinstance(given, str):
        raise ConfigError(f"{name}: expected a string")
    return given.strip()


def unknown(table: dict[str, Any], known: set[str] | dict[str, Any], where: str) -> None:
    extra = sorted(set(table) - set(known))
    if extra:
        raise ConfigError(f"{where}: unknown key {extra[0]!r}")


def parse(text: str, source: str, path: str = PATH) -> Config:
    """The settings in `text`, with defaults for those it leaves out. A mistake is an error, not
    a setting that quietly does nothing: an unknown key, a wrong type, an unknown choice."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    unknown(data, {"checks", "agents"}, source)
    tables = data.get("checks", {})
    if not isinstance(tables, dict):
        raise ConfigError(f"{source}: checks must be a table")
    unknown(tables, SETTINGS, f"{source}: [checks]")
    checks = {}
    for check, settings in SETTINGS.items():
        given = tables.get(check, {})
        if not isinstance(given, dict):
            raise ConfigError(f"{source}: [checks.{check}] must be a table")
        unknown(given, settings, f"{source}: [checks.{check}]")
        checks[check] = {
            key: value(f"{source}: checks.{check}.{key}", given[key], default)
            if key in given
            else default_value(default)
            for key, default in settings.items()
        }
        if checks[check]["severity"] != "advisory" and not checks[check]["enabled"]:
            severity = checks[check]["severity"]
            raise ConfigError(f"{source}: checks.{check}: a {severity} check cannot be turned off")
    agents = data.get("agents", {})
    if not isinstance(agents, dict):
        raise ConfigError(f"{source}: agents must be a table")
    unknown(agents, set(AGENT_RULES), f"{source}: [agents]")
    rules = {
        key: tuple(value(f"{source}: agents.{key}", agents.get(key, []), [])) for key in AGENT_RULES
    }
    return Config(path, source, checks, Agents(**rules))


def defaults(source: str, path: str = PATH) -> Config:
    return parse("", source, path)
