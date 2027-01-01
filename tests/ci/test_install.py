"""Exercise the install recipe with real Git worktrees and local stand-ins for the installers."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def test_only_the_main_checkout_installs_the_shared_hook(tmp_path: Path) -> None:
    tools = tmp_path / "tools"
    tools.mkdir()
    for name, command in {
        "uv": 'echo "$1" >> installed',
        "pre-commit": 'echo "$PWD $*" >> "$HOME/hooks"',
    }.items():
        tool = tools / name
        tool.write_text(f"#!/bin/sh\n{command}\n", encoding="utf-8")
        tool.chmod(0o755)

    # Keep the caller's Git settings, hook environment and make flags out of both checkouts.
    env = {
        "HOME": str(tmp_path),
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "GIT_CONFIG_NOSYSTEM": "1",
    }

    def run(folder: Path, *args: str) -> None:
        subprocess.run(args, cwd=folder, env=env, check=True)  # noqa: S603 -- test-owned commands

    main = tmp_path / "main"
    linked = tmp_path / "linked worktree"
    main.mkdir()
    shutil.copy(ROOT / "Makefile", main)
    run(main, "git", "init", "--quiet", "--template=")
    run(main, "git", "add", "Makefile")
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.org")
    run(main, "git", *identity, "commit", "-m", "init")
    run(main, "git", "worktree", "add", "--detach", str(linked))

    run(main, "make", "install")
    run(linked, "make", "install")
    assert (linked / "installed").read_text().splitlines() == ["sync", "pip"]
    assert (tmp_path / "hooks").read_text().splitlines() == [f"{main} install"]
