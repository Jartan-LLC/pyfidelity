# Contributing

## Setup

```bash
uv venv        # skip in the devcontainer or with an environment already active
make install
```

`make install` installs the project's dependencies and the gate tools, and wires the
pre-commit hook; rerun it after dependencies change. Make targets find the environment
themselves; activate `.venv` only if you want `pytest` directly on your shell's PATH.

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

`make check` doesn't run the integration tests: they log in to a real Fidelity account, so they
run by hand (`make test-integration`), only when the maintainer asks. Their trading tests are
dry by default. A live run (`ARGS='--test-ticker X --account-number Z12345678 --no-dry'`) must
name the account its orders go to with `--account-number`; a dry run without it uses the first
account Fidelity lists, which can be any of them. A bare `pytest` leaves them out too, through a
default `-m 'not integration'`, so `pytest tests/integration` alone collects nothing. Any `-m`
of your own replaces that default, and the integration tests also carry the `auth`, `accounts`
and `trading` markers: `pytest -m trading` also runs them, which logs in to the real account. To
run one category of unit tests, use `-m 'trading and not integration'`.

## Conventions

- Commits follow [Conventional Commits](https://www.conventionalcommits.org/)
  (`feat:`, `fix:`, `docs:`, `refactor:`, `chore:`). So do PR titles, which a squash
  merge can use as the commit subject.
- A commit message says why the change was made; the diff already shows what changed.
- A PR description answers the [pull request template](.github/PULL_REQUEST_TEMPLATE.md)'s
  prompts.
- User-facing changes go in `CHANGELOG.md` under `## [Unreleased]`.
- `>>>` examples in docstrings run as tests, so keep them executable and their
  expected output exact — the suite fails when one drifts from the code.
- Report security issues privately via [SECURITY.md](.github/SECURITY.md), not a public issue.

## Maintaining

To cut a release, follow [RELEASING.md](RELEASING.md).
