"""What a check returns, and the report made of the results."""

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from .config import Config
from .git import Change

FORMAT = 1  # of the JSON report


class Status(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"
    NOT_RUN = "not run"  # should have run and could not: never a pass
    SKIPPED = "skipped"  # turned off, or nothing to run it on, such as no plan


def display(text: str) -> str:
    """`text` with control and other non-printable characters escaped, so a name from the
    repository cannot start a new line in the log or send escape sequences."""
    return "".join(char if char.isprintable() else repr(char)[1:-1] for char in text)


@dataclass(frozen=True)
class Text:
    """A message with names in it: paths, commit subjects, package names, lines from the
    repository. Each output shows the names its own way: escaped in text, as code in Markdown,
    so no name can add a link, a mention or HTML. Names never become part of the template."""

    template: str  # with a {} for each name
    names: tuple[str, ...] = ()

    @classmethod
    def plain(cls, text: str) -> "Text":
        """Generated text without names, such as a note from a vendored tool."""
        return cls(text.replace("{", "{{").replace("}", "}}"))

    def render(self, name: Callable[[str], str] = display) -> str:
        return self.template.format(*map(name, self.names))


@dataclass(frozen=True)
class Evidence:
    text: Text
    level: str = "fail"  # fail, warn or note
    path: str = ""  # relative to the top of the repository
    line: int = 0
    commit: str = ""
    test: str = ""
    resource: str = ""  # a package or a Terraform address
    rule: str = ""  # for loosened checks, which rule found it


@dataclass
class CheckResult:
    id: str
    status: Status
    why: Text
    evidence: list[Evidence] = field(default_factory=list)
    metrics: dict[str, int] = field(default_factory=dict)
    severity: str = "advisory"

    @property
    def blocking(self) -> bool:
        """Whether this result stops the change: a required check that failed or did not run, or
        a strict one that also warned."""
        if self.severity == "advisory":
            return False
        stops = (
            (Status.FAIL, Status.NOT_RUN, Status.WARN)
            if self.severity == "strict"
            else (Status.FAIL, Status.NOT_RUN)
        )
        return self.status in stops

    @property
    def title(self) -> str:
        return TITLES[self.id]


TITLES = {
    "tests": "Tests fail first",
    "hidden": "Hidden tests",
    "clobber": "Clobbered code",
    "loosened": "Loosened checks",
    "provenance": "Provenance",
    "plan": "Destructive plan",
    "shape": "Size",
}


@dataclass(frozen=True)
class Author:
    login: str  # who opened the pull request, if known
    branch: str
    kind: str  # agent, human, or unknown when no rule says which authors are agents
    reason: Text  # which rule matched


@dataclass
class Context:
    """Everything a check reads. `merge_base..head` is the change; `base` is where the policy,
    such as the config, is read from."""

    repo: Path
    base: str
    head: str
    merge_base: str
    config: Config
    changes: list[Change]
    plan_json: Path | None = None
    offline: bool = False
    github: bool = False
    holdout: dict[str, str] = field(default_factory=dict)  # holdout's result and counts


@dataclass
class Report:
    version: str
    created: str
    base: str
    head: str
    merge_base: str
    config: str  # where the config came from
    author: Author
    checks: list[CheckResult]
    repository: str | None = None
    pull_request: int | None = None

    @property
    def blocked(self) -> list[CheckResult]:
        return [check for check in self.checks if check.blocking]

    @property
    def counts(self) -> dict[str, int]:
        return {status.value: sum(c.status == status for c in self.checks) for status in Status}

    @property
    def result(self) -> str:
        """fail, incomplete (a check did not run), warn or pass. A check that did not run never
        counts as a pass."""
        statuses = {check.status for check in self.checks}
        if Status.FAIL in statuses:
            return "fail"
        if Status.NOT_RUN in statuses:
            return "incomplete"
        if Status.WARN in statuses:
            return "warn"
        return "pass" if Status.PASS in statuses else "incomplete"
