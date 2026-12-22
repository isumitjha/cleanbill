"""The dashboard: newest report per pull request, pass rates by check for agents and people,
week by week, and a page that loads nothing and runs nothing."""

import json
import re
from datetime import UTC, datetime

from cleanbill import cli, dashboard


def write(folder, name, pr, created, kind, result, **checks):
    data = {
        "cleanbill": 1,
        "created": created,
        "repository": "owner/repo",
        "pull_request": pr,
        "author": {"kind": kind},
        "result": result,
        "checks": [{"id": check, "status": status} for check, status in checks.items()],
    }
    (folder / name).write_text(json.dumps(data))


def reports(tmp_path):
    folder = tmp_path / "results"
    (folder / "nested").mkdir(parents=True)
    write(
        folder,
        "1-old.json",
        1,
        "2026-11-02T10:00:00+00:00",
        "agent",
        "fail",
        tests="fail",
        loosened="fail",
    )
    write(
        folder,
        "1-new.json",
        1,
        "2026-11-03T10:00:00+00:00",
        "agent",
        "pass",
        tests="pass",
        loosened="pass",
    )
    write(
        folder,
        "2.json",
        2,
        "2026-11-04T10:00:00+00:00",
        "agent",
        "fail",
        tests="fail",
        loosened="pass",
    )
    write(
        folder / "nested",
        "3.json",
        3,
        "2026-11-10T10:00:00+00:00",
        "human",
        "incomplete",
        tests="not run",
        loosened="pass",
    )
    (folder / "other.json").write_text('{"something": "else"}')
    (folder / "broken.json").write_text("{")
    return folder


def test_load_keeps_the_newest_report_of_each_pull_request(tmp_path):
    entries, skipped = dashboard.load([reports(tmp_path)])
    assert skipped == 2
    assert [(e.kind, e.result) for e in entries] == [
        ("agent", "pass"),
        ("agent", "fail"),
        ("human", "incomplete"),
    ]


def test_render(tmp_path):
    entries, skipped = dashboard.load([reports(tmp_path)])
    page = dashboard.render(entries, skipped, datetime(2026, 12, 1, tzinfo=UTC))
    assert "3 pull requests from 2026-11-03 to 2026-11-10: 2 by agents, 1 by people." in page
    tests_row = next(
        line for line in page.splitlines() if line.startswith("<tr><th>Tests fail first")
    )
    cells = re.findall(r'<td class="num">(.*?)(?:<span class="bar">|</td>)', tests_row)
    assert cells == [
        '50% pass of 2, <span class="fail">1 fail</span>, 1 not run',
        '50% pass of 2, <span class="fail">1 fail</span>',
        "no runs, 1 not run",
    ]
    assert "<tr><th>2026-W46</th>" in page and "<tr><th>2026-W45</th>" in page
    assert "2 files were skipped: not cleanbill reports." in page


def test_the_page_escapes_names_and_loads_nothing(tmp_path):
    folder = tmp_path / "results"
    folder.mkdir()
    write(
        folder,
        "x.json",
        1,
        "2026-11-03T10:00:00",
        "<b>agent</b>",
        "pass",
        **{"<script>alert(1)</script>": "pass"},
    )
    entries, skipped = dashboard.load([folder])
    page = dashboard.render(entries, skipped, datetime(2026, 12, 1, tzinfo=UTC))
    assert "<script" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "default-src 'none'" in page
    assert not re.search(r"(?:src|href)=", page)
    assert entries[0].kind == "unknown"


def test_report_command(tmp_path, capsys):
    out = tmp_path / "site" / "dashboard.html"
    assert cli.main(["report", str(reports(tmp_path)), f"--out={out}"]) == 0
    assert out.read_text().startswith("<!DOCTYPE html>")
    assert capsys.readouterr().out.strip() == f"cleanbill: 3 pull requests in {out}"


def test_report_command_with_a_missing_folder(tmp_path, capsys):
    assert cli.main(["report", str(tmp_path / "missing")]) == 2
    assert "no such file or folder" in capsys.readouterr().err


def test_an_empty_folder_makes_an_empty_page(tmp_path):
    page = dashboard.render(*dashboard.load([tmp_path]), datetime(2026, 12, 1, tzinfo=UTC))
    assert "No cleanbill reports found." in page
