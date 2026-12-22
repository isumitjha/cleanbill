"""Provenance: packages in a changed lockfile whose new version has less build provenance than the
versions locked before, from trustgate's JSON output. Asks npm and PyPI unless --offline."""

import contextlib
import json
import tempfile
from pathlib import Path, PurePosixPath

from .. import git
from .._vendor.trustgate import cli as trustgate
from .._vendor.trustgate.registry import Fetch
from ..model import CheckResult, Context, Evidence, Status, Text
from . import call, last_line, not_run, plural

ID = "provenance"
LOCKFILES = ("npm-shrinkwrap.json", "package-lock.json", "uv.lock", "poetry.lock")
FETCH: Fetch | None = None  # None asks the registries; tests put a stand-in here


def line_of(text: str, name: str, ecosystem: str) -> int:
    needle = f'"node_modules/{name}"' if ecosystem == "npm" else f'name = "{name}"'
    for number, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return number
    return 0


def run(ctx: Context) -> CheckResult:
    settings = ctx.config.checks[ID]
    changed = [
        change
        for change in ctx.changes
        if change.status != "D" and PurePosixPath(change.path).name in LOCKFILES
    ]
    if not changed:
        return CheckResult(ID, Status.PASS, Text("No lockfile changed."))
    if ctx.offline:
        return not_run(ID, f"{plural(len(changed), 'lockfile')} changed; registry lookups are off.")
    evidence: list[Evidence] = []
    counts = {"downgrade": 0, "publisher": 0, "not checked": 0, "error": 0}
    with tempfile.TemporaryDirectory(prefix="cleanbill-") as tmp:
        # The list of expected downgrades comes from base, so a change cannot allow its own.
        allow = git.read(ctx.repo, ctx.base, settings["allow"]) if settings["allow"] else None
        options = ["--json", f"--timeout={settings['timeout']}"]
        options += [f"--npm-registry={settings['npm_registry']}"]
        options += [f"--pypi-url={settings['pypi_url']}"]
        allow_name = f"allow/{PurePosixPath(settings['allow']).name}"
        if allow is not None:
            options.append(f"--allow={allow_name}")
        for number, change in enumerate(changed):
            old = git.read(ctx.repo, ctx.merge_base, change.old) if change.status != "A" else None
            new = git.read(ctx.repo, ctx.head, change.path)
            if new is None:
                continue  # a symlink, not a file
            if old is None:
                text = Text("New lockfile, so there is nothing to compare its packages with")
                evidence.append(Evidence(text, "warn", path=change.path))
                counts["not checked"] += 1
                continue
            # Relative names, so that trustgate's messages say "head/uv.lock", not a temp path.
            folder = Path(tmp) / str(number)
            name = PurePosixPath(change.path).name
            files = {f"base/{name}": old, f"head/{name}": new}
            if allow is not None:
                files[allow_name] = allow
            for relative, data in files.items():
                (folder / relative).parent.mkdir(parents=True, exist_ok=True)
                (folder / relative).write_bytes(data)
            with contextlib.chdir(folder):
                argv = ["diff", f"base/{name}", f"head/{name}", *options]
                status, out, err = call(trustgate.main, argv, fetch=FETCH)
            if not out.strip():
                message = last_line(err, f"trustgate exited with {status}")
                evidence.append(Evidence(Text("{}", (message,)), "warn", path=change.path))
                counts["error"] += 1
                continue
            report = json.loads(out)
            text = new.decode(errors="replace")
            for lockfile in report["lockfiles"]:
                ecosystem = lockfile["ecosystem"]
                for package in lockfile["packages"]:
                    found = describe(package)
                    if found is None:
                        continue
                    level, message, kind = found
                    counts[kind] = counts.get(kind, 0) + 1
                    line = line_of(text, package["name"], ecosystem)
                    evidence.append(
                        Evidence(
                            message, level, path=change.path, line=line, resource=package["name"]
                        )
                    )
                for item in lockfile["not_checked"]:
                    counts["not checked"] += 1
                    line = line_of(text, item["name"], ecosystem)
                    message = Text("Not checked: {}", (item["reason"],))
                    evidence.append(
                        Evidence(
                            message, "warn", path=change.path, line=line, resource=item["name"]
                        )
                    )
    summary = (
        f"{plural(len(changed), 'lockfile')} changed: "
        f"{plural(counts['downgrade'], 'provenance downgrade')}, "
        f"{plural(counts['publisher'], 'publisher change')}, "
        f"{counts['not checked']} not checked"
    )
    if counts["error"]:
        return CheckResult(
            ID,
            Status.NOT_RUN,
            Text(f"{summary}, {counts['error']} could not be checked."),
            evidence,
        )
    if counts["downgrade"] or counts["publisher"] or counts["not checked"]:
        return CheckResult(ID, Status.WARN, Text(f"{summary}."), evidence)
    return CheckResult(ID, Status.PASS, Text(f"{summary}."), evidence)


def versions(records: list[dict]) -> str:
    return ", ".join(record["version"] for record in records)


def describe(package: dict) -> tuple[str, Text, str] | None:
    """(level, message, what it counts as) for a package worth listing."""
    status, before, after = package["status"], package["before"], package["after"]
    change = (versions(before), after["version"])
    if status == "error":
        problem = next(r["error"] for r in [*before, after] if r.get("error"))
        return "warn", Text("{} -> {}: could not be checked: {}", (*change, problem)), "error"
    if status == "not checked":
        problem = next(r["not_checked"] for r in [*before, after] if r.get("not_checked"))
        return "warn", Text("{} -> {}: not checked: {}", (*change, problem)), "not checked"
    best = max((r["provenance"] for r in before), key=["no", "partial", "yes"].index)
    levels = f"provenance {best} -> {after['provenance']}"
    if status == "downgrade":
        return "warn", Text(f"{{}} -> {{}}: {levels}", change), "downgrade"
    if status == "allowed":
        return "note", Text(f"{{}} -> {{}}: {levels}, an expected downgrade", change), "allowed"
    if status == "publisher":
        earlier = sorted({p for record in before for p in record["publishers"]})
        now = ", ".join(sorted(set(after["publishers"]) - set(earlier)))
        message = Text(
            "{} -> {}: now built by {}, before by {}", (*change, now, ", ".join(earlier))
        )
        return "warn", message, "publisher"
    return None
