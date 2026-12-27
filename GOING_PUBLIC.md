# Going public and the first release

These steps, done once and in this order, take the repository public and publish 4.0.0, the first
release on public PyPI. A step number alone, such as step 11, is a step of this file; a step of
[RELEASING.md](RELEASING.md) is cited by its section.

Each step says who does it. `Owner` steps are done on GitHub, on PyPI or on the owner's machine.
`Repository` steps are pull requests here. Replace each `<...>` with your own value.

## Before the switch

### 1. Check that the work is done and both package accounts have 2FA

**Who:** Owner

Start only when every issue in the 4.0.0 milestone is closed except the three this file completes:
\#193, #194 and #195.

Sign in to [PyPI](https://pypi.org/manage/account/) and
[TestPyPI](https://test.pypi.org/manage/account/), which are two separate accounts, and turn on
two-factor authentication under Account settings on each. Steps 4, 7 and 15 act from them.

**Check:** both account pages show two-factor authentication as on, and this command lists exactly
those three issues. An empty list is a failure too.

```bash
gh issue list --repo Jartan-LLC/pyfidelity --milestone 4.0.0 --limit 100
```

### 2. Set the description, homepage and topics

**Who:** Owner

The description must not say "async/sync": the library is async only. `pyproject.toml`'s
`description` is a starting point. The homepage is the docs site, which opens at step 17.

```bash
gh repo edit Jartan-LLC/pyfidelity \
  --description "<one-line description>" \
  --homepage https://jartan-llc.github.io/pyfidelity/ \
  --add-topic <topic> --add-topic <topic>
```

**Check:** this prints the three values.

```bash
gh repo view Jartan-LLC/pyfidelity --json description,homepageUrl,repositoryTopics
```

### 3. Retire the greenseed index

**Who:** Owner

Greenseed is the private index that releases went to before PyPI. No secret for it may exist once
the repository is public. First check that nothing on `main` still reads one; this must print
nothing:

```bash
git fetch origin
git grep PRIVATE_PYPI origin/main -- .github
```

List every place a `PRIVATE_PYPI_*` secret could be. The commands show names, never values. The
organization's list needs one more permission for `gh`.

```bash
gh auth refresh -s admin:org
gh secret list --repo Jartan-LLC/pyfidelity
gh secret list --repo Jartan-LLC/pyfidelity --app dependabot
gh secret list --org Jartan-LLC
gh secret list --org Jartan-LLC --app dependabot
gh api repos/Jartan-LLC/pyfidelity/environments --jq '.environments[].name'
gh secret list --repo Jartan-LLC/pyfidelity --env <environment>   # for each name listed
```

Before deleting an organization secret, check that no other repository uses it. Delete each
`PRIVATE_PYPI_*` secret with the flags that listed it, for example:

```bash
gh secret delete <secret name> --repo Jartan-LLC/pyfidelity --env <environment>
```

Then, on the greenseed index, remove the CI user the workflow uploaded as.

Never upload a build made before 4.0.0 to PyPI. Its only earlier upload is step 4's placeholder.

**Check:** the list commands, run again, show no `PRIVATE_PYPI_*` name, and the index refuses a
login as the CI user.

### 4. Hold the name on PyPI and TestPyPI

**Who:** Owner

The public README tells people to install `pyfidelity`, so the name must be yours before the
switch, and
[a pending publisher doesn't reserve it](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/).
Steps 7 and 15 add publishers to the projects this step creates, and step 9 uploads to
TestPyPI's. Upload a placeholder to both: version 0.0.0, with no code in it.

Check that the name is free on both:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/pyfidelity/json
curl -s -o /dev/null -w '%{http_code}\n' https://test.pypi.org/pypi/pyfidelity/json
```

Each must print `404`. If either prints anything else, someone may already hold the name: stop
here and decide on the package name first.

Build the placeholder in a new directory outside the repository:

```bash
mkdir /tmp/name-hold && cd /tmp/name-hold
cat >pyproject.toml <<'EOF'
[project]
name = "pyfidelity"
version = "0.0.0"
description = "Holds the name for pyfidelity until its first release, 4.0.0."

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
bypass-selection = true
EOF
uv build
```

`dist/` then holds `pyfidelity-0.0.0-py2.py3-none-any.whl` and `pyfidelity-0.0.0.tar.gz`.

The upload needs an API token that can act on your whole account, because a token for one project
needs the project to exist. Never put the token in a command or a file: paste it at the prompt,
which keeps it out of the shell history, and delete it on the site right after the upload. Use
bash. In zsh, macOS's default shell, run `bash` first, because zsh's `read -p` means something
else.

On PyPI, under Account settings > API tokens, add a token with the scope Entire account, then:

```bash
read -rsp 'PyPI token: ' UV_PUBLISH_TOKEN && export UV_PUBLISH_TOKEN
uv publish dist/*
unset UV_PUBLISH_TOKEN
```

Delete the token on PyPI. Add one on TestPyPI the same way, then:

```bash
read -rsp 'TestPyPI token: ' UV_PUBLISH_TOKEN && export UV_PUBLISH_TOKEN
uv publish --publish-url https://test.pypi.org/legacy/ dist/*
unset UV_PUBLISH_TOKEN
```

Delete the token on TestPyPI.

Yank 0.0.0 on both, so installers skip it. Under Your projects, choose Manage next to
`pyfidelity`, then Releases, then Options next to 0.0.0, then Yank, with the reason "Placeholder;
the first release is 4.0.0".

**Check:** Your projects lists `pyfidelity` on [PyPI](https://pypi.org/manage/projects/) and on
[TestPyPI](https://test.pypi.org/manage/projects/), 0.0.0 shows as yanked on both, and neither
account has an API token left from this step.

### 5. Set the repository's features and merge methods

**Who:** Owner

Turn Wiki and Projects off and Discussions on, and allow squash merges only:

```bash
gh repo edit Jartan-LLC/pyfidelity \
  --enable-wiki=false --enable-projects=false --enable-discussions \
  --enable-squash-merge --enable-merge-commit=false --enable-rebase-merge=false
```

Then, in Settings > General > Features, select Sponsorships.

If GitHub refuses one of these while the repository is private, do it right after step 11, before
the tag.

**Check:** the repository's page shows the Sponsor button, and this prints `true` for
`has_discussions` and `allow_squash_merge` and `false` for the other four:

```bash
gh api repos/Jartan-LLC/pyfidelity --jq '{has_wiki, has_projects, has_discussions,
  allow_squash_merge, allow_merge_commit, allow_rebase_merge}'
```

### 6. Set up Dependabot and require pinned actions

**Who:** Owner

1. In Settings > Advanced Security, enable Dependabot alerts, then Dependabot security updates.
2. In Settings > Actions > General, under Actions permissions, select Require actions to be pinned
   to a full-length commit SHA, then Save. Every workflow already pins its actions.
3. On the same page, under Workflow permissions, decide on Allow GitHub Actions to create and
   approve pull requests:
   - On: `dependabot-automerge.yml` approves each minor or patch Dependabot pull request, security
     updates included, and it merges without you once its checks pass.
   - Off: that workflow fails on those pull requests, and you review and merge them by hand.

If GitHub refuses one of these while the repository is private, do it right after step 11, before
the tag.

**Check:** the four commands print, in order, `HTTP/2.0 204 No Content`, `true`, `true`, and `true`
or `false` as you chose in 3.

```bash
gh api -i repos/Jartan-LLC/pyfidelity/vulnerability-alerts | head -n 1
gh api repos/Jartan-LLC/pyfidelity/automated-security-fixes --jq .enabled
gh api repos/Jartan-LLC/pyfidelity/actions/permissions --jq .sha_pinning_required
gh api repos/Jartan-LLC/pyfidelity/actions/permissions/workflow --jq .can_approve_pull_request_reviews
```

### 7. Set up GitHub Pages and TestPyPI publishing

**Who:** Owner

1. In Settings > Pages, set Source to GitHub Actions.
2. In Settings > Environments, open `github-pages`, or create it if it isn't listed. Under
   Deployment branches and tags, choose Selected branches and tags, with the branch rule `main` and
   the tag rule `v*`. The 4.0.0 tag deploys the docs site, and `main` lets a manual run deploy it
   again.
3. Create the environment `testpypi` with one branch rule, `dry-run/*`. The rule stops a stray
   manual run, on `main` say, from uploading 4.0.0 to TestPyPI before the rehearsal: TestPyPI never
   takes a file name twice. Add no reviewer and no secret to either environment.
4. On [TestPyPI](https://test.pypi.org/manage/projects/), choose Manage next to `pyfidelity`, then
   Publishing, and add a publisher on the GitHub tab with exactly these values:

   | Field | Value |
   |---|---|
   | Owner | `Jartan-LLC` |
   | Repository name | `pyfidelity` |
   | Workflow name | `publish-pypi.yml` |
   | Environment name | `testpypi` |

If GitHub refuses one of these while the repository is private, do it right after step 11, before
the tag.

**Check:** TestPyPI's Publishing page lists the publisher, and the commands print what their
comments say:

```bash
gh api repos/Jartan-LLC/pyfidelity/pages --jq .build_type   # workflow
gh api repos/Jartan-LLC/pyfidelity/environments/github-pages/deployment-branch-policies \
  --jq '.branch_policies[] | [.name, .type] | @tsv'         # main  branch, and v*  tag
gh api repos/Jartan-LLC/pyfidelity/environments/testpypi/deployment-branch-policies \
  --jq '.branch_policies[] | [.name, .type] | @tsv'         # dry-run/*  branch
```

### 8. Merge the release pull request

**Who:** Repository, by pull request

RELEASING.md's `gh` commands find the repository through your clone's `origin`. Check that
`git remote get-url origin` names `Jartan-LLC/pyfidelity`. If it holds an earlier address, some
`gh` commands print nothing and still succeed; set the current one first:

```bash
git remote set-url origin git@github.com:Jartan-LLC/pyfidelity.git
```

Follow [Cut a release](RELEASING.md#cut-a-release) for version 4.0.0, up to and including the wider
CI legs. Stop before the tag. Its step 2 applies as written: move the entries under
`## [Unreleased]` to a new `## [4.0.0] - YYYY-MM-DD` section, replace the `[Unreleased]` link and
add the `[4.0.0]` link.

The pull request's merge commit is the one to rehearse and tag. Keep the pull request's number: it
is `<PR number>` below.

**Check:** the `ci.yml` run on the merge commit passed, and so did the run with the wider legs.

### 9. Rehearse the release on TestPyPI

**Who:** Owner

Never push a `v*` tag to rehearse: a tag publishes to PyPI. Never delete a file or release from
TestPyPI to use its version again.

Follow [Rehearsing on TestPyPI](RELEASING.md#rehearsing-on-testpypi) with the branch
`dry-run/4.0.0` at the merge commit of step 8, but leave out its last command: the branch marks the
commit to tag, and step 17 deletes it. This prints the commit:

```bash
gh pr view <PR number> --repo Jartan-LLC/pyfidelity --json mergeCommit --jq .mergeCommit.oid
```

If TestPyPI refuses the upload because the repository is private, do this step right after step 11,
before the tag.

If the rehearsal fails:

- **TestPyPI holds no file of 4.0.0:** fix the fault through a pull request, and pass CI and the
  wider legs on its merge commit as in step 8. That pull request is now `<PR number>`. Delete the
  branch with `git push origin --delete dry-run/4.0.0` and start this step again.
- **The upload stopped part way:** re-run the same run's failed jobs with
  `gh run rerun <run ID> --repo Jartan-LLC/pyfidelity --failed`. A new run would build files that
  can differ in bytes, and TestPyPI would refuse them.
- **TestPyPI already holds 4.0.0 and the commit to tag has changed:** rehearse the new commit as
  `4.0.0.dev1`, then `4.0.0.dev2` and so on. The branch is never merged, and the tag never goes on
  it:

  ```bash
  git fetch origin
  sha=$(gh pr view <PR number> --repo Jartan-LLC/pyfidelity --json mergeCommit --jq .mergeCommit.oid)
  git switch -c dry-run/4.0.0.dev1 "$sha"
  # set __version__ = "4.0.0.dev1" in src/pyfidelity/__init__.py, and change nothing else
  git commit -am "chore: rehearse 4.0.0 as 4.0.0.dev1"
  git push origin dry-run/4.0.0.dev1
  gh workflow run publish-pypi.yml --repo Jartan-LLC/pyfidelity --ref dry-run/4.0.0.dev1
  ```

**Check:** all of these hold. For a repeated rehearsal, read its version in place of `4.0.0`.

- The run rehearsed the right commit. This prints the merge commit; for a repeated rehearsal it
  prints the branch's commit, whose parent is the merge commit and which changes only
  `src/pyfidelity/__init__.py`:

  ```bash
  gh run view <run ID> --repo Jartan-LLC/pyfidelity --json headSha --jq .headSha
  ```

- `build` and `publish-testpypi` show `success`, and `publish-pypi` shows `skipped`:

  ```bash
  gh run view <run ID> --repo Jartan-LLC/pyfidelity --json jobs \
    --jq '.jobs[] | [.name, .conclusion] | @tsv'
  ```

- <https://test.pypi.org/project/pyfidelity/4.0.0/> lists one wheel and one sdist, and shows the
  README as the description.
- The wheel installs on Python 3.13, the lowest supported version, and the last command prints
  `4.0.0`. Only the wheel comes from TestPyPI. Never use `--extra-index-url` here: anyone can
  upload a package under a dependency's name to TestPyPI.

  ```bash
  uv venv --python 3.13 --seed /tmp/testpypi-check
  /tmp/testpypi-check/bin/pip download --no-deps --only-binary :all: \
    --index-url https://test.pypi.org/simple/ --dest /tmp/testpypi-check/wheel pyfidelity==4.0.0
  /tmp/testpypi-check/bin/pip install /tmp/testpypi-check/wheel/pyfidelity-4.0.0-py3-none-any.whl
  /tmp/testpypi-check/bin/python -c 'import pyfidelity; print(pyfidelity.__version__)'
  ```

- The run published nothing else:

  ```bash
  git ls-remote --tags origin v4.0.0                 # prints nothing
  gh release list --repo Jartan-LLC/pyfidelity       # no v4.0.0
  curl -s -o /dev/null -w '%{http_code}\n' https://pypi.org/pypi/pyfidelity/4.0.0/json   # 404
  ```

### 10. Scan everything the switch publishes

**Who:** Owner

The switch can't be undone, so this scan is the last chance to find a secret or account data while
nobody else can see it. Do it last, so it covers all that becomes public. If anything is pushed,
merged, posted or run after it, scan again.

Keep the scan's config and downloads in `/tmp` or your home folder, never in the repository. Never
write what a scan finds in a file here, an issue or a pull request. Run all the commands in one shell
session.

**Config.** With [gitleaks](https://github.com/gitleaks/gitleaks) installed, put your own values in
`~/pyfidelity-scan.toml`: each account number, username, email address and other value that would
identify you or your account. Put a backslash before each of `\ . + * ? ( ) [ ] { } | ^ $` in a
value, or it doesn't match itself: write `me+test@example.com` as `me\+test@example\.com`.

```toml
[extend]
useDefault = true   # gitleaks' own secret patterns

[[rules]]
id = "owner-values"
description = "The owner's own values"
regex = '''<value>|<value>'''
```

**Every ref**, pull request heads included, in a fresh mirror clone:

```bash
rm -rf /tmp/scan   # a scan run again starts from nothing
gh repo clone Jartan-LLC/pyfidelity /tmp/scan/mirror.git -- --mirror
gitleaks git --config ~/pyfidelity-scan.toml --log-opts="--all" --redact -v /tmp/scan/mirror.git
```

**Unreachable commits** still in your working clone, such as those a force push replaced. GitHub can
keep serving the ones it holds by their SHA.

```bash
mkdir /tmp/scan/unreachable
git -C <working clone> fsck --unreachable --no-reflogs 2>/dev/null \
  | awk '$2 == "commit" || $2 == "blob" { print $3 }' \
  | while read -r object; do
      git -C <working clone> cat-file -p "$object" >"/tmp/scan/unreachable/$object"
    done
gitleaks dir --config ~/pyfidelity-scan.toml --redact -v /tmp/scan/unreachable
```

**Issues and pull requests**, with their comments and reviews:

```bash
mkdir /tmp/scan/text
api=repos/Jartan-LLC/pyfidelity
gh api --paginate "$api/issues?state=all&per_page=100" >/tmp/scan/text/issues.json
gh api --paginate "$api/issues/comments?per_page=100" >/tmp/scan/text/comments.json
gh api --paginate "$api/pulls/comments?per_page=100" >/tmp/scan/text/review-comments.json
gh pr list --repo Jartan-LLC/pyfidelity --state all --limit 1000 --json number --jq '.[].number' \
  | while read -r number; do
      gh api --paginate "$api/pulls/$number/reviews" >"/tmp/scan/text/reviews-$number.json"
    done
gitleaks dir --config ~/pyfidelity-scan.toml --redact -v /tmp/scan/text
```

No scan reads images, so open each one these list and look for account data:

```bash
grep -rhoE 'https://[^ )"\\]*(user-attachments|user-images)[^ )"\\]*' /tmp/scan/text | sort -u
```

**Actions logs**, for every attempt of every run:

```bash
mkdir /tmp/scan/logs
gh api --paginate "$api/actions/runs?per_page=100" \
  --jq '.workflow_runs[] | [.id, .run_attempt] | @tsv' >/tmp/scan/runs.tsv
while read -r run attempts; do
  for n in $(seq "$attempts"); do
    log="/tmp/scan/logs/$run-$n"
    if gh api "$api/actions/runs/$run/attempts/$n/logs" >"$log.zip"; then
      unzip -q "$log.zip" -d "$log"
    else
      echo "no log: run $run, attempt $n"
    fi
    rm "$log.zip"
  done
done </tmp/scan/runs.tsv
gitleaks dir --config ~/pyfidelity-scan.toml --redact -v /tmp/scan/logs
```

A log past its retention answers `HTTP 410`; skip it. After any other error, download that log
again.

**Email addresses in the history.** List them:

```bash
git -C /tmp/scan/mirror.git log --all --format='%an <%ae>%n%cn <%ce>' | sort -u
```

Decide whether to keep them or rewrite the history. A rewrite costs a lot this late:

- It replaces every commit, the merge commit of step 8 included. The CI check of step 8, the
  rehearsal of step 9 and this scan must be repeated on the new commit.
- The `main` ruleset refuses the push while it is on, for administrators too, so you must turn it
  off and on again.
- Existing clones and pull requests keep the old history, and so do release tags while the `v*`
  ruleset is on.

**If a scan finds something,** revoke a credential first, then remove the text:

- In an issue, pull request or comment: edit it, then delete the old revision from its edit history,
  which otherwise stays readable.
- In a run's log: delete the run with `gh run delete <run ID> --repo Jartan-LLC/pyfidelity`.
- In the history: rewrite it, at the cost above, as
  [Removing sensitive data from a repository](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)
  says.

Then scan again. When no further scan is needed, delete the downloads and the config:

```bash
rm -rf /tmp/scan ~/pyfidelity-scan.toml
```

**Check:** every `gitleaks` command exits 0 in the last scan (it exits 1 when it finds something),
you have looked at every image, and you have decided about the email addresses.

## The switch

### 11. Make the repository public

**Who:** Owner

This can't be taken back: others may hold copies at once, even if you make the repository private
again. It publishes every issue, pull request and Actions log with the code. Go on only if step 10's
scan passed and nothing has changed since.

Do this step and those up to the release, step 17, in one sitting: until 4.0.0 is on PyPI, the
README's `pip install pyfidelity` finds no version to install.

```bash
gh repo edit Jartan-LLC/pyfidelity --visibility public --accept-visibility-change-consequences
```

**Check:** this prints `PUBLIC`.

```bash
gh repo view Jartan-LLC/pyfidelity --json visibility --jq .visibility
```

## Right after the switch

First do whatever GitHub refused in steps 5, 6, 7 and 9 while the repository was private.

### 12. Turn on the security features

**Who:** Owner

GitHub refuses these, or charges for them, while a repository is private. In Settings > Advanced
Security, turn on:

- Secret scanning, and its push protection.
- Private vulnerability reporting. `.github/SECURITY.md` and the issue forms link to its form, which
  doesn't open until it is on.
- CodeQL analysis: choose Set up, then Default, then Enable CodeQL.

**Check:** the commands print, in order, `enabled` twice, `true` and `configured`. CodeQL's setup can
take a few minutes to show as configured.

```bash
gh api repos/Jartan-LLC/pyfidelity --jq '.security_and_analysis
  | .secret_scanning.status, .secret_scanning_push_protection.status'
gh api repos/Jartan-LLC/pyfidelity/private-vulnerability-reporting --jq .enabled
gh api repos/Jartan-LLC/pyfidelity/code-scanning/default-setup --jq .state
```

### 13. Require approval for outside contributors' workflow runs

**Who:** Owner

In Settings > Actions > General, under Approval for running fork pull request workflows from
contributors, select Require approval for all external contributors, then Save.

**Check:** this prints `all_external_contributors`.

```bash
gh api repos/Jartan-LLC/pyfidelity/actions/permissions/fork-pr-contributor-approval \
  --jq .approval_policy
```

### 14. Protect the `pypi` environment

**Who:** Owner

In Settings > Environments > `pypi`:

- Under Required reviewers, add yourself. Every upload to PyPI, the first included, then waits for
  you. Leave Prevent self-review off while you are the only reviewer, or nobody could approve the
  run your own tag starts.
- Turn off Allow administrators to bypass configured protection rules.
- Under Deployment branches and tags, keep the tag rule `v*` and no other.

Then choose Save protection rules.

**Check:** the first command prints `false`, and `required_reviewers` among the rules. The second
prints only `v*  tag`.

```bash
gh api repos/Jartan-LLC/pyfidelity/environments/pypi --jq '.can_admins_bypass, .protection_rules[].type'
gh api repos/Jartan-LLC/pyfidelity/environments/pypi/deployment-branch-policies \
  --jq '.branch_policies[] | [.name, .type] | @tsv'
```

### 15. Add PyPI's trusted publisher

**Who:** Owner

Do this only after step 14, so that the first upload waits for your review. On
[PyPI](https://pypi.org/manage/projects/), choose Manage next to `pyfidelity`, then Publishing, and
add a publisher on the GitHub tab with step 7's values, except Environment name: `pypi`.

**Check:** the Publishing page lists the publisher with the environment `pypi`.

### 16. Drop the private-repository exemptions and check the links

**Who:** Repository, by pull request; Owner starts the two runs

The pull request removes, with their comments:

- from `.lycheeignore`, the two patterns that exist because the repository was private: the one for
  this repository's address and the one for the advisory form. Keep the patterns for the docs site
  and for the project's pages on PyPI and TestPyPI, which don't all exist yet;
- from `docs/scaffold.md`'s CI section, the paragraph that starts "A private repository pays for
  Actions minutes" and the list of levers after it.

Once it is merged, start both workflows on `main`:

```bash
gh workflow run external-link-check.yml --repo Jartan-LLC/pyfidelity --ref main
gh workflow run scorecard.yml --repo Jartan-LLC/pyfidelity --ref main
gh run list --repo Jartan-LLC/pyfidelity --event workflow_dispatch   # again, until both runs appear
gh run watch <run ID> --repo Jartan-LLC/pyfidelity --exit-status     # each run
```

The link check's run succeeds even when links are dead, and files them in an issue labelled
`broken-links`. Two are expected until step 17's tag exists: `CHANGELOG.md`'s links to
`compare/v4.0.0...HEAD` and `releases/tag/v4.0.0`. Fix any other through a pull request, then run
the check again.

If the dead link is in `README.md`, the fix must be in the release, because PyPI keeps the README as
uploaded. Pass CI and the wider legs on the fix's merge commit as in step 8, and rehearse it as step
9 says for a commit to tag that has changed. That pull request is now `<PR number>`, and its commit
is the one to tag.

If Scorecard's run fails, go on: its weekly run then gives the first result.

**Check:** both runs succeeded, the Scorecard run's `Scorecard analysis` job didn't show `skipped`,
and the open `broken-links` issue names no link but the two expected ones:

```bash
gh run view <Scorecard run ID> --repo Jartan-LLC/pyfidelity --json jobs \
  --jq '.jobs[] | [.name, .conclusion] | @tsv'
gh issue list --repo Jartan-LLC/pyfidelity --state open --label broken-links --json number,body
```

An empty list counts only if every link resolved, that is, if this prints `success`:

```bash
gh run view <link check run ID> --repo Jartan-LLC/pyfidelity --json jobs \
  --jq '.jobs[].steps[] | select(.name == "Close the link-check issue") | .conclusion'
```

## First release

### 17. Tag and release 4.0.0

**Who:** Owner

Never move or reuse a tag, even to fix a mistake: check its name and commit before you push it.

1. Push the tag `v4.0.0` as [Cut a release](RELEASING.md#cut-a-release) says, with the
   `<PR number>` whose merge commit was rehearsed last. The tag goes on that commit whether or not
   `main` has moved since.
2. Before you approve the upload, wait for the docs site's first deploy, then open
   <https://jartan-llc.github.io/pyfidelity/> and each link to it in the README:

   ```bash
   gh run list --repo Jartan-LLC/pyfidelity --workflow pages.yml --branch v4.0.0
   gh run watch <run ID> --repo Jartan-LLC/pyfidelity --exit-status
   ```

   PyPI keeps the README as uploaded, so if a link is dead, choose one:
   - Approve 4.0.0, and fix the link in the next release.
   - Reject the upload, and release the fix as 4.0.1: rename the changelog's 4.0.0 section and link
     to 4.0.1, since 4.0.0 never reached PyPI, then do steps 8 and 9 and this one for 4.0.1.
3. Approve the upload as [After the tag](RELEASING.md#after-the-tag) says. `release.yml` waits 45
   minutes from the tag for it. If you approve later than that, re-run `release.yml`'s failed job
   once the upload has succeeded. For any other failure, see
   [If a run fails](RELEASING.md#if-a-run-fails).
4. Do the checks below, then delete each rehearsal branch:

   ```bash
   git ls-remote --heads origin 'dry-run/*'
   git push origin --delete dry-run/4.0.0   # and each dry-run/4.0.0.devN listed
   ```

**Check:** every check in [After the tag](RELEASING.md#after-the-tag) passes, and 4.0.0 installs from
PyPI on Python 3.13, so that the last command prints `4.0.0`:

```bash
uv venv --python 3.13 --seed /tmp/pypi-check
/tmp/pypi-check/bin/pip install pyfidelity==4.0.0
/tmp/pypi-check/bin/python -c 'import pyfidelity; print(pyfidelity.__version__)'
```

### 18. Drop the last link exemptions

**Who:** Repository, by pull request

Remove from `.lycheeignore`, with their comments, every pattern left for the docs site and for the
project's pages on PyPI and TestPyPI. All of them exist now, and a pattern left in hides a dead link.
Once the pull request is merged, run the link check:

```bash
gh workflow run external-link-check.yml --repo Jartan-LLC/pyfidelity --ref main
gh run list --repo Jartan-LLC/pyfidelity --workflow external-link-check.yml   # again, until it appears
gh run watch <run ID> --repo Jartan-LLC/pyfidelity --exit-status
```

**Check:** this prints `success`. If it prints `skipped`, a link is dead: fix those the open
`broken-links` issue names through a pull request, then run the check again.

```bash
gh run view <run ID> --repo Jartan-LLC/pyfidelity --json jobs \
  --jq '.jobs[].steps[] | select(.name == "Close the link-check issue") | .conclusion'
```

### 19. Delete this file

**Who:** Repository, by pull request

None of these steps recurs. Delete this file and the line in `CONTRIBUTING.md`'s Maintaining section
that points to it.

**Check:** on the updated `main`, this prints nothing.

```bash
git grep GOING_PUBLIC -- . ':^specs'
```
