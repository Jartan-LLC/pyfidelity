# Contributing

## Setup

Without write access to the repository, fork it and clone your fork. Make your change on
a branch of the fork, then open a pull request against `main`.

```bash
uv venv        # skip in the devcontainer or with an environment already active
make install
```

`make install` installs the project's dependencies and gate tools. Rerun it after
dependencies change. Run it in the main checkout to install the shared pre-commit hook.
Linked worktrees get their own `.venv` and leave the hook alone. A checkout with
`core.hooksPath` set also skips hook installation. Make targets find the environment
themselves. Activate `.venv` only if you want `pytest` directly on your shell's PATH.

Requires Python 3.13+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).
`make lint` runs the [pre-commit](https://pre-commit.com/) hooks; some need
Docker (actionlint, lychee) and Node (markdownlint) — the devcontainer has both.

The devcontainer also fetches Camoufox and its system libraries (about 1.3 GB); set
`PYFIDELITY_SKIP_BROWSER=1` on the host before creating it to skip both. Its desktop, for
watching the browser, is on the forwarded port 6080 and has no password.

## Verify before opening a PR

```bash
make check
```

Runs CI's lint, typecheck, test, build and docs checks, which must pass before merge. It
also runs the dependency audit, which is advisory. CI alone runs the tests on each
supported Python and builds the dev container when a change touches its inputs.

`make test`, which `make check` runs, fails when branch coverage of the package is below
`COVERAGE_FLOOR` in the `Makefile`. The floor counts the browser-launch tests, which skip when
Camoufox isn't installed: the total is then lower and may miss the floor. Install Camoufox with
`python -m camoufox fetch`, or run the suite without measuring coverage:

```bash
make test COVERAGE_ARGS=
```

`make check` never runs the integration tests, and a plain `pytest` leaves them out.

Without write access to the repository, never run the integration tests, the live proof suite
(`tests/live_proof/`), a login or a `dry=False` order: each acts on a real Fidelity account, and a
`dry=False` order trades. Test a change to any of these paths with the unit suite; a maintainer
runs the live tests.

## Conventions

- Commits follow [Conventional Commits](https://www.conventionalcommits.org/)
  (`feat:`, `fix:`, `docs:`, `refactor:`, `chore:`). So do PR titles, which a squash
  merge can use as the commit subject.
- A commit message says why the change was made; the diff already shows what changed.
- A PR description answers the [pull request template](.github/PULL_REQUEST_TEMPLATE.md)'s
  prompts.
- The pull request that first breaks a public name, signature or field after a release also sets
  `__version__` in `src/pyfidelity/__init__.py` to the next major version. The diff of the surface
  snapshot in `tests/public_api/` shows such a break.
- Remove a public name only as the support policy's [deprecation rule](docs/support.md#deprecations)
  allows.
- User-facing changes go in `CHANGELOG.md` under `## [Unreleased]`.
- Docstrings follow the API convention's
  [docstring rules](docs/development/api_convention.md#docstrings).
- `>>>` examples in docstrings run as tests, so keep them executable and their
  expected output exact — the suite fails when one drifts from the code.
- Tests and fixtures hold no real account data: use made-up values only.
- Report security issues privately via [SECURITY.md](.github/SECURITY.md), not a public issue.

## Maintaining

To cut a release, follow [RELEASING.md](RELEASING.md).

The integration tests (`make test-integration`) and the live proof suite (`tests/live_proof/`) log
in to a real Fidelity account, so run them by hand only.

The integration tests' trading tests need `--test-ticker` and are dry by default. A live run
(`make test-integration ARGS='--test-ticker X --account-number Z12345678 --no-dry'`) must name the
account its orders go to with `--account-number`; a dry run without it uses the first account
Fidelity lists, which can be any of them.

Any other pytest run leaves the integration tests out unless it passes `--run-integration`,
whatever its `-m`: `pytest -m trading` runs only the trading unit tests, and
`pytest tests/integration` alone collects nothing. `--run-integration` adds the integration tests
to the rest of the run's selection: `pytest --run-integration` runs every test, the integration
tests included.
