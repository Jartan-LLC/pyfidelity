"""Tests for the files `release.yml` attaches to a Release, and for when it creates none.

The assets job waits for the tag's `publish-pypi.yml` run and checks the files it uploaded;
the release job downloads them again and attaches the two the assets job named. Each test runs
the two steps against `release_step`'s stubs.
"""

from pathlib import Path

import pytest
from release_step import SDIST, SHA, WHEEL, Given, Result, run_release_step, run_steps

pytestmark = pytest.mark.unit

FILES = [f"assets/{WHEEL}", f"assets/{SDIST}"]
VIEW = ["release", "view", "v4.0.0", "--json", "isDraft", "--jq", ".isDraft"]
DELETE = ["release", "delete", "v4.0.0", "--yes"]


def errors(result: Result) -> list[str]:
    return [line for line in result.output if line.startswith("::error::")]


def assert_no_successful_publish(result: Result) -> None:
    """Asserts one error that says how to recover, and that no Release was touched."""
    assert result.returncode == 1
    assert errors(result) == [
        "::error::No successful publish-pypi.yml push run was found for v4.0.0, so no Release "
        "was created. Once the tag's publish-pypi.yml run has succeeded, re-run this run's "
        "failed jobs; if it had already succeeded, follow RELEASING.md's If a run fails."
    ]
    assert set(result.commands()) == {"run list"}


def test_attaches_exactly_the_files_the_tags_publish_run_uploaded(tmp_path: Path) -> None:
    result = run_steps(tmp_path, ["42 completed success"])

    assert result.returncode == 0, result.output
    assert result.created == [
        "v4.0.0",
        *FILES,
        *("--title", "v4.0.0", "--generate-notes", "--latest", "--verify-tag"),
    ]
    for name in (WHEEL, SDIST):
        attached = tmp_path / "release_job" / "assets" / name
        assert attached.read_text(encoding="utf-8") == f"published {name}\n"
    assert result.calls[0] == [
        *("run", "list", "--workflow", "publish-pypi.yml", "--event", "push"),
        *("--branch", "v4.0.0", "--commit", SHA, "--limit", "1"),
        *("--json", "databaseId,status,conclusion"),
        *("--jq", r'.[] | "\(.databaseId) \(.status) \(.conclusion)"'),
    ]
    downloads = [call for call in result.calls if call[:2] == ["run", "download"]]
    assert downloads == [["run", "download", "42", "--name", "dist", "--dir", "assets"]] * 2
    assert result.sleeps == []


def test_a_pre_release_gets_its_files_under_their_normalized_names(tmp_path: Path) -> None:
    wheel = "pyfidelity-4.0.0rc1-py3-none-any.whl"
    sdist = "pyfidelity-4.0.0rc1.tar.gz"
    result = run_steps(
        tmp_path,
        ["3 completed success"],
        Given(tag="v4.0.0-rc.1", files=(wheel, sdist), prerelease="true"),
    )

    assert result.returncode == 0, result.output
    assert result.created == [
        "v4.0.0-rc.1",
        *(f"assets/{wheel}", f"assets/{sdist}"),
        *("--title", "v4.0.0-rc.1", "--generate-notes", "--prerelease", "--verify-tag"),
    ]


def test_waits_while_the_run_is_missing_queued_waiting_or_running(tmp_path: Path) -> None:
    pending = ["fail", "", "7 queued ", "7 waiting ", "7 in_progress "]
    result = run_steps(tmp_path, [*pending, "7 completed success"])

    assert result.returncode == 0, result.output
    assert result.sleeps == ["1"] * len(pending)
    assert result.created is not None
    assert result.created[1:3] == FILES


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped"])
def test_a_publish_that_did_not_succeed_gives_no_release(tmp_path: Path, conclusion: str) -> None:
    result = run_steps(tmp_path, [f"9 completed {conclusion}", "9 completed success"])

    assert_no_successful_publish(result)
    assert f"publish-pypi.yml run 9 concluded {conclusion}" in result.output
    assert result.sleeps == []


@pytest.mark.parametrize(
    "responses",
    [
        pytest.param(["9 waiting "] * 10, id="never completed"),
        pytest.param([], id="never found"),
        pytest.param(["fail"] * 10, id="gh always fails"),
    ],
)
def test_no_completed_publish_within_the_wait_gives_no_release(
    tmp_path: Path, responses: list[str]
) -> None:
    result = run_steps(tmp_path, responses)

    assert_no_successful_publish(result)
    assert (
        f"no completed publish-pypi.yml push run for v4.0.0 at {SHA} after 6 checks"
        in result.output
    )
    assert result.sleeps == ["1"] * 5


def test_a_re_run_after_the_publish_succeeded_creates_the_release(tmp_path: Path) -> None:
    assert_no_successful_publish(run_steps(tmp_path, ["5 completed failure"]))

    rerun = run_steps(tmp_path, ["5 completed success"])

    assert rerun.returncode == 0, rerun.output
    assert rerun.created is not None
    assert rerun.created[:3] == ["v4.0.0", *FILES]


def test_a_left_over_draft_is_deleted_and_the_release_created_again(tmp_path: Path) -> None:
    result = run_steps(tmp_path, ["1 completed success"], Given(release_state="draft"))

    assert result.returncode == 0, result.output
    assert result.calls[2:4] == [VIEW, DELETE]
    assert result.commands()[-1] == "release create"
    assert result.created is not None
    assert result.created[:3] == ["v4.0.0", *FILES]
    assert "--latest" in result.created


def test_a_draft_that_cannot_be_deleted_stops_the_step(tmp_path: Path) -> None:
    given = Given(release_state="draft", delete_status=1)
    result = run_steps(tmp_path, ["1 completed success"], given)

    assert result.returncode == 1
    assert result.calls[2:] == [VIEW, DELETE]


def test_a_published_release_is_left_as_it_is(tmp_path: Path) -> None:
    result = run_steps(tmp_path, ["1 completed success"], Given(release_state="published"))

    assert result.returncode == 0, result.output
    assert result.calls[2:] == [VIEW]


@pytest.mark.parametrize(
    "files",
    [
        pytest.param((WHEEL, SDIST, "extra.txt"), id="an extra file"),
        pytest.param((WHEEL,), id="no sdist"),
    ],
)
def test_files_the_file_check_refuses_give_no_release(
    tmp_path: Path, files: tuple[str, ...]
) -> None:
    result = run_steps(tmp_path, ["1 completed success"], Given(files=files))

    assert result.returncode == 1
    (error,) = errors(result)
    assert error.startswith("::error::Expected one py3-none-any wheel and one sdist in assets/")
    assert result.commands() == ["run list", "run download"]


@pytest.mark.parametrize(
    ("wheel", "sdist"),
    [
        pytest.param("", "", id="no names"),
        pytest.param("pyfidelity-4.0.1-py3-none-any.whl", SDIST, id="another wheel"),
        pytest.param(WHEEL, "pyfidelity-4.0.1.tar.gz", id="another sdist"),
    ],
)
def test_the_release_job_refuses_files_the_assets_job_did_not_check(
    tmp_path: Path, wheel: str, sdist: str
) -> None:
    result = run_release_step(tmp_path, {"run": "7", "wheel": wheel, "sdist": sdist})

    assert result.returncode == 1
    assert errors(result) == [
        "::error::Run 7's dist artifact doesn't hold the files the assets job checked "
        f"({wheel}, {sdist})"
    ]
    assert result.created is None


def test_the_release_job_attaches_only_the_files_the_assets_job_checked(tmp_path: Path) -> None:
    result = run_release_step(
        tmp_path,
        {"run": "7", "wheel": WHEEL, "sdist": SDIST},
        Given(files=(WHEEL, SDIST, "extra.txt")),
    )

    assert result.returncode == 0, result.output
    assert result.created is not None
    assert [arg for arg in result.created if arg.startswith("assets/")] == FILES


def test_changelog_notes_go_in_as_a_file(tmp_path: Path) -> None:
    notes = '### Added\n\n- `open()`, with "quotes" and $HOME.'
    given = Given(notes_source="changelog", notes=notes)
    result = run_steps(tmp_path, ["1 completed success"], given)

    assert result.returncode == 0, result.output
    assert result.created is not None
    path = Path(result.created[result.created.index("--notes-file") + 1])
    assert path.read_text(encoding="utf-8") == f"{notes}\n"
    assert "--generate-notes" not in result.created


@pytest.mark.parametrize(
    ("given", "error"),
    [
        pytest.param(Given(notes_source=""), "The notes job set no notes source", id="no source"),
        pytest.param(
            Given(notes_source="changelog"), "The notes job passed no notes", id="no notes"
        ),
        pytest.param(
            Given(prerelease=""),
            "The notes job did not say whether this is a pre-release",
            id="no pre-release flag",
        ),
    ],
)
def test_a_missing_output_of_the_notes_job_gives_no_release(
    tmp_path: Path, given: Given, error: str
) -> None:
    result = run_steps(tmp_path, ["1 completed success"], given)

    assert result.returncode == 1
    assert errors(result) == [f"::error::{error}"]
    assert result.created is None
