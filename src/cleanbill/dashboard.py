"""A static HTML page from stored JSON reports: how often each check passes, for pull requests by
agents and by people, and how that changes week by week. One file, no scripts, no assets from
elsewhere."""

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from html import escape
from pathlib import Path

from .model import FORMAT, TITLES
from .render import ORDER

GROUPS = ("agent", "human", "unknown")
LABELS = {"agent": "Agents", "human": "People", "unknown": "Unknown", "all": "All"}
RAN = ("pass", "warn", "fail")  # a check that did not run or was skipped is no pass and no failure
STYLE = """
:root { color-scheme: light dark; --fg: #1f2328; --bg: #ffffff; --muted: #59636e;
  --line: #d1d9e0; --pass: #1a7f37; --fail: #cf222e; --track: #eff2f5; }
@media (prefers-color-scheme: dark) { :root { --fg: #f0f6fc; --bg: #0d1117; --muted: #9198a1;
  --line: #3d444d; --pass: #3fb950; --fail: #f85149; --track: #262c36; } }
body { font: 15px/1.5 system-ui, sans-serif; color: var(--fg); background: var(--bg);
  margin: 2rem auto; max-width: 64rem; padding: 0 1rem; }
h1 { font-size: 1.5rem; } h2 { font-size: 1.15rem; margin-top: 2rem; }
p, caption, .note { color: var(--muted); }
table { border-collapse: collapse; width: 100%; }
th, td { text-align: left; padding: .4rem .6rem; border-bottom: 1px solid var(--line);
  vertical-align: top; }
td.num { white-space: nowrap; }
.bar { display: block; height: .35rem; background: var(--track); border-radius: .2rem;
  margin-top: .2rem; overflow: hidden; }
.bar > span { display: block; height: 100%; background: var(--pass); }
.fail { color: var(--fail); }
"""


# Nothing may load from anywhere: the page is complete as it is.
CSP = (
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
)


class DashboardError(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    created: datetime
    kind: str
    result: str
    checks: dict[str, str]  # check id -> status


def files(paths: list[Path]) -> list[Path]:
    found = []
    for path in paths:
        if path.is_dir():
            found += sorted(p for p in path.rglob("*.json") if p.is_file() and not p.is_symlink())
        elif path.is_file():
            found.append(path)
        else:
            raise DashboardError(f"{path}: no such file or folder")
    return found


def load(paths: list[Path]) -> tuple[list[Entry], int]:
    """The reports in `paths`, only the newest of each pull request, and how many files were
    skipped because they are not cleanbill reports."""
    newest: dict[object, tuple[datetime, Entry]] = {}
    skipped = 0
    for number, path in enumerate(files(paths)):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("cleanbill") != FORMAT:
                raise ValueError("not a cleanbill report")
            created = datetime.fromisoformat(data["created"])
            created = created if created.tzinfo else created.replace(tzinfo=UTC)
            kind = data["author"]["kind"]
            entry = Entry(
                created,
                kind if kind in GROUPS else "unknown",
                str(data["result"]),
                {str(check["id"]): str(check["status"]) for check in data["checks"]},
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            skipped += 1
            continue
        pr = data.get("pull_request")
        key = (data.get("repository"), pr) if isinstance(pr, int) else ("file", number)
        if key not in newest or newest[key][0] < created:
            newest[key] = (created, entry)
    entries = sorted((entry for _, entry in newest.values()), key=lambda e: e.created)
    return entries, skipped


def rate(statuses: list[str]) -> str:
    ran = [status for status in statuses if status in RAN]
    not_run = statuses.count("not run")
    if not ran:
        cell = "no runs"
        share = 0.0
    else:
        share = ran.count("pass") / len(ran)
        failed = ran.count("fail")
        cell = f"{share:.0%} pass of {len(ran)}"
        if failed:
            cell += f', <span class="fail">{failed} fail</span>'
    if not_run:
        cell += f", {not_run} not run"
    bar = f'<span class="bar"><span style="width:{share * 100:.0f}%"></span></span>'
    return f'<td class="num">{cell}{bar if ran else ""}</td>'


def render(entries: list[Entry], skipped: int, now: datetime) -> str:
    groups = [g for g in GROUPS if any(e.kind == g for e in entries)]
    columns = ["all", *groups]

    def members(column: str, pool: list[Entry]) -> list[Entry]:
        return pool if column == "all" else [e for e in pool if e.kind == column]

    out = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        CSP,
        "<title>cleanbill dashboard</title>",
        f"<style>{STYLE}</style>",
        "</head>",
        "<body>",
        "<h1>cleanbill dashboard</h1>",
    ]
    if not entries:
        out.append("<p>No cleanbill reports found.</p>")
    else:
        counts = ", ".join(
            f"{sum(e.kind == g for e in entries)} by {LABELS[g].lower()}" for g in groups
        )
        span = f"{entries[0].created:%Y-%m-%d} to {entries[-1].created:%Y-%m-%d}"
        out.append(f"<p>{len(entries)} pull requests from {span}: {escape(counts)}.</p>")
        out += ["<h2>How often each check passes</h2>", "<table>"]
        out.append(
            "<caption>Of the pull requests where the check ran. Warnings and failures count "
            "against the pass rate; a check that did not run is counted apart.</caption>"
        )
        out.append(
            "<tr><th>Check</th>" + "".join(f"<th>{LABELS[c]}</th>" for c in columns) + "</tr>"
        )
        ids = [i for i in ORDER if any(i in e.checks for e in entries)]
        ids += sorted({i for e in entries for i in e.checks} - set(ids))
        for check in ids:
            title = TITLES.get(check, check)
            cells = [
                rate([e.checks[check] for e in members(c, entries) if check in e.checks])
                for c in columns
            ]
            out.append(f"<tr><th>{escape(title)}</th>{''.join(cells)}</tr>")
        out += ["</table>", "<h2>Week by week</h2>", "<table>"]
        out.append(
            "<caption>Overall result of each pull request: pass when no check failed, warned or "
            "did not run.</caption>"
        )
        out.append(
            "<tr><th>Week</th>" + "".join(f"<th>{LABELS[c]}</th>" for c in columns) + "</tr>"
        )
        weeks: dict[str, list[Entry]] = defaultdict(list)
        for entry in entries:
            year, week, _ = entry.created.isocalendar()
            weeks[f"{year}-W{week:02d}"].append(entry)
        for week in sorted(weeks, reverse=True):
            results = [
                rate(
                    [
                        "pass"
                        if e.result == "pass"
                        else "not run"
                        if e.result == "incomplete"
                        else e.result
                        for e in members(c, weeks[week])
                    ]
                )
                for c in columns
            ]
            out.append(f"<tr><th>{week}</th>{''.join(results)}</tr>")
        out.append("</table>")
    if skipped:
        out.append(f'<p class="note">{skipped} files were skipped: not cleanbill reports.</p>')
    out.append(f'<p class="note">Generated {now:%Y-%m-%d %H:%M} UTC.</p>')
    out += ["</body>", "</html>"]
    return "\n".join(out) + "\n"
