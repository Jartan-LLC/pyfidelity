"""Run `release.yml`'s two release steps against stubs, for the tests of `tests/ci/`.

The assets job's Find the tag's published files step runs first, in its own working directory
holding only ``ci/dist_shape.py``, as its sparse checkout does. If it succeeds, the release
job's Create GitHub Release step runs in another, given the outputs the first wrote to
``$GITHUB_OUTPUT``. Each runs with ``bash -e``, as on the runner, and with stubs first on
``PATH``, so nothing reaches the network or waits.
"""

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

ROOT = Path(__file__).resolve().parents[2]
SHAPE_CHECK = ROOT / "ci" / "dist_shape.py"
WORKFLOW: dict[Any, Any] = yaml.safe_load(
    (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
)

SHA = "0123456789abcdef0123456789abcdef01234567"
WHEEL = "pyfidelity-4.0.0-py3-none-any.whl"
SDIST = "pyfidelity-4.0.0.tar.gz"

# Logs each call on a line, its arguments separated by tabs. `run list` answers with the next
# line of $RESPONSES, or with nothing once there is none; the line `fail` makes the call fail.
GH = r"""#!/usr/bin/env bash
(IFS=$'\t'; printf '%s\n' "$*") >>"$CALLS"
case "$1 $2" in
    "release view")
        case "$RELEASE_STATE" in
            draft) echo true ;;
            published) echo false ;;
            *) echo "release not found" >&2; exit 1 ;;
        esac
        ;;
    "release delete") exit "$DELETE_STATUS" ;;
    "run list")
        [ -s "$RESPONSES" ] || exit 0
        line=$(head -n 1 "$RESPONSES")
        tail -n +2 "$RESPONSES" >"$RESPONSES.rest"
        mv "$RESPONSES.rest" "$RESPONSES"
        [ "$line" != fail ] || exit 1
        printf '%s\n' "$line"
        ;;
    "run download")
        while [ $# -gt 0 ]; do
            if [ "$1" = --dir ]; then dir=$2; fi
            shift
        done
        mkdir -p "$dir"
        cp "$ARTIFACT"/* "$dir"/
        ;;
    "release list") printf '%s' "$TAGS" ;;
    "release create") shift 2; printf '%s\n' "$@" >"$CREATED" ;;
    *) echo "unexpected: gh $*" >&2; exit 2 ;;
esac
"""

SLEEP = """#!/usr/bin/env bash
printf '%s\\n' "$*" >>"$SLEEPS"
"""

PYTHON3 = """#!/usr/bin/env bash
exec "$REAL_PYTHON" "$@"
"""


@dataclass(frozen=True)
class Given:
    """What the steps find: the tag, the notes job's outputs, the artifact and the Releases.

    ``release_state`` is the state of the tag's own Release, ``delete_status`` the exit status
    of ``gh release delete``, and ``releases`` the tags of the published full Releases.
    """

    tag: str = "v4.0.0"
    files: tuple[str, ...] = (WHEEL, SDIST)
    release_state: Literal["none", "draft", "published"] = "none"
    delete_status: int = 0
    releases: tuple[str, ...] = ()
    prerelease: str = "false"
    notes_source: str = "generated"
    notes: str = ""


@dataclass(frozen=True)
class Result:
    """What the steps did; ``created`` holds the arguments of ``gh release create``, if called."""

    returncode: int
    output: list[str]
    calls: list[list[str]]
    sleeps: list[str]
    created: list[str] | None

    def commands(self) -> list[str]:
        return [" ".join(call[:2]) for call in self.calls]


def step(job: str, name: str) -> dict[str, Any]:
    """Return the job's only step of that name."""
    (found,) = [s for s in WORKFLOW["jobs"][job]["steps"] if s.get("name") == name]
    return found


def run_steps(tmp_path: Path, responses: list[str], given: Given | None = None) -> Result:
    """Run the assets step and, if it succeeds, the release step with the outputs it wrote."""
    env = _environment(tmp_path, responses, given or Given())
    assets = tmp_path / "assets_job"
    (assets / "ci").mkdir(parents=True, exist_ok=True)
    shutil.copy(SHAPE_CHECK, assets / "ci")
    returncode, output = _run("assets", "Find the tag's published files", assets, env)
    if returncode == 0:
        written = (tmp_path / "outputs").read_text(encoding="utf-8").splitlines()
        outputs = dict(line.split("=", 1) for line in written)
        returncode, more = _release(tmp_path, env, outputs)
        output += more
    return _result(tmp_path, returncode, output)


def run_release_step(tmp_path: Path, outputs: dict[str, str], given: Given | None = None) -> Result:
    """Run the release step alone, given the assets job's outputs (``run``, ``wheel``, ``sdist``)."""
    env = _environment(tmp_path, [], given or Given())
    return _result(tmp_path, *_release(tmp_path, env, outputs))


def _environment(tmp_path: Path, responses: list[str], given: Given) -> dict[str, str]:
    """Write the stubs, the artifact and fresh logs, and return both steps' environment."""
    bin_dir = tmp_path / "bin"
    artifact = tmp_path / "artifact"
    for folder in (bin_dir, artifact):
        folder.mkdir(exist_ok=True)
    for name, text in (("gh", GH), ("sleep", SLEEP), ("python3", PYTHON3)):
        (bin_dir / name).write_text(text, encoding="utf-8")
        (bin_dir / name).chmod(0o755)
    for name in given.files:
        (artifact / name).write_text(f"published {name}\n", encoding="utf-8")
    for name in ("calls", "sleeps", "created", "outputs"):
        (tmp_path / name).unlink(missing_ok=True)
    (tmp_path / "responses").write_text("".join(f"{r}\n" for r in responses), encoding="utf-8")
    return {
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "REAL_PYTHON": sys.executable,
        "CALLS": str(tmp_path / "calls"),
        "SLEEPS": str(tmp_path / "sleeps"),
        "CREATED": str(tmp_path / "created"),
        "RESPONSES": str(tmp_path / "responses"),
        "GITHUB_OUTPUT": str(tmp_path / "outputs"),
        "ARTIFACT": str(artifact),
        "RELEASE_STATE": given.release_state,
        "DELETE_STATUS": str(given.delete_status),
        "TAGS": "".join(f"{tag}\n" for tag in given.releases),
        "GITHUB_REF_NAME": given.tag,
        "GITHUB_SHA": SHA,
        "WAIT_SECONDS": "5",
        "POLL_SECONDS": "1",
        "NOTES_SOURCE": given.notes_source,
        "NOTES": given.notes,
        "PRERELEASE": given.prerelease,
        "RUNNER_TEMP": str(tmp_path),
    }


def _release(tmp_path: Path, env: dict[str, str], outputs: dict[str, str]) -> tuple[int, list[str]]:
    """Run the release step with each ``needs.assets.outputs`` value its ``env`` asks for."""
    name = "Create GitHub Release"
    prefix, suffix = "${{ needs.assets.outputs.", " }}"
    needs = {
        variable: outputs.get(value.removeprefix(prefix).removesuffix(suffix), "")
        for variable, value in step("release", name)["env"].items()
        if value.startswith(prefix)
    }
    return _run("release", name, tmp_path / "release_job", {**env, **needs})


def _run(job: str, name: str, work: Path, env: dict[str, str]) -> tuple[int, list[str]]:
    """Run a step in ``work``; return its exit status and its lines, stderr merged in order."""
    work.mkdir(exist_ok=True)
    result = subprocess.run(  # noqa: S603 -- the workflow's own script, test-owned environment
        ["bash", "-e", "-c", step(job, name)["run"]],  # noqa: S607 -- the runner's bash
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
        env=env,
        cwd=work,
    )
    assert "unexpected: gh" not in result.stdout
    return result.returncode, result.stdout.splitlines()


def _result(tmp_path: Path, returncode: int, output: list[str]) -> Result:
    def read(name: str) -> list[str]:
        path = tmp_path / name
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    return Result(
        returncode=returncode,
        output=output,
        calls=[line.split("\t") for line in read("calls")],
        sleeps=read("sleeps"),
        created=read("created") if (tmp_path / "created").exists() else None,
    )
