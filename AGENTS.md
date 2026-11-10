# pyfidelity

Async Python library that drives Fidelity's website in a Camoufox browser: login with 2FA,
accounts, positions, balances and orders.

## Rules

The project rules live in `GUARDRAILS.md`, ranked by how firmly each holds. Claude Code
loads them through the import below; any other agent reads `GUARDRAILS.md` before
starting work.

@GUARDRAILS.md

## Corrections

- The browser is Camoufox, not Playwright's Firefox: `python -m camoufox fetch` installs it
  (`playwright install firefox` doesn't), and `AsyncBrowserManager` launches it through
  Camoufox.

## Skills

<!-- Add project-specific skills and conventions here as they develop. Kept when empty: the
heading is what prompts adding one. -->

## Verify

Run `make check` before declaring work done — it runs CI's lint, typecheck, test, build
and docs checks, and the advisory dependency audit:

```bash
make check
```

Individual targets (`make lint`, `make test`, `make docs`, …) speed up the inner
loop; `make help` lists them.
