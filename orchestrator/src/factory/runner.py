import os
import shutil
import subprocess
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path

from factory.command import RunnerConfig
from factory.harness import ClaudeHarness, Harness, stripped_env
from factory.process import kill_tree, reaped_on_error, tail
from factory.process_registry import Tracker
from factory.sandbox import (
    DEFAULT_SANDBOX,
    Sandbox,
    SandboxPolicy,
    sandbox_named,
    without_private,
)
from factory.step import TAIL_CHARS, RunResult
from factory.task import Task


def _executable_directory(executable: str, path: str | None, private_dirs: tuple[str, ...]) -> tuple[str, ...]:
    """The directories the sandbox must be allowed to read for `executable` to start: the one it is found in and,
    for a symlinked file, the one it resolves into. Empty if it cannot be found; each is dropped if reading it
    would expose a private directory."""
    found = shutil.which(executable, path=path)
    if not found:
        return ()
    directory = os.path.dirname(os.path.abspath(found))
    resolved = str(Path(found).resolve().parent)
    candidates = (directory,) if resolved == str(Path(directory).resolve()) else (directory, resolved)
    return without_private(candidates, private_dirs)


class SubprocessRunner:
    def __init__(self, executable: str, project_subdir: str, timeout_s: float, records=None, private_dirs: tuple[str, ...] = (), harness: Harness | None = None, sandbox: Sandbox | None = None):
        """`records`: a records object or a state directory; each agent process is recorded there for the reaper.
        `private_dirs`: directories the sandbox must never be granted read access to, even indirectly.
        `harness`: how the agent CLI is started (default: Claude).
        `sandbox`: how a confined run is wrapped (default: the default sandbox, `sandbox_named(DEFAULT_SANDBOX)`, with the sandbox's own executable)."""
        self._harness = harness or ClaudeHarness()
        self._sandbox = sandbox or sandbox_named(DEFAULT_SANDBOX)
        self._private_dirs = private_dirs
        self._executable = executable
        self._project_subdir = project_subdir
        self._timeout_s = timeout_s
        self._records = records

    def run(self, task: Task, config: RunnerConfig) -> RunResult:
        worktree = str(Path(task.worktree).resolve())
        add_dirs = (worktree,) if config.confine else ()
        invocation = self._harness.build(task.prompt, config, self._executable, add_dirs)
        argv = invocation.argv
        child_env = self._child_env(invocation.env)
        cwd = Path(task.worktree) / self._project_subdir
        if config.confine:
            private_dirs = (*self._private_dirs, *filter(None, [child_env.get("HOME")]))
            executable_grant = _executable_directory(self._executable, child_env.get("PATH"), private_dirs)
            # The whole worktree: the editable area is the repo, not the project. `.git` and `.factory` are not
            # protected here (Landlock grants are additive); the pinned git calls and the gate protect them.
            policy = SandboxPolicy(
                worktree, write=(worktree,), read=(*config.plugin_dirs, *executable_grant), profile=self._harness.sandbox_profile, cwd=cwd,
            )
            argv = self._sandbox.wrap(policy) + argv
        tracker = Tracker(self._records, task.id, task.state.value) if self._records else None
        with tempfile.TemporaryFile("w+") as stdout_file, tempfile.TemporaryFile() as stderr_file:
            launched_after = time.time()
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                env=child_env,
                stdout=stdout_file,
                stderr=stderr_file,
                stdin=subprocess.DEVNULL,
                text=True,
                start_new_session=True,
            )
            timed_out = False
            with reaped_on_error(process), (
                tracker.launched(process.pid, launched_after, time.time()) if tracker else nullcontext()
            ):
                try:
                    process.wait(timeout=self._timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    kill_tree(process.pid)
                    process.wait()
                except BaseException:
                    kill_tree(process.pid)
                    process.wait()
                    raise
                else:
                    kill_tree(process.pid)  # whatever the agent left running in its session
            stdout_file.seek(0)
            return RunResult(
                stdout_file.read(), process.returncode, timed_out, tail(stderr_file, TAIL_CHARS),
                parse=self._harness.parse,
            )

    @staticmethod
    def _child_env(overlay: dict[str, str]) -> dict[str, str]:
        stripped = stripped_env()
        inherited = {k: v for k, v in os.environ.items() if k not in stripped}
        return {**inherited, **overlay}
