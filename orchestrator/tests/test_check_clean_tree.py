"""CI fails when the tests leave the working tree dirty: an untracked file (a uv.lock written by uv run) or an edit."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "check_clean_tree.py"
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


@pytest.fixture
def repo(tmp_path):
    env = {**os.environ, **GIT_ENV}
    (tmp_path / "tracked.txt").write_text("v1")
    for argv in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
        subprocess.run(["git", *argv], cwd=tmp_path, env=env, check=True)
    return tmp_path


def check(repo):
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=repo, env={**os.environ, **GIT_ENV},
                          capture_output=True, text=True)


def test_a_clean_tree_passes(repo):
    result = check(repo)

    assert result.returncode == 0, result.stdout + result.stderr


def test_an_untracked_file_fails_naming_it(repo):
    (repo / "sub").mkdir()
    (repo / "sub" / "uv.lock").write_text("")

    result = check(repo)

    assert result.returncode == 1 and "sub/uv.lock" in result.stdout


def test_a_modified_tracked_file_fails_naming_it(repo):
    (repo / "tracked.txt").write_text("v2")

    result = check(repo)

    assert result.returncode == 1 and "tracked.txt" in result.stdout
