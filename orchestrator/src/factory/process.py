import os
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager, nullcontext, suppress
from typing import NamedTuple

NEUTRAL_STRIPPED_ENV = (
    "VIRTUAL_ENV", "GIT_DIR", "GIT_WORK_TREE",
    "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
)


@contextmanager
def reaped_on_error(process: subprocess.Popen):
    """On any error, kill the process's leader and wait for it, so a failure before the body's own wait
    (a record that cannot be written) never leaves an unreaped child. The pid is still unreaped, so it cannot
    have been reused, and both calls are no-ops once the process has been waited on."""
    try:
        yield
    except BaseException:
        process.kill()
        process.wait()
        raise


def _kill(pid: int) -> None:
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGKILL)


def _descendants(pid: int) -> list[int]:
    listed = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True)
    children = [int(line) for line in listed.stdout.split()]
    return children + [d for child in children for d in _descendants(child)]


def kill_tree(root_pid: int) -> None:
    """Kill every descendant (even those that left the process group), then the root's process group."""
    for pid in _descendants(root_pid):
        _kill(pid)
    with suppress(ProcessLookupError):
        os.killpg(root_pid, signal.SIGKILL)


def group_alive(pgid: int) -> bool:
    """True while any process (even a zombie) is in the group; a group we may not signal still counts as alive."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class ExitResult(NamedTuple):
    exit_code: int | None
    timed_out: bool
    tail: str | None = None


def run_to_exit(
    argv: list[str], cwd, env: dict[str, str] | None, timeout_s: float, capture_limit: int | None = None, tracker=None
) -> ExitResult:
    """Run `argv` in its own session; on a timeout, a normal exit or any interruption kill the whole tree.

    With `capture_limit`, stdout and stderr go to one unlinked temp file and the last `capture_limit`
    characters come back as `tail` (read by seeking from the end: the command may print without limit).
    With a `tracker`, the process group is recorded until the tree is dead, so a SIGKILLed driver leaves a trace."""
    with tempfile.TemporaryFile() as output:
        sink = subprocess.DEVNULL if capture_limit is None else output
        launched_after = time.time()
        process = subprocess.Popen(
            argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink, start_new_session=True,
        )
        timed_out = False
        with reaped_on_error(process), (
            tracker.launched(process.pid, launched_after, time.time()) if tracker else nullcontext()
        ):
            try:
                process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                timed_out = True
                kill_tree(process.pid)
                process.wait()
            except BaseException:
                kill_tree(process.pid)
                process.wait()
                raise
            else:
                kill_tree(process.pid)  # whatever the command left running in its session
        captured = None if capture_limit is None else tail(output, capture_limit)
    return ExitResult(None if timed_out else process.returncode, timed_out, captured)


def tail(output, limit: int) -> str:
    size = output.seek(0, os.SEEK_END)
    output.seek(max(0, size - 4 * limit))  # a character is at most 4 bytes
    return output.read().decode("utf-8", errors="replace")[-limit:]
