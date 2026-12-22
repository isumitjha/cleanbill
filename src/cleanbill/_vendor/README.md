# Vendored tools

cleanbill runs four published tools by the same author. Their source is copied here from a tagged release, with its MIT licence, so that cleanbill installs nothing at run time, needs no network to install, and the GitHub Action runs exactly the code its commit pins.

| Tool | Release | Commit | Files | Licence |
| ---- | ------- | ------ | ----- | ------- |
| [fails-first](https://github.com/isumitjha/fails-first) | v0.2.0 | 4c0b457859b23520dbf0a0011dcaf04cfb8aa9c8 | `src/fails_first/cli.py` | MIT, `fails_first/LICENSE` |
| [clobbercheck](https://github.com/isumitjha/clobbercheck) | v0.2.0 | a30c3040db2ad2861e759713b72cffeaecfef678 | `src/clobbercheck/cli.py` | MIT, `clobbercheck/LICENSE` |
| [trustgate](https://github.com/isumitjha/trustgate) | v0.2.0 | 34aa52417e50adabd655ca6faa8196c45dbc3119 | `src/trustgate/*.py` | MIT, `trustgate/LICENSE` |
| [planguard](https://github.com/isumitjha/planguard) | v0.1.0 | 44b9cd6d71ce4af84077d84479642d0e00d4e153 | `src/planguard/cli.py` | MIT, `planguard/LICENSE` |

The files are unchanged, apart from two lines in trustgate, which assume an installed `trustgate` package:

- `trustgate/cli.py` imports its own modules relatively (`from . import lockfiles, registry`).
- `trustgate/registry.py` sets `VERSION = "0.2.0"` instead of reading the installed distribution's version.

Only the modules in `cleanbill/checks` import these. clobbercheck, trustgate and planguard are run through their `main()` with `--json`, the interface they document; fails-first has no JSON output, so `checks/tests.py` calls the functions its own `check()` calls.

To update a tool, copy the files from the new release tag, apply the two trustgate changes again, update the table, and run the tests. They are excluded from Ruff, which would reformat them, and type-checked with the rest.
