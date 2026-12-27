# Scaffold

pyfidelity follows [scaffold](https://github.com/Jartan-LLC/scaffold), a GitHub template
repository: it was ported from scaffold area by area rather than created with *Use this
template*. This page covers the parts that came from scaffold and how to pull in later
scaffold changes.

## Liza

The `liza` Feature activates Liza in each clone when the container is created, and
`liza-toolchain` adds its agent tools. To undo activation in a clone, run `liza-deactivate`;
the next container create activates it again. To opt out of either Feature, follow the
Removal steps on its page ([liza](https://github.com/Jartan-LLC/enchantments/blob/main/src/liza/README.md),
[liza-toolchain](https://github.com/Jartan-LLC/enchantments/blob/main/src/liza-toolchain/README.md)).

Each Claude session selects its mode at start; start a new session to switch.

| Mode | For | Start it |
|---|---|---|
| Pairing | everyday work; you approve each step | open Claude in an activated clone |
| Adversarial Pairing | one high-stakes change, reviewed by separate sessions | see below |
| Multi-agent | a goal large enough to decompose and run unattended | see below |

**Adversarial Pairing.** Open one Claude session per role and keep the pairing's
blackboard and worktree in `.adversarial/`, because a multi-agent init deletes `.liza/` and `.worktrees/`:

```text
/adversarial-pairing doer .adversarial/<name>.md
/adversarial-pairing reviewer-1 .adversarial/<name>.md
```

When the doer asks where to create its worktree, answer `.adversarial/worktrees/<name>`.
In that worktree, the doer runs `uv venv` and `make install` before its first `make check`,
so the checks run against the worktree's own code rather than the main checkout's install.

**Multi-agent.** Commit a goal document first, then:

```bash
liza init "<goal>" --spec specs/<goal>.md --post-worktree-cmd "uv venv -q --allow-existing && make install"
liza tui
```

`--post-worktree-cmd` gives each task worktree its own `.venv`, which every `make` target
there uses, and runs `make install` in it. That install skips the git hook: Liza sets the
worktree's `core.hooksPath`, and `pre-commit install` refuses to run with it set. Liza's
[Getting Started](https://github.com/liza-mas/liza/blob/main/GETTING_STARTED.md) covers
the rest of the run: checkpoints, the operator session, logs.

## CI

`ci.yml`'s `check` job passes when every job in its `needs` list passed or was skipped. A
job joins or leaves that gate through two entries in `check`, `needs` and the `results`
array, so a job you add goes in both. A step added to an existing job, such as
another step in `python`, needs no `check` change.

The `python` job runs pyright, builds and checks the package with `make build`, and runs
pip-audit, which is advisory: its failure doesn't fail the job, and adds a warning annotation
naming pip-audit to the `python` check. `make build` installs only the hash-pinned packages in
`ci/build-requirements.txt`; when it fails because one is missing there, regenerate the file with
the command in its header.

One `test` leg fetches Camoufox and sets `PYFIDELITY_REQUIRE_CAMOUFOX`, so the
browser-launch tests run there instead of skipping. Only that leg applies the coverage floor,
`COVERAGE_FLOOR` in the `Makefile`, because the floor counts those tests. The other leg sets
`no-coverage` in the matrix and runs every test without measuring; a leg you add applies the
floor unless it sets `no-coverage` too.

The `wider` job tests what the package claims beyond those legs: its lowest allowed dependency
versions, macOS and Windows. It runs only when a manual run sets `wider_legs`
(`gh workflow run ci.yml --ref <branch> -f wider_legs=true`), and `check` doesn't count it.
`RELEASING.md` runs it on each release commit. Every leg fetches Camoufox and requires it, and
none applies the coverage floor. The macOS and Windows legs leave out `tests/ci`, whose scripts
run on Linux runners only. When a test needs something one of these systems lacks, skip it
there with `sys.platform` and a reason.

The `changes` job skips `python` and `test` when every changed file is Markdown,
`.pre-commit-config.yaml`, or under `docs/`, `.claude/` or `.github/`. A change to
`README.md`, `ci.yml` or anything under `src/` or `tests/` always runs them, and so does a
change to a file a test reads: `pages.yml`, `publish-pypi.yml`, `release.yml`,
`docs/exceptions.md` and `docs/reference.md`.
If a Python job or a test comes to read another file in a skipped path, such as a local
action under `.github/actions/`, add it to `_PYTHON_READS` in `ci/changes.py`.

`tests/ci/test_changes.py` fails when a test names a skipped file that `_PYTHON_READS`
lacks. To be found, the test must build the path from `Path(__file__)`, `.parent` or
`.parents[N]`, and string literals joined with `/`; the first part may be a module-level
name in the same file, such as `ROOT`. Pages a test finds with `glob()` don't count, so that
a docs change stays cheap: a pull request that breaks only such a page passes, and
`make check` or the weekly run catches it.

The dev container job runs only when a change touches one of its build inputs, which
`_DEVCONTAINER_INPUTS` in `ci/changes.py` lists. `pyproject.toml` and `uv.lock` are not
among them; `ci/requirements.txt` is, because `post-create.sh` reads uv's pin from it.
Scheduled and manual runs run every job but `wider`, so a `pyproject.toml` or `uv.lock`
change that breaks only the dev container build shows at the weekly run, not on its PR.

A private repository pays for Actions minutes, and GitHub bills each job as at least one
minute. Two levers cut those minutes:

- Each Dependabot PR runs CI. In each `updates` entry of `.github/dependabot.yml` whose
  PRs should batch a month of updates instead of a week, set `interval: "monthly"` and
  remove `day: "monday"`, which applies to weekly schedules.
- CI doesn't run on a pushed branch other than `main` until it has a PR, and each push to
  a PR cancels the run before it, which still bills the minutes it used. A review needs no
  PR, so finish review rounds on the pushed branch before opening the PR.

## Publishing

A `v*` tag runs these workflows; `RELEASING.md`, at the repository root, says how to cut one:

| Workflow | Publishes |
|---|---|
| `release.yml` | a GitHub Release with the wheel and sdist that the tag's `publish-pypi.yml` run uploaded, checked again by `ci/dist_shape.py`. It waits up to 45 minutes for that run, and creates no Release unless the run succeeded. Its notes are the tag's `CHANGELOG.md` section (`## [1.2.0]` for `v1.2.0`) with its hard-wrapped lines joined, or GitHub's generated notes, with a warning in the run, when there is no `CHANGELOG.md` or that section is missing, empty or holds only HTML comments. A PEP 440 or SemVer pre-release tag (`v1.2.0rc1`, `v1.2.0-rc.1`) makes a pre-release. A re-run replaces a draft that a cancelled run left, and changes nothing once the Release is published. A full release becomes Latest only when no full release has a higher version. Runs go one at a time, in push order: a tag's run waits until the previous tag's run finishes |
| `publish-pypi.yml` | the wheel and sdist, by trusted publishing, with no stored credential: a `v*` tag to PyPI, from the `pypi` environment, and a manual run to TestPyPI, from the `testpypi` environment. Its `build` job fails on a tag that isn't `v` and `__version__` in `src/pyfidelity/__init__.py`, then builds, checks and smoke-installs the files, and can't publish. The upload jobs, `publish-pypi` and `publish-testpypi`, only upload them |
| `pages.yml` | the docs site, <https://jartan-llc.github.io/pyfidelity/>, from the highest full-release `v*` tag, on a `v*` tag or a manual run. A pre-release or lower tag deploys the highest full release again, and with no full-release tag the run fails. It does nothing while the repository is private. The docs are built in a job that can't write to Pages, without installing the package |

The site leaves out the pages for maintainers and contributors, which are read on GitHub: this
page, `docs/pyfidelity_hierarchy_flow.md` and everything in `docs/development/`. To keep a new
maintainer page off the site, put it in `docs/development/`, or add it to `exclude_patterns` in
`docs/conf.py`, and don't list it in `docs/index.md`. A page on the site links to one of these by
its GitHub address; a relative link fails `make docs`.

## Syncing template updates

`.scaffold-sync` holds the newest scaffold commit this repository has ported or skipped.
List the scaffold commits after it:

```bash
git remote add upstream https://github.com/Jartan-LLC/scaffold.git  # once per clone
git fetch upstream
git log --oneline --reverse "$(cat .scaffold-sync)"..upstream/main  # not yet dealt with, oldest first
```

Oldest first, port each commit you want, and skip the others by leaving them out:

```bash
git cherry-pick -n <sha>   # stages the commit's change without committing it
```

- `cherry-pick` merges three ways, across the unrelated histories of scaffold and this
  repository. Resolve each conflict before the next pick, then adapt the change to this project.
  Where scaffold's side of a conflict holds a `TODO(/onboard)` marker or a placeholder, keep
  this project's side.
- A file this project deleted comes up as a `modify/delete` conflict. `git rm <path>` keeps it
  deleted, and the rest of the commit applies.
- Pick one commit at a time. A range (`A..B`) stops at its first conflict and won't continue
  over the staged result.
- `-n` makes no commit, so scaffold's subjects, and the `(#NNN)` numbers in them, which name
  scaffold's issues, stay out of this project's history.
- Scaffold's `main` is linear, so every commit picks without `-m`.

Then record the newest commit you ported or skipped, and commit `.scaffold-sync` with the
port, so the file always matches what the repository contains:

```bash
git rev-parse <sha> > .scaffold-sync
```

Open a PR, so CI runs before the changes land.
