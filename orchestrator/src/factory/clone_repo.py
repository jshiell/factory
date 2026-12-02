import os
import re
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path

from factory.process import kill_tree
from factory.settings import harness_home

CLONE_TIMEOUT_SECONDS = 300

_SPEC = re.compile(
    r"(?P<prefix>(?i:https://github\.com/|git@github\.com:))?"
    r"(?P<owner>[A-Za-z0-9._-]+)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?"
)


_RESERVED = ("_shared", "_server", "factory.toml")


class RepositoryError(ValueError):
    pass


def github_slug(spec: str) -> tuple[str, str]:
    match = _SPEC.fullmatch(spec)
    if match is None:
        raise RepositoryError(f"not a GitHub repository: {spec}")
    owner, name = match["owner"], match["name"]
    for part in (owner, name):
        if part.startswith((".", "-")):
            raise RepositoryError(f"not a usable repository name: {part}")
    if name.casefold() in _RESERVED:
        raise RepositoryError(f"{name} is reserved in the harness home")
    return owner, name


def parse_repository(spec: str) -> tuple[str, str]:
    owner, name = github_slug(spec)
    prefix = (_SPEC.fullmatch(spec)["prefix"] or "https://github.com/").lower()
    return f"{prefix}{owner}/{name}.git", name


def gh_target(spec: str) -> str:
    """What `gh repo clone` is given: a bare slug with the host pinned, so gh picks the protocol;
    a spec typed with a prefix keeps its protocol as the canonical URL."""
    if _SPEC.fullmatch(spec) and _SPEC.fullmatch(spec)["prefix"]:
        return parse_repository(spec)[0]
    owner, name = github_slug(spec)
    return f"github.com/{owner}/{name}"


def _run(argv, **kwargs):
    return subprocess.run(argv, **kwargs)


def run_with_timeout(argv, timeout=CLONE_TIMEOUT_SECONDS, **kwargs):
    """Run argv with no prompts and no terminal; on timeout kill its whole tree and re-raise TimeoutExpired."""
    if kwargs.pop("capture_output", True):
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
    kwargs.setdefault("text", True)
    kwargs.setdefault("errors", "replace")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1"}
    with subprocess.Popen(argv, start_new_session=True, env=env, **kwargs) as child:
        try:
            out, err = child.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(child.pid)
            child.communicate()
            raise
        return subprocess.CompletedProcess(argv, child.returncode, out, err)


def clone_repository(spec: str, io, run=_run) -> int:
    target = gh_target(spec)
    name = github_slug(spec)[1]
    destination = harness_home() / name / "repo"
    if destination.exists():
        print(f"{destination} already exists; not overwriting", file=io.stderr)
        return 1
    created = _missing_ancestors(destination)
    try:
        completed = run(["gh", "repo", "clone", target, str(destination), "--no-upstream"], stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        print("gh is not installed; factory clone needs the gh CLI, logged in", file=io.stderr)
        return 1
    except subprocess.TimeoutExpired as expired:
        print(f"clone timed out after {expired.timeout:g} seconds", file=io.stderr)
        shutil.rmtree(destination, ignore_errors=True)
        _remove_all_if_empty(created)
        return 1
    if completed.returncode != 0:
        stderr = getattr(completed, "stderr", None)
        if stderr:
            print(stderr, file=io.stderr)
        _remove_all_if_empty(created)
        return 1
    origin = run(["git", "-C", str(destination), "remote", "get-url", "origin"],
                 stdin=subprocess.DEVNULL, capture_output=True, text=True)
    cloned = origin.stdout.strip() if origin.returncode == 0 else target
    print(f"cloned {cloned} into {destination}", file=io.stdout)
    print("restart the server (factory serve) to pick up the new repo", file=io.stderr)
    return 0


def _missing_ancestors(path: Path) -> list[Path]:
    """The directories above path that do not exist yet, deepest first."""
    return [parent for parent in path.parents if not parent.exists()]


def _remove_all_if_empty(directories: list[Path]) -> None:
    for directory in directories:
        _remove_if_empty(directory)


def _remove_if_empty(directory: Path) -> None:
    with suppress(OSError):
        directory.rmdir()
