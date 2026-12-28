"""Tests for `release.yml`'s permissions, its wait and its queue, read as data."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

WORKFLOW: dict[Any, Any] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]


def test_only_the_release_job_can_write() -> None:
    assert WORKFLOW["permissions"] == {}
    assert {name: job["permissions"] for name, job in JOBS.items()} == {
        "notes": {"contents": "read"},
        "assets": {"contents": "read", "actions": "read"},
        "release": {"contents": "write", "actions": "read"},
    }


def test_the_release_job_checks_nothing_out_and_runs_no_repository_code() -> None:
    (only,) = JOBS["release"]["steps"]
    code = "\n".join(line for line in only["run"].splitlines() if not line.lstrip().startswith("#"))

    assert "uses" not in only
    assert not re.search(r"\bci/|python|\bgit\b|\bgh (repo|api)\b", code)


def test_the_release_job_needs_the_notes_and_the_checked_files() -> None:
    assert JOBS["release"]["needs"] == ["notes", "assets"]
    # With a condition such as always(), it would run after a failed publish.
    assert "if" not in JOBS["release"]
    assert "continue-on-error" not in json.dumps(JOBS)


def test_the_assets_job_checks_out_only_the_file_check() -> None:
    (checkout,) = [step for step in JOBS["assets"]["steps"] if "uses" in step]

    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {
        "persist-credentials": False,
        "sparse-checkout": "ci/dist_shape.py",
        "sparse-checkout-cone-mode": False,
    }


def test_the_wait_is_45_minutes_and_the_job_outlasts_it() -> None:
    (wait,) = [step["env"] for step in JOBS["assets"]["steps"] if "env" in step]

    assert wait["WAIT_SECONDS"] == "2700"
    assert wait["POLL_SECONDS"] == "30"
    assert JOBS["assets"]["timeout-minutes"] * 60 > int(wait["WAIT_SECONDS"])


def test_runs_queue_in_push_order() -> None:
    assert WORKFLOW["concurrency"] == {"group": "${{ github.workflow }}", "queue": "max"}
