# Releasing

How to cut a release from `main`. The workflows a tag runs are listed in
[Publishing](docs/scaffold.md#publishing).

## Cut a release

1. Choose the version, written `X.Y.Z` below, a pre-release suffix included. Write a
   pre-release as `4.0.0-rc.1`. [Pre-releases](#pre-releases) says what one publishes.
2. On a branch from `main`, move the entries under `## [Unreleased]` in `CHANGELOG.md` to a new
   section below it, headed `## [X.Y.Z] - YYYY-MM-DD`, breaking entries first under each
   heading. That section becomes the release notes; an entry may wrap across lines, since the
   notes join them. Then replace the `[Unreleased]` link, which compares from the previous tag
   (`v4.0.0-rc.1` before 4.0.0), and add a link for the new version. Keep all link definitions
   at the end of the file, below every section and after a blank line, since one written
   straight after an entry becomes part of that entry's text:

   ```markdown
   [Unreleased]: https://github.com/Jartan-LLC/pyfidelity/compare/vX.Y.Z...HEAD
   [X.Y.Z]: https://github.com/Jartan-LLC/pyfidelity/releases/tag/vX.Y.Z
   ```

3. On the same branch, set `__version__ = "X.Y.Z"` in `src/pyfidelity/__init__.py`, written
   exactly as the tag writes it. The built package takes its version from there.
   When that version differs from the tag, `4.0.0rc1` against `v4.0.0-rc.1` included,
   `publish-pypi.yml` fails without publishing, and the tag gets no GitHub Release.
4. Open a pull request titled `chore(release): X.Y.Z` from that branch and merge it once its
   checks pass.
5. Wait for CI to pass on the commit the merge made on `main`. A `v*` tag publishes without
   waiting for CI, so tag only a commit whose CI run passed:

   ```bash
   sha=$(gh pr view <PR number> --json mergeCommit --jq .mergeCommit.oid)
   gh run list --workflow ci.yml --commit "$sha"
   gh run watch <run ID> --exit-status   # exits non-zero if the run failed
   ```

   `gh run list` prints nothing until GitHub has created the run; run it again until the run
   appears. If the run fails, fix `main` through another pull request and repeat this step
   with that one.
6. Run the wider CI legs on that commit: the lowest allowed dependency versions, macOS and
   Windows. A manual run needs a branch, so push one at the commit:

   ```bash
   git fetch origin   # so the merge commit exists locally
   git push origin "$sha:refs/heads/wider/X.Y.Z"
   gh workflow run ci.yml --ref wider/X.Y.Z -f wider_legs=true
   gh run list --workflow ci.yml --branch wider/X.Y.Z   # again, until the run appears
   gh run view <run ID> --json headSha --jq .headSha    # must print the same commit as: echo "$sha"
   gh run watch <run ID> --exit-status
   git push origin --delete wider/X.Y.Z
   ```

   All three `wider` jobs must pass; the `check` job doesn't count them, so look at the run's
   own result. If one fails, don't tag. Fix it through another pull request and repeat from the
   CI step with that one. For macOS or Windows, that pull request can instead stop naming the
   system, in `pyproject.toml`'s classifiers and in the docs; take its leg out of `ci.yml` too,
   since a test keeps the two the same.
7. When the owner asks for it, run the integration tests on that commit, on your own computer,
   in dry mode (the default), with a Fidelity login: `make test-integration`. CI never runs
   them.
8. Tag that commit and push the tag, with git, from an account that has the repository's admin
   role: the `v* admin` tag ruleset lets only that role create release tags. Check the tag's name
   and `$sha` before you push: nobody can move or delete a pushed tag while the `v*` ruleset is
   on, and once anything has published from it, it stays
   ([Removing a wrong tag](#removing-a-wrong-tag)).

   ```bash
   git fetch origin   # so the merge commit exists locally
   sha=$(gh pr view <PR number> --json mergeCommit --jq .mergeCommit.oid)   # again, in case the CI step's shell is gone
   git tag vX.Y.Z "$sha"
   git push origin vX.Y.Z
   ```

   The tag is `v` and the version exactly as the changelog heading writes it: the release and
   publish workflows run on `v*` tags, and `release.yml` takes the notes from `## [X.Y.Z]`.
   Never create the release from GitHub's web form: it creates the Release before the tag's
   `release.yml` run, which then leaves it as it is, without the wheel and sdist, the CHANGELOG
   notes, the pre-release flag or the Latest choice.

## After the tag

The tag starts three runs. `publish-pypi.yml` uploads the wheel and sdist to PyPI. `release.yml`
waits up to 45 minutes for that upload, then creates the GitHub Release with the same two files. A
tag whose upload hasn't succeeded by then gets no Release. `pages.yml` deploys the docs site from
the highest full-release `v*` tag, and does nothing while the repository is private.

1. Approve the upload within 45 minutes. The `publish-pypi.yml` run waits at its `publish-pypi`
   job for the `pypi` environment's required reviewer. Find the run:

   ```bash
   gh run list --workflow publish-pypi.yml --branch vX.Y.Z
   ```

   On the run's page, choose Review deployments, select `pypi`, then Approve and deploy.
2. Check that all three runs succeeded:

   ```bash
   gh run list --branch vX.Y.Z
   ```

3. Check that `gh release view vX.Y.Z` shows the notes and lists the wheel and sdist. If the
   `release.yml` run warns that it used generated notes, `CHANGELOG.md` had nothing under
   `## [X.Y.Z]` at the tag; the warning says why.
4. Check that the version's page on PyPI, under <https://pypi.org/project/pyfidelity/>, lists the
   same two files.
5. Consumers move to the release with `uv lock --upgrade-package pyfidelity`.

### If a run fails

Never move or reuse a tag, and never re-run all of a `publish-pypi.yml` run's jobs: that builds the
wheel and sdist again, and the new files can differ in bytes from the ones already uploaded.

- **`publish-pypi.yml` failed on a runner, network or PyPI error**: re-run its failed jobs, with
  `gh run rerun <run ID> --failed`. The upload skips files PyPI already holds with the same bytes,
  so the re-run finishes a partial upload. If PyPI rejects a file because it holds one of that name
  with different bytes, release a new patch version: PyPI never replaces a file.
- **`release.yml` found no successful publish run**, because the upload failed, was cancelled or
  was approved too late: once the tag's `publish-pypi.yml` run has succeeded, re-run the
  `release.yml` run's failed jobs, with `gh run rerun <run ID> --failed`.
- **`release.yml` was cancelled**: once the publish run has succeeded, re-run all its jobs, with
  `gh run rerun <run ID>`. If it was uploading the Release's files, it left a draft Release, which
  the re-run deletes and creates again.
- **`release.yml` still fails after the publish run succeeded**:
  [create the Release by hand](#creating-the-release-by-hand).
- **`release.yml` fails with `The notes job passed no notes`**: GitHub withheld the notes because
  some of their text looks like a secret, and a re-run fails the same way. Check that the version's
  `CHANGELOG.md` section holds no real secret, then
  [create the Release by hand](#creating-the-release-by-hand).
- **`pages.yml` failed**: re-run its failed jobs, or start it by hand with
  `gh workflow run pages.yml --ref main`, which also deploys the highest full-release tag. A docs
  fix on `main` reaches the site with the next release.
- **The code is at fault**: fix it through a pull request, then release a new version.

### Creating the Release by hand

Only once the tag's `publish-pypi.yml` run has succeeded, and from the files that run uploaded,
never from a new build. In a checkout of the tag:

```bash
git switch --detach vX.Y.Z
gh run list --workflow publish-pypi.yml --event push --commit "$(git rev-parse 'vX.Y.Z^{commit}')"
gh run download <publish run ID> --name dist --dir /tmp/vX.Y.Z
python3 ci/release_notes.py X.Y.Z CHANGELOG.md >/tmp/vX.Y.Z-notes.md
gh release create vX.Y.Z /tmp/vX.Y.Z/* --title vX.Y.Z --notes-file /tmp/vX.Y.Z-notes.md --verify-tag --latest
```

Change the last command where it applies:

- The notes file is empty (the script says why): pass `--generate-notes` in place of
  `--notes-file` and its path.
- A pre-release: pass `--prerelease` in place of `--latest`.
- A full release whose version is below an existing Release's: pass `--latest=false`.

If a draft Release for the tag exists, delete it first with `gh release delete vX.Y.Z --yes`, which
leaves the tag. Then check the Release as [After the tag](#after-the-tag) says.

## Removing a wrong tag

Remove a tag only while nothing has published from it: PyPI never takes the same version's files
again. First cancel each of the tag's runs that hasn't completed, then check what the runs did:

```bash
gh run list --branch vX.Y.Z
gh run cancel <run ID>    # each run not yet completed
gh run view <run ID> -v   # each run: lists the steps of its jobs
gh release view vX.Y.Z --json isDraft --jq .isDraft
```

Nothing has published if both hold:

- the `publish-pypi.yml` run didn't start its `Upload to PyPI` step. A run cancelled while it waited
  for the `pypi` approval didn't;
- `gh release view` prints `release not found`, or `true` for a draft that a cancelled
  `release.yml` run left. Delete a draft before the tag, with `gh release delete vX.Y.Z --yes`:
  deleting the tag would leave it behind.

Otherwise leave the tag and follow [A published version is bad](#a-published-version-is-bad).

Two rulesets forbid deleting a `v*` tag. The admin role bypasses `v* admin`, but nobody bypasses
`v*`, so an admin turns `v*` off, deletes the tag and turns `v*` on again. Run the commands in one
bash session, which keeps the ruleset as it was in `$before`:

```bash
id=$(gh api repos/{owner}/{repo}/rulesets --jq '.[] | select(.name == "v*") | .id')
fields='{name, target, enforcement, bypass_actors, conditions, rules}'
before=$(gh api "repos/{owner}/{repo}/rulesets/$id" --jq "$fields")
gh api "repos/{owner}/{repo}/rulesets/$id" --jq "$fields | .enforcement = \"disabled\"" |
  gh api -X PUT "repos/{owner}/{repo}/rulesets/$id" --input - --jq .enforcement
gh api -X DELETE repos/{owner}/{repo}/git/refs/tags/vX.Y.Z
gh api -X PUT "repos/{owner}/{repo}/rulesets/$id" --input - --jq .enforcement <<<"$before"
gh api "repos/{owner}/{repo}/rulesets/$id" --jq "$fields" | diff <(echo "$before") -
git tag -d vX.Y.Z
```

Run the last `PUT` and the `diff` even if the `DELETE` fails. The `PUT` must print `active` and the
`diff` nothing; until both hold, release tags aren't protected as before. If the `diff` prints
lines, set what they show back in Settings > Rules > Rulesets > `v*`.

If the tag was the highest full release and its `pages.yml` run completed, the site still shows its
docs. Deploy the highest full-release tag left:

```bash
gh workflow run pages.yml --ref main
```

If no full-release tag is left, that run fails, and the site keeps the removed tag's docs until the
next full release.

## A published version is bad

Once anything has published from a tag, leave the tag and what it published in place, and fix
forward:

1. Fix or revert the change on a branch from `main`, and release it as the next patch version, as
   [Cut a release](#cut-a-release) says.
2. If nobody should install the bad version, yank it on PyPI, and name the fixed version in the bad
   version's GitHub Release notes.

## Pre-releases

For a tag with a pre-release version, such as `v4.0.0-rc.1`:

- `release.yml` creates a GitHub pre-release, which GitHub never marks Latest;
- `publish-pypi.yml` publishes the version normalized (`4.0.0rc1`), which installers skip
  unless asked for a pre-release, so `~=` pins don't move to it;
- `pages.yml` deploys the highest full release's docs again, so the site never shows a pre-release.
  Before the first full release, the run fails and says there is nothing to deploy.

`release.yml` builds a release's notes from its own CHANGELOG section only, so a final
release's section repeats the entries of its pre-releases, breaking ones first. 4.0.0's section
takes in 4.0.0-rc.1's entries instead, and rc.1 has no section of its own: 4.0.0 is the first
release published to PyPI.

## Rehearsing on TestPyPI

A manual run of `publish-pypi.yml` builds and checks the wheel and sdist as a tag's run does, then
uploads them to TestPyPI under the version the commit declares. It never uploads to PyPI, and
creates no tag and no GitHub Release. The upload fails until the `testpypi` environment and
TestPyPI's trusted publisher exist ([Publishing setup](#publishing-setup)).

Push the commit to rehearse as a branch named `dry-run/<name>`, then start the run on that branch:

```bash
git push origin <commit SHA>:refs/heads/dry-run/<name>
gh workflow run publish-pypi.yml --ref dry-run/<name>
gh run list --workflow publish-pypi.yml --branch dry-run/<name>   # again, until the run appears
gh run watch <run ID> --exit-status
git push origin --delete dry-run/<name>
```

The `testpypi` environment admits only `dry-run/` branches, so a run on any other ref fails before
it uploads. Never push a `v*` tag to rehearse: a tag publishes to PyPI. TestPyPI never replaces a
file either, so to rehearse other content under a version it holds, first change `__version__` on
the branch.

Once the run succeeds, check that the version's page on TestPyPI, under
<https://test.pypi.org/project/pyfidelity/>, lists the wheel and sdist.

## Publishing setup

`publish-pypi.yml` logs in by trusted publishing: the index accepts the workflow's own identity, so
no password or token is stored. Each index needs a GitHub environment (Settings > Environments) and
a trusted publisher (the project's Publishing page on the index):

| Index | Environment | Deployments admitted from | Required reviewer |
|---|---|---|---|
| PyPI | `pypi` | `v*` tags | yes |
| TestPyPI | `testpypi` | `dry-run/*` branches | no |

Neither environment holds a secret. Leave Prevent self-review off in `pypi` while it has a single
reviewer, who could otherwise not approve the run their own tag starts.

Each trusted publisher names the owner `Jartan-LLC`, the repository `pyfidelity`, the workflow
`publish-pypi.yml` and that index's environment.

`pages.yml` needs the Pages source set to GitHub Actions (Settings > Pages) and a `github-pages`
environment that admits `v*` tags and, for a manual run, the branch `main`. That environment holds
no secret either.
