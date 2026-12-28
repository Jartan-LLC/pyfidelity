"""Tests for `ci/dist_shape.py`, which checks what a build left in a directory.

The script runs as `make build` runs it, a subprocess given a directory.
"""

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SCRIPT = Path(__file__).resolve().parents[2] / "ci" / "dist_shape.py"

WHEEL = "pyfidelity-4.0.0-py3-none-any.whl"
SDIST = "pyfidelity-4.0.0.tar.gz"


def run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 -- fixed interpreter and script, test-owned arguments
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )


def plant_dist(tmp_path: Path, *names: str) -> Path:
    directory = tmp_path / "dist"
    directory.mkdir()
    for name in names:
        (directory / name).touch()
    return directory


def refusal(*names: str) -> str:
    found = " ".join(f"dist/{name}" for name in sorted(names)) or "nothing"
    return f"::error::Expected one py3-none-any wheel and one sdist in dist/, found: {found}\n"


def test_one_wheel_and_one_sdist_pass_and_are_named(tmp_path: Path) -> None:
    plant_dist(tmp_path, SDIST, WHEEL)

    result = run("dist", cwd=tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (
        0,
        f"wheel={WHEEL}\nsdist={SDIST}\n",
        "",
    )


@pytest.mark.parametrize(
    "names",
    [
        pytest.param((), id="empty"),
        pytest.param((WHEEL, SDIST, "notes.txt"), id="extra file"),
        pytest.param((WHEEL, SDIST, ".gitignore"), id="dot-file"),
        pytest.param((WHEEL, "pyfidelity-3.0.0-py3-none-any.whl", SDIST), id="two wheels"),
        pytest.param((WHEEL, SDIST, "pyfidelity-3.0.0.tar.gz"), id="two sdists"),
        pytest.param((WHEEL,), id="no sdist"),
        pytest.param((SDIST,), id="no wheel"),
        pytest.param(
            ("pyfidelity-4.0.0-cp313-cp313-linux_x86_64.whl", SDIST), id="wheel for one platform"
        ),
    ],
)
def test_any_other_set_of_files_is_refused(tmp_path: Path, names: tuple[str, ...]) -> None:
    plant_dist(tmp_path, *names)

    result = run("dist", cwd=tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (1, "", refusal(*names))


def test_a_folder_beside_the_pair_is_refused(tmp_path: Path) -> None:
    (plant_dist(tmp_path, WHEEL, SDIST) / "build").mkdir()

    result = run("dist", cwd=tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (
        1,
        "",
        refusal(WHEEL, SDIST, "build"),
    )


@pytest.mark.parametrize("args", [(), ("dist", "assets")], ids=["none", "two"])
def test_bad_arguments_exit_2_with_usage(tmp_path: Path, args: tuple[str, ...]) -> None:
    plant_dist(tmp_path, WHEEL, SDIST)

    result = run(*args, cwd=tmp_path)

    assert (result.returncode, result.stdout, result.stderr) == (
        2,
        "",
        "usage: dist_shape.py DIRECTORY\n",
    )
