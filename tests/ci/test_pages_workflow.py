"""Tests for `pages.yml`: when the docs site is deployed, from which tag, and by which job.

The two steps that decide it run as the runner runs them, under ``bash -e``, with a stub
``gh`` first on ``PATH``, so nothing reaches the network. The rest is read as data.
"""

import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from release_step import PYTHON3

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW: dict[Any, Any] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]
CI_JOBS: dict[str, dict[str, Any]] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
)["jobs"]
README = (ROOT / "README.md").read_text(encoding="utf-8")
PROJECT: dict[str, Any] = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]

SITE = "https://jartan-llc.github.io/pyfidelity/"
REPOSITORY = "owner/pyfidelity"

# Logs each call on a line, its arguments separated by tabs, then gives the case's answer.
GH = r"""#!/usr/bin/env bash
(IFS=$'\t'; printf '%s\n' "$*") >>"$CALLS"
printf '%s' "$ANSWER"
exit "$GH_STATUS"
"""


@dataclass(frozen=True)
class Result:
    """What a step did; ``written`` is what it added to ``$GITHUB_OUTPUT``."""

    returncode: int
    output: list[str]
    written: str
    calls: list[list[str]]


def run_step(tmp_path: Path, job: str, step_id: str, answer: str, gh_status: int = 0) -> Result:
    """Run the job's step of that id, with ``gh`` printing ``answer`` and exiting ``gh_status``."""
    (script,) = [step["run"] for step in JOBS[job]["steps"] if step.get("id") == step_id]
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name, text in (("gh", GH), ("python3", PYTHON3)):
        (stubs / name).write_text(text, encoding="utf-8")
        (stubs / name).chmod(0o755)
    work = tmp_path / "work"
    (work / "ci").mkdir(parents=True)
    for name in ("release_notes.py", "versions.py"):
        shutil.copy(ROOT / "ci" / name, work / "ci")
    outputs = tmp_path / "outputs"
    calls = tmp_path / "calls"
    outputs.touch()
    calls.touch()
    result = subprocess.run(  # noqa: S603 -- the workflow's own script, test-owned environment
        ["bash", "-e", "-c", script],  # noqa: S607 -- the runner's bash
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        cwd=work,
        env={
            "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
            "REAL_PYTHON": sys.executable,
            "CALLS": str(calls),
            "ANSWER": answer,
            "GH_STATUS": str(gh_status),
            "GITHUB_OUTPUT": str(outputs),
            "GITHUB_REPOSITORY": REPOSITORY,
        },
    )
    return Result(
        returncode=result.returncode,
        output=result.stdout.splitlines(),
        written=outputs.read_text(encoding="utf-8"),
        calls=[line.split("\t") for line in calls.read_text(encoding="utf-8").splitlines()],
    )


def find_tag(tmp_path: Path, tags: list[str], gh_status: int = 0) -> Result:
    return run_step(tmp_path, "tag", "highest", "".join(f"{tag}\n" for tag in tags), gh_status)


@pytest.mark.parametrize(
    ("visibility", "public"), [("public", "true"), ("private", "false"), ("internal", "false")]
)
def test_only_a_public_repository_is_deployed(tmp_path: Path, visibility: str, public: str) -> None:
    result = run_step(tmp_path, "visibility", "check", f"{visibility}\n")

    assert (result.returncode, result.output) == (0, [])
    assert result.written == f"public={public}\n"
    assert result.calls == [["api", f"repos/{REPOSITORY}", "--jq", ".visibility"]]


@pytest.mark.parametrize(
    ("answer", "gh_status"),
    [
        pytest.param("", 1, id="gh fails"),
        pytest.param('{"message":"Not Found","status":"404"}', 1, id="gh fails with a body"),
        pytest.param("", 0, id="empty answer"),
    ],
)
def test_an_unreadable_visibility_deploys_nothing_and_warns(
    tmp_path: Path, answer: str, gh_status: int
) -> None:
    result = run_step(tmp_path, "visibility", "check", answer, gh_status)

    assert result.returncode == 0
    (warning,) = result.output
    assert warning.startswith("::warning::Could not resolve repo visibility")
    assert result.written == "public=false\n"


@pytest.mark.parametrize(
    ("tags", "highest"),
    [
        pytest.param(["v4.10.0", "v4.9.0"], "v4.10.0", id="4.10 above 4.9"),
        pytest.param(
            ["v4.0.0", "v4.1.0-rc.1", "v4.1.0rc1", "v4.1.0.dev1"], "v4.0.0", id="pre-releases"
        ),
        pytest.param(["v4.1.0", "v4.0.1"], "v4.1.0", id="lower version pushed later"),
        pytest.param(
            ["v4.0.0", "vnext", "v5-wip", "legacy-maintenance-final"], "v4.0.0", id="non-versions"
        ),
    ],
)
def test_the_highest_full_release_is_deployed(
    tmp_path: Path, tags: list[str], highest: str
) -> None:
    result = find_tag(tmp_path, tags)

    assert result.returncode == 0, result.output
    assert result.written == f"tag={highest}\n"


@pytest.mark.parametrize(
    ("tags", "gh_status", "error"),
    [
        pytest.param([], 0, "No full-release v* tag exists", id="no tag"),
        pytest.param(
            ["v4.0.0-rc.1", "5.0.0", "legacy-maintenance-final"],
            0,
            "No full-release v* tag exists",
            id="no full release",
        ),
        # The tag was printed before gh failed, so only the exit status stops the deploy.
        pytest.param(["v4.0.0"], 1, "Could not list the repository's tags", id="gh fails"),
    ],
)
def test_without_a_full_release_the_run_fails_and_says_why(
    tmp_path: Path, tags: list[str], gh_status: int, error: str
) -> None:
    result = find_tag(tmp_path, tags, gh_status)

    assert result.returncode == 1
    (line,) = result.output
    assert line.startswith(f"::error::{error}")
    assert result.written == ""


def test_every_page_of_the_tag_list_is_read(tmp_path: Path) -> None:
    result = find_tag(tmp_path, ["v4.0.0"])

    assert result.calls == [["api", "--paginate", f"repos/{REPOSITORY}/tags", "--jq", ".[].name"]]


def test_a_v_tag_and_a_manual_run_are_the_only_events() -> None:
    # YAML 1.1 reads the key `on` as true.
    assert WORKFLOW[True] == {"push": {"tags": ["v*"]}, "workflow_dispatch": None}


def test_the_deployed_docs_are_the_ones_built_from_the_found_tag() -> None:
    visibility, tag, docs, deploy = (JOBS[n] for n in ("visibility", "tag", "docs", "deploy"))

    assert visibility["outputs"] == {"public": "${{ steps.check.outputs.public }}"}
    assert tag["needs"] == "visibility"
    assert tag["if"] == "needs.visibility.outputs.public == 'true'"
    assert tag["outputs"] == {"tag": "${{ steps.highest.outputs.tag }}"}
    assert docs["needs"] == "tag"
    (checkout,) = [s for s in docs["steps"] if s.get("uses", "").startswith("actions/checkout@")]
    assert checkout["with"]["ref"] == "refs/tags/${{ needs.tag.outputs.tag }}"
    assert deploy["needs"] == "docs"
    # An `if` here could run a job after the one it needs was skipped or failed.
    assert "if" not in docs
    assert "if" not in deploy


def test_only_the_deploy_job_can_write_and_it_runs_no_repository_code() -> None:
    assert WORKFLOW["permissions"] == {}
    assert {name: job["permissions"] for name, job in JOBS.items()} == {
        "visibility": {},
        "tag": {"contents": "read"},
        "docs": {"contents": "read"},
        "deploy": {"pages": "write", "id-token": "write"},
    }
    assert JOBS["deploy"]["environment"]["name"] == "github-pages"
    (step,) = JOBS["deploy"]["steps"]
    assert step["uses"].startswith("actions/deploy-pages@")


def test_one_run_deploys_at_a_time_and_none_is_cancelled() -> None:
    assert WORKFLOW["concurrency"] == {"group": "pages", "cancel-in-progress": False}


@pytest.mark.parametrize("docs", [JOBS["docs"], CI_JOBS["docs"]], ids=["pages.yml", "ci.yml"])
def test_the_docs_are_built_without_installing_the_project(docs: dict[str, Any]) -> None:
    # Every script of the job: one more could install the project.
    assert [step["run"] for step in docs["steps"] if "run" in step] == [
        "uv sync --locked --all-groups --no-install-project",
        "sphinx-build -W -b html docs docs/_build/html",
    ]


def test_the_package_page_and_the_readme_point_at_the_site() -> None:
    badge = "https://github.com/Jartan-LLC/pyfidelity/actions/workflows/pages.yml/badge.svg"

    assert WORKFLOW["name"] == "Docs"
    assert PROJECT["urls"]["Documentation"] == SITE
    assert f"[![Docs]({badge})]({SITE})" in README


def test_the_readme_has_no_relative_link_to_the_docs() -> None:
    # PyPI shows the README, where such a link is dead.
    assert "](docs/" not in README
    assert "](./docs/" not in README
    assert "]: docs/" not in README
