"""Tests for `publish-pypi.yml`: what it uploads, where to, and with which permissions.

GitHub runs the uploads, so these tests read the workflow as data. Only the smoke install's
script runs here, with a stub ``uv``.
"""

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

WORKFLOW: dict[Any, Any] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "publish-pypi.yml").read_text(encoding="utf-8")
)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]
BUILD: list[dict[str, Any]] = JOBS["build"]["steps"]

UPLOADS = [
    pytest.param(
        "publish-pypi",
        "push",
        "pypi",
        "https://upload.pypi.org/legacy/",
        "https://pypi.org/simple/",
        id="pypi",
    ),
    pytest.param(
        "publish-testpypi",
        "workflow_dispatch",
        "testpypi",
        "https://test.pypi.org/legacy/",
        "https://test.pypi.org/simple/",
        id="testpypi",
    ),
]

# `uv venv` makes a Python that sees only what `uv pip install` planted beside it: the package
# at the version INSTALLED names, once the wheel it is given exists.
UV = f"""\
#!/usr/bin/env bash
set -eu
smoke="$RUNNER_TEMP/smoke"
case "$1 $2" in
  "venv --python")
    mkdir -p "$smoke/bin" "$smoke/site"
    printf '#!/bin/sh\nPYTHONPATH="%s" exec "%s" -S "$@"\n' "$smoke/site" "{sys.executable}" >"$smoke/bin/python"
    chmod +x "$smoke/bin/python"
    ;;
  "pip install")
    test -f "${{@: -1}}"
    mkdir "$smoke/site/pyfidelity.dist-info"
    printf 'Metadata-Version: 2.4\nName: pyfidelity\nVersion: %s\n' "$INSTALLED" \
      >"$smoke/site/pyfidelity.dist-info/METADATA"
    ;;
  *) exit 64 ;;
esac
"""


def the_step(key: str, text: str) -> int:
    """The position of the build job's only step whose ``key`` holds ``text``."""
    (found,) = [i for i, step in enumerate(BUILD) if text in step.get(key, "")]
    return found


def test_a_v_tag_and_a_manual_run_are_the_only_events() -> None:
    # YAML 1.1 reads the key `on` as true.
    assert WORKFLOW[True] == {"push": {"tags": ["v*"]}, "workflow_dispatch": None}


def test_only_the_two_upload_jobs_publish() -> None:
    publishing = [name for name, job in JOBS.items() if "uv publish" in json.dumps(job)]

    assert list(JOBS) == ["build", "publish-pypi", "publish-testpypi"]
    assert publishing == ["publish-pypi", "publish-testpypi"]


@pytest.mark.parametrize(("name", "event", "environment", "publish_url", "check_url"), UPLOADS)
def test_each_event_uploads_only_to_its_own_index(
    name: str, event: str, environment: str, publish_url: str, check_url: str
) -> None:
    job = JOBS[name]

    assert job["if"] == f"github.event_name == '{event}'"
    assert job["needs"] == "build"
    assert job["environment"] == environment
    # The only script of the job, so nothing else can upload.
    (script,) = [step["run"] for step in job["steps"] if "run" in step]
    assert shlex.split(script) == [
        *("uv", "publish", "--trusted-publishing", "always"),
        *("--publish-url", publish_url),
        *("--check-url", check_url),
        "dist/*",
    ]


def test_only_the_upload_jobs_can_get_the_publishing_token() -> None:
    upload = {"contents": "read", "id-token": "write"}

    assert WORKFLOW["permissions"] == {}
    assert {name: job["permissions"] for name, job in JOBS.items()} == {
        "build": {"contents": "read"},
        "publish-pypi": upload,
        "publish-testpypi": upload,
    }


@pytest.mark.parametrize("name", ["publish-pypi", "publish-testpypi"])
def test_an_upload_job_only_fetches_uvs_pin_and_the_build(name: str) -> None:
    # No other action, so nothing signs the files, and no repository code to run.
    steps = [step for step in JOBS[name]["steps"] if "uses" in step]

    assert [step["uses"].partition("@")[0] for step in steps] == [
        "actions/checkout",
        "astral-sh/setup-uv",
        "actions/download-artifact",
    ]
    assert steps[0]["with"]["sparse-checkout"] == "ci/requirements.txt"
    assert steps[0]["with"]["sparse-checkout-cone-mode"] is False
    assert steps[2]["with"] == {"name": "dist", "path": "dist"}


@pytest.mark.parametrize("text", ["secrets", "UV_PUBLISH_", "UV_INDEX_", "attest"])
def test_no_job_names_a_stored_credential_or_signs(text: str) -> None:
    assert text not in json.dumps(WORKFLOW, default=str)


def test_the_build_job_checks_the_tag_then_builds_then_installs_then_keeps_dist() -> None:
    tag_check = the_step("run", "ci/declared_version.py")
    build = the_step("run", "make build")
    smoke = the_step("run", "uv venv")
    keep = the_step("uses", "actions/upload-artifact@")

    assert tag_check < build < smoke < keep
    assert BUILD[tag_check]["run"] == (
        'python ci/declared_version.py "$GITHUB_REF_TYPE" "$GITHUB_REF_NAME" >>"$GITHUB_OUTPUT"'
    )
    assert BUILD[build]["run"] == "make build"
    assert BUILD[smoke]["env"]["VERSION"] == (
        "${{ steps." + BUILD[tag_check]["id"] + ".outputs.version }}"
    )
    assert BUILD[keep]["with"] == {"name": "dist", "path": "dist/", "if-no-files-found": "error"}
    for step in BUILD:
        assert not {"if", "continue-on-error"} & step.keys()


def smoke_install(tmp_path: Path, *, declared: str, installed: str) -> tuple[int, str]:
    """Runs the smoke install's script on a planted wheel, and returns its status and output."""
    for folder in ("dist", "stubs", "runner"):
        (tmp_path / folder).mkdir()
    (tmp_path / "dist" / "pyfidelity-0-py3-none-any.whl").touch()
    uv = tmp_path / "stubs" / "uv"
    uv.write_text(UV, encoding="utf-8")
    uv.chmod(0o755)
    path = [str(tmp_path / "stubs"), str(Path(sys.executable).parent), os.environ["PATH"]]
    result = subprocess.run(  # noqa: S603 -- the workflow's own script, test-owned environment
        ["bash", "-e", "-c", BUILD[the_step("run", "uv venv")]["run"]],  # noqa: S607 -- the runner's bash
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        cwd=tmp_path,
        env={
            "PATH": os.pathsep.join(path),
            "RUNNER_TEMP": str(tmp_path / "runner"),
            "PYTHON": sys.executable,
            "VERSION": declared,
            "INSTALLED": installed,
        },
    )
    return result.returncode, result.stdout


def test_a_wheel_of_the_declared_version_passes_however_it_is_written(tmp_path: Path) -> None:
    status, output = smoke_install(tmp_path, declared="4.0.0-rc.1", installed="4.0.0rc1")

    assert (status, output) == (0, "Installed pyfidelity 4.0.0rc1\n")


def test_a_wheel_of_another_version_fails(tmp_path: Path) -> None:
    status, output = smoke_install(tmp_path, declared="4.0.0", installed="4.0.1")

    assert status == 1
    assert "::error::Installed version 4.0.1 doesn't match __version__ 4.0.0\n" in output
