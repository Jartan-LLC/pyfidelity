"""Tests for ``make build``, the one way the package is built, and for what calls it.

The build tests run the repository's own ``Makefile`` and file check with the real uv, on a
small project whose build needs two planted wheels, so they need no network. ``twine`` is a
stub, because CI's `test` job doesn't install it.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]

WHEEL = "small-2.0-py3-none-any.whl"
SDIST = "small-2.0.tar.gz"
OLD_WHEEL = "small-1.0-py3-none-any.whl"

PYPROJECT = """\
[build-system]
requires = ["planted-backend"]
build-backend = "backend"
backend-path = ["."]

[project]
name = "small"
version = "2.0"
"""
# The files' content doesn't matter to uv or to the file check, but uv unpacks the sdist
# and builds the wheel from it.
BACKEND = f"""\
import tarfile
from pathlib import Path

import planted_backend


def build_sdist(sdist_directory, config_settings=None):
    with tarfile.open(Path(sdist_directory) / "{SDIST}", "w:gz") as sdist:
        for name in ("pyproject.toml", "backend.py", "wheels.txt"):
            sdist.add(name, f"small-2.0/{{name}}")
    return "{SDIST}"


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    for name in Path("wheels.txt").read_text().split():
        (Path(wheel_directory) / name).touch()
    return "{WHEEL}"
"""
TWINE = """\
import json
import os
import sys
from pathlib import Path

Path("twine.json").write_text(json.dumps(sys.argv[1:]))
sys.exit(int(os.environ["TWINE_EXIT"]))
"""


def plant_wheel(folder: Path, name: str, *requires: str) -> str:
    """Writes a wheel uv can install, and returns the lock's entry for it."""
    info = f"{name}-1.0.dist-info"
    metadata = [
        "Metadata-Version: 2.1",
        f"Name: {name}",
        "Version: 1.0",
        *(f"Requires-Dist: {requirement}" for requirement in requires),
    ]
    imports = "".join(f"import {requirement}\n" for requirement in requires)
    files = {
        f"{name}.py": imports,
        f"{info}/METADATA": "\n".join(metadata) + "\n",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    record = "".join(f"{path},,\n" for path in [*files, f"{info}/RECORD"])
    wheel = folder / f"{name}-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, text in {**files, f"{info}/RECORD": record}.items():
            archive.writestr(path, text)
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    return f"{name}==1.0 --hash=sha256:{digest}\n"


class Project:
    """The small project, and the lock entries of the two packages its build needs."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.dist = root / "dist"
        self.lock = root / "ci" / "build-requirements.txt"
        (root / "ci").mkdir()
        for name in ("Makefile", "ci/dist_shape.py"):
            shutil.copy(ROOT / name, root / name)
        (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
        (root / "backend.py").write_text(BACKEND, encoding="utf-8")
        self.set_wheels(WHEEL)
        (root / ".venv").symlink_to(sys.prefix, target_is_directory=True)
        (root / "stubs").mkdir()
        (root / "stubs" / "twine.py").write_text(TWINE, encoding="utf-8")
        (root / "planted").mkdir()
        self.dependency = plant_wheel(root / "planted", "planted_dependency")
        self.backend = plant_wheel(root / "planted", "planted_backend", "planted_dependency")
        self.set_lock(self.backend, self.dependency)
        # Without .PHONY, make would take a folder of the target's name for its result.
        (root / "build").mkdir()

    def set_lock(self, *entries: str) -> None:
        self.lock.write_text("".join(entries), encoding="utf-8")

    def set_wheels(self, *names: str) -> None:
        """Sets the files the build's wheel step leaves."""
        (self.root / "wheels.txt").write_text("\n".join(names), encoding="utf-8")

    def build(self, *, twine_exit: int = 0) -> subprocess.CompletedProcess[str]:
        # HOME gives uv an empty cache.
        return make(
            "build",
            cwd=self.root,
            HOME=str(self.root),
            PYTHONPATH=str(self.root / "stubs"),
            TWINE_EXIT=str(twine_exit),
            UV_NO_INDEX="1",
            UV_FIND_LINKS=str(self.root / "planted"),
        )


def make(*args: str, cwd: Path, **variables: str) -> subprocess.CompletedProcess[str]:
    # A clean environment, or the variables of the `make test` running this test would
    # reach the inner one through MAKEFLAGS.
    return subprocess.run(  # noqa: S603 -- fixed command, test-owned arguments
        ["make", *args],  # noqa: S607 -- the make a developer and CI run
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": os.environ["PATH"], **variables},
        cwd=cwd,
    )


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return Project(tmp_path)


def test_the_build_leaves_only_the_checked_wheel_and_sdist(project: Project) -> None:
    # GIVEN a file an earlier version's build left
    project.dist.mkdir()
    (project.dist / OLD_WHEEL).touch()

    result = project.build()

    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(path.name for path in project.dist.iterdir()) == [WHEEL, SDIST]
    assert f"wheel={WHEEL}\nsdist={SDIST}\n" in result.stdout
    checked = json.loads((project.root / "twine.json").read_text(encoding="utf-8"))
    assert checked == ["check", "--strict", f"dist/{WHEEL}", f"dist/{SDIST}"]


def test_a_lock_without_the_required_package_fails_the_build(project: Project) -> None:
    project.set_lock(project.dependency)

    result = project.build()

    assert result.returncode != 0
    assert re.search(r"hash.*planted-backend", result.stderr), result.stderr


def test_a_lock_without_that_packages_dependency_fails_the_build(project: Project) -> None:
    project.set_lock(project.backend)

    result = project.build()

    assert result.returncode != 0
    assert re.search(r"hash.*planted-dependency", result.stderr), result.stderr


def test_a_wrong_hash_fails_the_build(project: Project) -> None:
    project.set_lock(project.backend, f"planted_dependency==1.0 --hash=sha256:{'0' * 64}\n")

    result = project.build()

    assert result.returncode != 0
    assert "Hash mismatch for `planted-dependency==1.0`" in result.stderr


def test_a_failed_metadata_check_fails_the_build(project: Project) -> None:
    result = project.build(twine_exit=1)

    assert result.returncode != 0
    assert (project.root / "twine.json").exists()


def test_files_the_file_check_refuses_fail_the_build(project: Project) -> None:
    project.set_wheels(WHEEL, OLD_WHEEL)

    result = project.build()

    assert result.returncode != 0
    assert f"found: dist/{OLD_WHEEL} dist/{WHEEL} dist/{SDIST}\n" in result.stderr


def test_make_check_builds_only_through_make_build() -> None:
    # -n prints each command and still enters the inner makes, so `make build`'s own
    # `uv build` is in the output too.
    result = make("-n", "check", cwd=ROOT)

    assert result.returncode == 0, result.stderr
    assert len(re.findall(r"^make .*\bbuild\b", result.stdout, re.MULTILINE)) == 1
    assert result.stdout.count("uv build") == 1


def test_ci_builds_only_through_make_build() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    jobs: dict[str, dict[str, Any]] = yaml.safe_load(workflow)["jobs"]
    scripts = {name: [step.get("run", "") for step in job["steps"]] for name, job in jobs.items()}

    assert scripts["python"].count("make build") == 1
    assert not [script for run in scripts.values() for script in run if "uv build" in script]
