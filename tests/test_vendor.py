"""The vendored tools keep their licences and are listed with the release they came from."""

from pathlib import Path

VENDOR = Path(__file__).parent.parent / "src" / "cleanbill" / "_vendor"
LICENSE = (Path(__file__).parent.parent / "LICENSE").read_text()


def test_every_vendored_tool_has_its_licence_and_is_listed():
    readme = (VENDOR / "README.md").read_text()
    tools = sorted(
        path.name for path in VENDOR.iterdir() if path.is_dir() and path.name != "__pycache__"
    )
    assert tools == ["clobbercheck", "fails_first", "planguard", "trustgate"]
    for tool in tools:
        assert (VENDOR / tool / "LICENSE").read_text().startswith("MIT License")
        assert f"`{tool}/LICENSE`" in readme


def test_the_vendored_versions_are_the_ones_listed():
    from cleanbill._vendor.trustgate import registry

    assert registry.VERSION == "0.2.0"
    readme = (VENDOR / "README.md").read_text()
    assert "| v0.2.0 | 34aa52417e50adabd655ca6faa8196c45dbc3119 |" in readme
