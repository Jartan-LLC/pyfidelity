# Live proof suite

These checks log in to a real Fidelity account and show what only Fidelity's site can: the
login with its second factor, the accounts, the trade ticket and, on an account that can
trade, the order preview. Only the operator runs them, by hand. No order is ever placed: the
suite can only build orders that stop at the preview.

`make test` and plain `pytest` never run them. To list them without starting anything:

```bash
pytest --collect-only tests/live_proof/check_gate.py
```

## Before you start

1. Set the variables in the environment, not on the command line:

   | Variable | Value |
   |---|---|
   | `FIDELITY_USERNAME`, `FIDELITY_PASSWORD` | the login |
   | `PYFIDELITY_LIVE_PROOF_ACCOUNT` | optional: the account for the ticket checks. Without it, the first account whose positions were read |
   | `PYFIDELITY_LIVE_PROOF_TRADING_ACCOUNT` | optional: an account that can trade, under the same login. The preview checks need it |

2. Keep the session file of the device Fidelity already trusts, and pass it with `--session`, for
   example `--session tests/integration/.session/fidelity_session.json`. The suite then logs in as
   that device, and #203 and #204 still walk Fidelity's 2FA pages on it. **Without a session file,
   the run logs in as a new device and risks Fidelity's rate limit.**
3. Have the phone that gets Fidelity's texts at hand, and work in a terminal you can type in.
4. For the preview checks, run while the market is open.

## Run it

The whole gate, with the browser's window:

```bash
python -m tests.live_proof --show-browser --session tests/integration/.session/fidelity_session.json
```

With `--show-browser` you can read a login page the library doesn't know.

- **Don't approve the notification** Fidelity sends to its app. Issue #203 shows that waiting on
  it ends without an approval; an approval fails #203 and #204.
- **Type the code** Fidelity texts you when #204 asks for it. The suite first submits it with one
  digit changed, then as you typed it. If you mistype it, #204 asks once more, so twice at most.

The gate uses two logins: one with your password, and at the very end one with a made-up
password. Fidelity may answer that one by refusing logins for a while.

| Option | Meaning |
|---|---|
| `ISSUE ...` | run only these issues' checks, in the gate's order. An issue's preview check runs with it |
| `--session PATH` | the session file: its device logs in, and the new session is saved there. Without it, `tests/integration/.session/live_proof_session.json`, which git ignores. Any other path inside the repository is refused |
| `--show-browser` | show the browser's window |

## Read the result

Each check prints one line: the issue, `passed`, `failed` or `not run`, and a short text. The
last line says whether every required check passed. Only a preview check can be `not run`, and
only when no trading account was given. The exit code is zero if every chosen required check
passed and no preview check failed.

The lines hold no account number, name, amount, holding, credential or page address, and the
suite writes no file but the session file. Your own typing stays on the terminal, the code
included.

## Run a part again

```bash
python -m tests.live_proof --session tests/integration/.session/fidelity_session.json 143 217
```

- **#203, #204, #146 and #205 each spend a login attempt** when chosen; #203 and #204 share one,
  and so do #146 and #205. The other checks spend none: they restore the session file.
- Choose #203 and #204 together when other checks are to follow: #203 alone saves no new session.
- After #146 or #205 the client is logged out. The session file stays, and later runs can use it
  until Fidelity ends the session.

## Afterwards

The session file is a live login: never commit or share it. Keep the trusted device's file for the
next login, as a login without it is a new device's.
