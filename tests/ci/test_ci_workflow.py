"""Tests for `ci.yml`'s wider legs: when they run, what each one tests, and that the
package claims only what they test.

GitHub runs the legs, so these tests read the workflow as data.
"""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

WORKFLOW: dict[Any, Any] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
)
JOBS: dict[str, dict[str, Any]] = WORKFLOW["jobs"]
WIDER = JOBS["wider"]
STEPS: list[dict[str, Any]] = WIDER["steps"]
PROJECT: dict[str, Any] = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]

LOWEST_ONLY = "matrix.leg == 'lowest'"
CLASSIFIERS = {
    "ubuntu": "Operating System :: POSIX :: Linux",
    "macos": "Operating System :: MacOS",
    "windows": "Operating System :: Microsoft :: Windows",
}


def the_step_that_runs(pattern: str) -> int:
    """The position of the only step whose script matches `pattern`."""
    (found,) = [i for i, step in enumerate(STEPS) if re.search(pattern, step.get("run", ""))]
    return found


def test_the_wider_legs_run_only_when_a_manual_run_asks_for_them() -> None:
    # YAML 1.1 reads the key `on` as true.
    wider_legs = WORKFLOW[True]["workflow_dispatch"]["inputs"]["wider_legs"]

    assert (wider_legs["type"], wider_legs["default"]) == ("boolean", False)
    assert WIDER["if"] == "github.event_name == 'workflow_dispatch' && inputs.wider_legs"


def test_check_does_not_count_the_wider_legs() -> None:
    check = JOBS["check"]

    assert "wider" not in check["needs"]
    assert "wider" not in str(check["steps"])


def test_the_legs_are_the_lowest_versions_macos_and_windows() -> None:
    matrix = WIDER["strategy"]["matrix"]

    assert matrix == {
        "include": [
            {"leg": "lowest", "os": "ubuntu-24.04", "python-version": "3.13"},
            {
                "leg": "macos",
                "os": "macos-15",
                "python-version": "3.14",
                "pytest-args": "--ignore=tests/ci",
            },
            {
                "leg": "windows",
                "os": "windows-2025",
                "python-version": "3.14",
                "pytest-args": "--ignore=tests/ci",
            },
        ]
    }
    assert WIDER["strategy"]["fail-fast"] is False
    assert WIDER["runs-on"] == "${{ matrix.os }}"
    sync = STEPS[the_step_that_runs(r"\buv sync\b")]
    assert sync["run"] == 'uv sync --locked --python "$PYTHON_VERSION"'
    assert sync["env"] == {"PYTHON_VERSION": "${{ matrix.python-version }}"}


def test_every_leg_fetches_camoufox_and_requires_it() -> None:
    fetch = STEPS[the_step_that_runs("camoufox fetch")]
    suite = STEPS[the_step_that_runs(r"^pytest\b")]

    for step in (fetch, suite):
        assert not {"if", "continue-on-error"} & step.keys()
    assert "continue-on-error" not in WIDER
    assert fetch["env"] == {"GITHUB_TOKEN": "${{ github.token }}"}
    assert suite["env"] == {"PYFIDELITY_REQUIRE_CAMOUFOX": "1"}


def test_no_leg_applies_the_coverage_floor() -> None:
    # `make test` would apply it, and so would any --cov option.
    suite = STEPS[the_step_that_runs(r"\b(pytest|make)\b")]

    assert suite["run"] == "pytest ${{ matrix.pytest-args }}"


def test_only_the_lowest_leg_installs_the_floors_and_nothing_replaces_them() -> None:
    floors = the_step_that_runs("--resolution lowest-direct")

    assert STEPS[floors]["if"] == LOWEST_ONLY
    assert re.search(r"^uv pip install -r ", STEPS[floors]["run"], re.MULTILINE)
    assert the_step_that_runs(r"\buv sync\b") < floors
    # Camoufox fetches the browser its own version supports.
    assert floors < the_step_that_runs("camoufox fetch") < the_step_that_runs(r"^pytest\b")
    later = " ".join(step.get("run", "") for step in STEPS[floors + 1 :])
    assert not re.search(r"\buv (sync|run|pip install)\b|\bmake\b", later)


def test_the_package_claims_the_systems_the_legs_run_on_and_the_floor_they_install() -> None:
    systems = {leg["os"].partition("-")[0] for leg in WIDER["strategy"]["matrix"]["include"]}
    claimed = [c for c in PROJECT["classifiers"] if c.startswith("Operating System ::")]

    assert sorted(claimed) == sorted(CLASSIFIERS[system] for system in systems)
    assert "playwright>=1.51.0" in PROJECT["dependencies"]
