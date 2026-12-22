import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from cleanbill import cli
from cleanbill.checks import provenance

FIXTURES = Path(__file__).with_name("fixtures")
# Runs pytest from this environment inside the worktrees, where `python -m` finds the code of the
# worktree it runs in.
PYTEST = f"{shlex.quote(sys.executable)} -m pytest -q -p no:cacheprovider"


class Repo:
    """A throwaway repository, isolated from the user's and the system's git config."""

    def __init__(self, path: Path):
        self.path = path
        path.mkdir()
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str, author: str = "Alice") -> str:
        env = os.environ | {
            "GIT_AUTHOR_NAME": author,
            "GIT_AUTHOR_EMAIL": f"{author.lower()}@example.com",
        }
        result = subprocess.run(
            ["git", "-C", str(self.path), *args],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return result.stdout.strip()

    def write(self, files: dict[str, str | bytes | None]) -> None:
        for name, content in files.items():
            path = self.path / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content)

    def commit(
        self, files: dict[str, str | bytes | None], message: str, author: str = "Alice"
    ) -> str:
        """Write `files` (None deletes one), commit everything and return the commit."""
        self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, author=author)
        return self.git("rev-parse", "HEAD")

    def branch(self, name: str) -> None:
        self.git("switch", "-q", "-c", name)

    def switch(self, name: str) -> None:
        self.git("switch", "-q", name)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No git config from the machine, no GitHub environment, and no network: the registry is a
    stand-in that fails the test if it is asked anything it was not told about."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name, value in (
        ("GIT_COMMITTER_NAME", "Alice"),
        ("GIT_COMMITTER_EMAIL", "alice@example.com"),
    ):
        monkeypatch.setenv(name, value)
    for name in list(os.environ):
        if name.startswith(("GITHUB_", "CLOBBERCHECK_", "PLANGUARD_", "TF_WORKSPACE")):
            monkeypatch.delenv(name)
    registry = Registry()
    monkeypatch.setattr(provenance, "FETCH", registry)
    return registry


class Registry:
    """Stands in for npm and PyPI: answers by URL, 404 (no provenance) for PyPI files it was not
    told about, and records every request."""

    def __init__(self):
        self.answers: dict[str, tuple[int, bytes] | Exception] = {}
        self.asked: list[str] = []

    def __call__(self, url: str, accept: str) -> tuple[int, bytes]:
        self.asked.append(url)
        answer = self.answers.get(url, (404, b'{"message": "Not Found"}'))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def pypi(
        self,
        name: str,
        version: str,
        filename: str,
        status: int = 200,
        repository: str = "example-org/demo-sdk",
    ) -> None:
        data = json.loads((FIXTURES / "pypi-provenance.json").read_text())
        data["attestation_bundles"][0]["publisher"]["repository"] = repository
        url = f"https://pypi.org/integrity/{name}/{version}/{filename}/provenance"
        self.answers[url] = (status, json.dumps(data).encode())


def uv_lock(packages: dict[str, str]) -> str:
    """A uv.lock with each `name: version` from PyPI, with one wheel."""
    lines = ['version = 1\nrevision = 3\nrequires-python = ">=3.13"\n']
    for name, version in packages.items():
        wheel = f"{name.replace('-', '_')}-{version}-py3-none-any.whl"
        lines.append(
            f'[[package]]\nname = "{name}"\nversion = "{version}"\n'
            'source = { registry = "https://pypi.org/simple" }\n'
            f'wheels = [{{ url = "https://files.pythonhosted.org/packages/{wheel}", '
            'hash = "sha256:00", size = 1 }]\n'
        )
    return "\n".join(lines)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A repository with one commit on main; the current folder is its top."""
    found = Repo(tmp_path / "repo")
    found.commit({"README.md": "# demo\n"}, "Start")
    monkeypatch.chdir(found.path)
    return found


def run(*args: str, base: str = "main", head: str = "HEAD") -> dict:
    """Run `cleanbill check` and return the JSON report."""
    out = Path.cwd().parent / "report.json"
    status = cli.main(["check", f"--base={base}", f"--head={head}", f"--json={out}", *args])
    assert status == 0
    return json.loads(out.read_text())


def check(report: dict, name: str) -> dict:
    return next(item for item in report["checks"] if item["id"] == name)
