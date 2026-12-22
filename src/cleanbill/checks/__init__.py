"""The checks. Each module has `run(context) -> CheckResult`; the published tools they build on
are vendored in `cleanbill._vendor` and called through their command line and JSON output where
they have one."""

import contextlib
import io
import re
from collections.abc import Callable
from typing import Any

from ..model import CheckResult, Status, Text

# Files that hold code, for "code changed without tests" and for inline suppressions.
CODE = re.compile(
    r"\.(?:py|pyi|js|jsx|ts|tsx|mjs|cjs|mts|cts|go|rs|java|kt|kts|rb|php|cs|c|cc|cpp|h|hpp|swift|"
    r"scala|ex|exs)$"
)


def call(main: Callable[..., int], argv: list[str], **kwargs: Any) -> tuple[int, str, str]:
    """Run a vendored tool's `main(argv)` and return (exit status, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = main(argv, **kwargs)
        except SystemExit as exc:  # argparse rejected the arguments
            status = exc.code if isinstance(exc.code, int) else 2
    return status, out.getvalue(), err.getvalue()


def plural(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def last_line(text: str, fallback: str) -> str:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return lines[-1] if lines else fallback


def not_run(check: str, template: str, *names: str) -> CheckResult:
    return CheckResult(check, Status.NOT_RUN, Text(template, names))
